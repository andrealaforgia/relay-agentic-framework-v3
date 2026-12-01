"""A worker process, and how anyone else knows whether it is still alive.

A worker takes a PostgreSQL advisory lock when it starts, on a connection it keeps for
its whole life. PostgreSQL releases the lock when the process, or that connection, is
gone. So "is this worker alive" is a question put to the database, never a guess from a
clock or from another worker having started.
"""

from __future__ import annotations

import contextlib
import os
import socket
import uuid
from dataclasses import dataclass, field

from psycopg.types.json import Jsonb

from relay.domain.story import Principal, PrincipalKind
from relay.persistence.database import Connection, Pool


class LostIdentity(Exception):
    """A worker no longer holds the lock that says it is alive."""


@dataclass
class WorkerSession:
    worker_id: uuid.UUID
    role: str
    _pool: Pool
    _held: Connection | None
    # The effects this process is carrying out at this moment. One it is recorded as
    # having started and is not carrying out was cut short, and may be taken up again.
    # Each is held under a token of the call that took it, so that only that call lets
    # it go, whatever cut it short.
    running: dict[tuple[uuid.UUID, str], object] = field(default_factory=dict)

    @property
    def pool(self) -> Pool:
        """The pool this worker's process works through, beside the connection it holds."""
        return self._pool

    @classmethod
    async def start(cls, pool: Pool, role: str, host: str | None = None) -> WorkerSession:
        """`host`: what the worker's host is known as where passes of its bounds are
        recorded; its name, unless the role's passes name hosts otherwise (Codex's do)."""
        worker_id = uuid.uuid7()
        # A connection of this worker's own, kept out of the pool until it stops.
        held = await pool.getconn()
        key = _lock_key(worker_id)
        try:
            await held.set_autocommit(True)
            # What is in force on this connection is read first and written with the
            # worker's row, and the lock is taken last: once the lock is seen held,
            # nothing more of the start is said on this connection.
            await held.execute(
                "INSERT INTO workers (worker_id, role, host, pid, lock_key, detection) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    worker_id,
                    role,
                    host or socket.gethostname(),
                    os.getpid(),
                    key,
                    Jsonb(await _detection(held)),
                ),
            )
            await held.execute("SELECT pg_advisory_lock(%s)", (key,))
        except BaseException:
            # A start that did not finish holds nothing: its lock goes with its
            # connection, which is closed and given back, and not left checked out of a
            # pool whose owner may try again (S5-S3-1.5).
            with contextlib.suppress(Exception):
                await held.close()
            with contextlib.suppress(Exception):
                await pool.putconn(held)
            raise
        return cls(worker_id, role, pool, held)

    @property
    def principal(self) -> Principal:
        return Principal(PrincipalKind.WORKER, f"{self.role}@{self.worker_id}", role=self.role)

    async def held(self) -> bool:
        """Whether the connection this worker's lock is on still answers. Without it the
        worker is, to everyone else, gone, whatever else of it still works."""
        if self._held is None or self._held.closed:
            return False
        try:
            await self._held.execute("SELECT 1")
        except Exception:  # noqa: BLE001 - whatever is wrong with it, the lock is not held
            return False
        return True

    async def stop(self) -> None:
        """The worker ends. From here on it is, to everyone else, gone."""
        if self._held is None:
            return
        held, self._held = self._held, None
        try:
            await held.execute("SELECT pg_advisory_unlock(%s)", (_lock_key(self.worker_id),))
            await held.set_autocommit(False)
        except Exception:  # noqa: BLE001 - a connection that is gone holds no lock
            with contextlib.suppress(Exception):
                await held.close()
        await self._pool.putconn(held)


async def is_alive(connection: Connection, worker_id: uuid.UUID) -> bool:
    """Whether some session holds the worker's lock, read from PostgreSQL's own table of
    locks. Nothing is taken to find out: an observer that took the lock for a moment
    would itself look like the worker to the next observer."""
    key = _lock_key(worker_id) & 0xFFFFFFFFFFFFFFFF
    held = await (
        await connection.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
            "AND objsubid = 1 AND classid = %s::bigint::oid AND objid = %s::bigint::oid "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())) "
            "AS held",
            (key >> 32, key & 0xFFFFFFFF),
        )
    ).fetchone()
    assert held is not None
    return bool(held["held"])


# How soon the server is asked to notice that a worker's connection is dead: a probe
# after this long idle, this often, this many unanswered, and no more than this long with
# data unacknowledged. A target, configured for the session the lock is on.
DETECTION = {
    "tcp_keepalives_idle": "15",
    "tcp_keepalives_interval": "5",
    "tcp_keepalives_count": "3",
    "tcp_user_timeout": "30000",
}


async def _detection(held: Connection) -> dict[str, str]:
    """Ask for the target on this session, and say what is then in force on it, as the
    server reports it for this very connection: zero where a setting does not apply."""
    in_force = {}
    for name, value in DETECTION.items():
        with contextlib.suppress(Exception):
            # A server that will not have a setting leaves it as it was.
            await held.execute(f"SET {name} = {value}")
        row = await (await held.execute(f"SHOW {name}")).fetchone()
        in_force[name] = str(next(iter(row.values()))) if row else "unknown"
    return in_force


def _lock_key(worker_id: uuid.UUID) -> int:
    return int.from_bytes(worker_id.bytes[8:], "big", signed=True)
