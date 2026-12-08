"""An operator's request of a review or a verification, bound to what it asked from the
moment its record is made, in the transaction that makes it: sent again, it is what it
made, and nothing is made twice (I-10, C-1, C-2, I-10-B1.4). A discovery's requests
are kept in the same table by `calls`."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool

Bind = Callable[..., Awaitable[None]]


async def made_by(
    pool: Pool, project: str, request: str, kind: str, asked: dict[str, Any]
) -> str | None:
    """What this request made, if it was made before: the identity of the review or the
    execution. Refused where it was a request of something else, or asked another thing."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT kind, asked, made FROM ingest_requests WHERE project_id = %s "
                "AND request_id = %s",
                (project, request),
            )
        ).fetchone()
    if row is None:
        return None
    if row["kind"] != kind or (row["asked"] is not None and not same(row["asked"], asked)):
        raise Refused(
            f"request {request} was made for another {row['kind']} than this: nothing was done. "
            "Without `--request-id`, it is a new request"
        )
    return str((row["made"] or {}).get(kind)) if row["made"] else None


def same(recorded: dict[str, Any], asked: dict[str, Any]) -> bool:
    """Whether a request recorded before asks what this asks. One recorded before
    `--again` was a flag asked for nothing again (I-10-B3.7)."""
    return {"again": False, **recorded} == {"again": False, **asked}


async def attempt_of(pool: Pool, project: str, request: str) -> str | None:
    """The attempt a request of a round or a retry made, where it is on record: its
    replay is that attempt's, whatever later attempts came to (I-10-B3.10)."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT made->>'attempt' AS attempt FROM ingest_requests WHERE project_id = %s "
                "AND request_id = %s",
                (project, request),
            )
        ).fetchone()
    return None if row is None else row["attempt"]


async def record(
    pool: Pool, project: str, request: str, kind: str, run: Any, asked: dict[str, Any], made: str
) -> None:
    """A request answered by something made before it, by another request: bound to it,
    so that sent again it is that, and is nothing else (I-10-B3.9)."""
    async with pool.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, made) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (project_id, request_id) DO NOTHING",
            (project, request, kind, run, Jsonb(asked), Jsonb({kind: made})),
        )


def binding(
    project: str, request: str, kind: str, run: Any, asked: dict[str, Any],
    then: Bind | None = None,
) -> Bind:  # fmt: skip
    """Record the request with what it makes, in the transaction that makes it. Another
    command that made it first makes this one's transaction, and what it would have
    made, fail."""

    async def bind(connection: Connection, made: uuid.UUID, attempt: Any = None) -> None:
        # With the attempt it made, where it made one: its replay is that attempt's
        # (I-10-B3.10).
        what = {kind: str(made)} | ({} if attempt is None else {"attempt": str(attempt)})
        recorded = await (
            await connection.execute(
                "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, made) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (project_id, request_id) DO NOTHING "
                "RETURNING request_id",
                (project, request, kind, run, Jsonb(asked), Jsonb(what)),
            )
        ).fetchone()
        if recorded is None:
            raise Refused(
                f"request {request} was made meanwhile by another command: nothing more was done"
            )
        if then is not None:
            await then(connection, made)

    return bind
