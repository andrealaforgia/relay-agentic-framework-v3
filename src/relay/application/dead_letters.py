"""What a role's stream could not carry, kept where a person can read it.

An entry that cannot be read, that names work it has no business naming, or whose
handling keeps failing is buried: kept raw in PostgreSQL with why, and only then
acknowledged in Redis. The work it announced is owed in PostgreSQL whatever becomes of
the entry, so burying it loses nothing that was owed.
"""

from __future__ import annotations

import uuid
from typing import Any

from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event

# This Relay's handling of one entry failing this many times buries it. A worker that
# stopped before reaching an entry it read has not failed it, and Redis's own count of
# deliveries is not used (S5-1.3).
HANDLING_FAILURES = 3


class DeadLetters:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def disposed(self, stream: str, group: str, entry_id: str) -> tuple[bool, str | None]:
        """Whether the entry is buried already, and if not, why it is owed a burial: its
        handling has failed often enough, and its burial was never made (S5-S1-2.3)."""
        async with self._pool.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT EXISTS (SELECT 1 FROM dead_letters WHERE stream = %s "
                    "AND consumer_group = %s AND entry_id = %s) AS buried, "
                    "(SELECT count(*) FROM handling_failures WHERE stream = %s "
                    "AND consumer_group = %s AND entry_id = %s) AS failures, "
                    "(SELECT why FROM handling_failures WHERE stream = %s "
                    "AND consumer_group = %s AND entry_id = %s "
                    "ORDER BY failed_at DESC, failure_id DESC LIMIT 1) AS why",
                    (stream, group, entry_id) * 3,
                )
            ).fetchone()
        assert row is not None
        if row["buried"]:
            return True, None
        if row["failures"] >= HANDLING_FAILURES:
            return False, f"its handling failed {row['failures']} times: {row['why']}"
        return False, None

    async def failed(
        self,
        project_id: str,
        stream: str,
        group: str,
        entry_id: str,
        *,
        failure_id: uuid.UUID,
        grant_id: uuid.UUID | None,
        grant_proposed: uuid.UUID | None,
        worker_id: uuid.UUID,
        why: str,
        fields: list[bytes],
        message_id: uuid.UUID | None,
    ) -> str | None:
        """Record that handling the entry raised. The failure that reaches the limit
        buries the entry in the same commit, and says why; None if it is not buried.
        Failures of one entry are counted one at a time, so two handlers failing at once
        are two failures, and no failure is counted without its burial (S5-S1-1.1). The
        failure is named by its caller, so a write whose outcome the caller did not see is
        made again as the same failure, and counted once (S5-S1-2.1)."""
        async with self._pool.connection() as connection, connection.transaction():
            await connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{stream}\n{group}\n{entry_id}",),
            )
            await connection.execute(
                "INSERT INTO handling_failures (failure_id, stream, consumer_group, entry_id, "
                "grant_id, grant_proposed, worker_id, why) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (failure_id) DO NOTHING",
                (failure_id, stream, group, entry_id, grant_id, grant_proposed, worker_id, why),
            )
            counted = await (
                await connection.execute(
                    "SELECT count(*) AS failures FROM handling_failures WHERE stream = %s "
                    "AND consumer_group = %s AND entry_id = %s",
                    (stream, group, entry_id),
                )
            ).fetchone()
            assert counted is not None
            if counted["failures"] < HANDLING_FAILURES:
                return None
            buried = f"its handling failed {counted['failures']} times: {why}"
            await _bury(
                connection,
                project_id,
                stream,
                group,
                entry_id,
                fields=fields,
                why=buried,
                worker_id=worker_id,
                message_id=message_id,
            )
        return buried

    async def bury(
        self,
        project_id: str,
        stream: str,
        group: str,
        entry_id: str,
        *,
        fields: list[bytes],
        why: str,
        worker_id: uuid.UUID,
        message_id: uuid.UUID | None = None,
    ) -> bool:
        """Keep the entry and say so on the project's ledger, once. False if it was
        already buried: an earlier burial whose acknowledgement was lost."""
        async with self._pool.connection() as connection, connection.transaction():
            return await _bury(
                connection,
                project_id,
                stream,
                group,
                entry_id,
                fields=fields,
                why=why,
                worker_id=worker_id,
                message_id=message_id,
            )

    async def reclaimed(
        self,
        project_id: str,
        stream: str,
        group: str,
        entry_id: str,
        *,
        previous: str,
        idle_ms: int,
        consumer: str,
    ) -> None:
        """A consumer took over an entry another had read and not acknowledged. Who had
        it and for how long are as the claim found them, in the same step in Redis. A
        crash between the claim and this record loses the record; the next reclaim of
        the entry is recorded in its turn."""
        async with self._pool.connection() as connection, connection.transaction():
            await append_event(
                connection,
                project_id,
                "delivery.reclaimed",
                payload={
                    "stream": stream,
                    "consumer_group": group,
                    "entry_id": entry_id,
                    "previous_consumer": previous,
                    "idle_ms": idle_ms,
                    "consumer": consumer,
                },
            )

    async def recent(self, hours: int = 24) -> list[dict[str, Any]]:
        """The entries buried in the last day, newest first, with their fields shown as
        text: bytes that are not text are shown escaped."""
        async with self._pool.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT project_id, stream, consumer_group, entry_id, message_id, fields, "
                    "why, worker_id, buried_at FROM dead_letters "
                    "WHERE buried_at > now() - make_interval(hours => %s) "
                    "ORDER BY buried_at DESC",
                    (hours,),
                )
            ).fetchall()
        return [{**row, "fields": _shown(row["fields"])} for row in rows]


async def _bury(
    connection: Connection,
    project_id: str,
    stream: str,
    group: str,
    entry_id: str,
    *,
    fields: list[bytes],
    why: str,
    worker_id: uuid.UUID,
    message_id: uuid.UUID | None,
) -> bool:
    buried = await (
        await connection.execute(
            "INSERT INTO dead_letters (stream, consumer_group, entry_id, project_id, "
            "message_id, fields, why, worker_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING RETURNING entry_id",
            (stream, group, entry_id, project_id, message_id, fields, why, worker_id),
        )
    ).fetchone()
    if buried is None:
        return False
    await append_event(
        connection,
        project_id,
        "delivery.dead_lettered",
        payload={
            "stream": stream,
            "consumer_group": group,
            "entry_id": entry_id,
            "message_id": None if message_id is None else str(message_id),
            "why": why,
            "worker": str(worker_id),
        },
    )
    return True


def _shown(fields: list[bytes]) -> str:
    text = [bytes(field).decode("utf-8", "backslashreplace") for field in fields]
    return " ".join(f"{name}={value}" for name, value in zip(text[::2], text[1::2], strict=False))
