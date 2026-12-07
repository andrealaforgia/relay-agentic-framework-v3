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

Bind = Callable[[Connection, uuid.UUID], Awaitable[None]]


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
    if row["kind"] != kind or (row["asked"] is not None and row["asked"] != asked):
        raise Refused(
            f"request {request} was made for another {row['kind']} than this: nothing was done. "
            "Without `--request-id`, it is a new request"
        )
    return str((row["made"] or {}).get(kind)) if row["made"] else None


def binding(
    project: str, request: str, kind: str, run: Any, asked: dict[str, Any],
    then: Bind | None = None,
) -> Bind:  # fmt: skip
    """Record the request with what it makes, in the transaction that makes it. Another
    command that made it first makes this one's transaction, and what it would have
    made, fail."""

    async def bind(connection: Connection, made: uuid.UUID) -> None:
        recorded = await (
            await connection.execute(
                "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, made) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (project_id, request_id) DO NOTHING "
                "RETURNING request_id",
                (project, request, kind, run, Jsonb(asked), Jsonb({kind: str(made)})),
            )
        ).fetchone()
        if recorded is None:
            raise Refused(
                f"request {request} was made meanwhile by another command: nothing more was done"
            )
        if then is not None:
            await then(connection, made)

    return bind
