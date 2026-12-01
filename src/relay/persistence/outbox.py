"""Transactional outbox: a message is committed with its cause and published afterwards."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import redis.exceptions as redis
from psycopg.types.json import Jsonb

from relay.application.leadership import require_term
from relay.persistence.database import Connection, Pool
from relay.transport.envelope import Envelope
from relay.transport.streams import Streams


@dataclass(frozen=True)
class OutboxMessage:
    message_id: uuid.UUID
    stream: str
    envelope: dict[str, Any]


async def enqueue(connection: Connection, stream: str, envelope: Envelope) -> None:
    await connection.execute(
        "INSERT INTO outbox (message_id, project_id, stream, envelope) VALUES (%s, %s, %s, %s)",
        (envelope.message_id, envelope.project_id, stream, Jsonb(envelope.to_dict())),
    )


async def pending_messages(pool: Pool) -> list[OutboxMessage]:
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT message_id, stream, envelope FROM outbox "
                "WHERE published_at IS NULL ORDER BY position"
            )
        ).fetchall()
    return [OutboxMessage(**row) for row in rows]


# A command that announces work that waits, or work in a stopped scope (its feature
# paused or cancelled, or a question open over it), is held back. One that was selected
# before the closure committed may still go out; it cannot be granted.
_HELD_BACK = (
    "SELECT 1 FROM assignments a WHERE a.command_message_id = o.message_id "
    "AND (standing(a.project_id, a.feature_id, a.story_id) IS NOT NULL "
    # Work that waits is not announced before its time, however its command came to be
    # pending: the row stays pending, and is published when the time comes (S5-3.4).
    "OR a.not_before > clock_timestamp())"
)


class OutboxPublisher:
    """Publishes then marks sent. A crash in between republishes the same message id."""

    def __init__(
        self,
        pool: Pool,
        streams: Streams,
        observed: Callable[[str | None], None] | None = None,
    ) -> None:
        self._pool = pool
        self._streams = streams
        # Told, as each append returns or raises and before anything else is awaited,
        # whether Redis answered (None) or could not be reached, and why.
        self._observed = observed

    async def publish_pending(self) -> int:
        published = 0
        # Commands found busy this pass, passed over so that the ones behind them go out
        # (S5-S2A-2.8). They are tried again on the next pass.
        busy: list[int] = []
        while (sent := await self._publish_next(busy)) is not None:
            published += sent
        return published

    async def _publish_next(self, busy: list[int]) -> int | None:
        """Publish the first pending message that may go and is not busy: 1 if it was
        sent, 0 if it was passed over, None if there is nothing more to try now."""
        async with self._pool.connection() as connection, connection.transaction():
            # A control plane that has been replaced may be on another Redis than its
            # successor. It appends nothing and marks nothing published: the share lock
            # this takes holds a new term off until the mark has committed.
            await require_term(connection)
            candidate = await (
                await connection.execute(
                    "SELECT position, message_id FROM outbox o "
                    f"WHERE published_at IS NULL AND NOT EXISTS ({_HELD_BACK}) "
                    "AND NOT (position = ANY(%s)) ORDER BY position LIMIT 1",
                    (busy,),
                )
            ).fetchone()
            if candidate is None:
                return None
            # The work a command announces is locked before the message, in the order
            # its recorder locks them, and held until the message is marked: a wait
            # that commits for it comes after this publication, or before it and is
            # seen here (S5-S2A-1.8). Work locked by its recorder at this moment is
            # passed over, not waited for.
            announcing = await (
                await connection.execute(
                    "SELECT count(*) AS n FROM assignments WHERE command_message_id = %s",
                    (candidate["message_id"],),
                )
            ).fetchone()
            announced = await (
                await connection.execute(
                    "SELECT not_before > clock_timestamp() AS waits FROM assignments "
                    "WHERE command_message_id = %s FOR SHARE SKIP LOCKED",
                    (candidate["message_id"],),
                )
            ).fetchall()
            assert announcing is not None
            if len(announced) < announcing["n"]:
                busy.append(candidate["position"])
                return 0
            if any(each["waits"] for each in announced):
                return 0
            row = await (
                await connection.execute(
                    "SELECT position, message_id, stream, envelope FROM outbox "
                    "WHERE position = %s AND published_at IS NULL FOR UPDATE SKIP LOCKED",
                    (candidate["position"],),
                )
            ).fetchone()
            if row is None:
                # Another publisher has it.
                busy.append(candidate["position"])
                return 0
            try:
                await self._streams.append(row["stream"], row["message_id"], row["envelope"])
            except (
                redis.ConnectionError,
                redis.TimeoutError,
                ConnectionError,
                TimeoutError,
            ) as lost:
                if self._observed is not None:
                    self._observed(f"{lost!r}"[:300])
                raise
            except redis.ResponseError:
                # Redis answered, and refused: it can be reached.
                if self._observed is not None:
                    self._observed(None)
                raise
            if self._observed is not None:
                self._observed(None)
            await connection.execute(
                "UPDATE outbox SET published_at = now() WHERE position = %s", (row["position"],)
            )
            return 1
