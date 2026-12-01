"""What stopped a worker launching, per runtime, as it last found it.

A worker that is refused an admission for want of a pass records why, against the
executable it launches: its CLI missing or not answering, or no pass for its exact
runtime. It is the host's fault, not the work's: nothing is counted against the work.
The worker checks again, on its own loop and with no model call, and an admission on that
runtime clears it too. `relay doctor` shows each as the last observation, with when it
was made and whether a check since has cleared it (S5-3.5). The ledger has an event when
a fault is first seen and when it is cleared, and none in between.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event
from relay.providers.confinement import environment_for_a_run

# How often a fault is looked at again, at most.
RECHECK_SECONDS = 60
# How long the CLI is given to say its version when it is asked again.
_ASKED_WITHIN = 30.0

MISSING = "missing"
NO_PASS = "no_pass"
REMEDY = {
    MISSING: "install or repair the CLI on this host",
    NO_PASS: "run the boundary suite on this host: `relay doctor --boundary`",
}


class Faults:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def found(
        self,
        worker_id: uuid.UUID,
        executable: str,
        kind: str,
        why: str,
        project_id: str,
        boundary: str | None = None,
    ) -> None:
        """Record what stopped this worker launching. Said on the ledger only when it is
        first seen, or seen again after it was cleared."""
        async with self._pool.connection() as connection, connection.transaction():
            before = await (
                await connection.execute(
                    "SELECT cleared_at IS NULL AS open, kind FROM worker_faults "
                    "WHERE worker_id = %s AND executable = %s FOR UPDATE",
                    (worker_id, executable),
                )
            ).fetchone()
            await connection.execute(
                "INSERT INTO worker_faults (worker_id, executable, kind, why, boundary, "
                "project_id) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (worker_id, executable) DO UPDATE SET kind = EXCLUDED.kind, "
                "why = EXCLUDED.why, boundary = EXCLUDED.boundary, "
                "project_id = EXCLUDED.project_id, observed_at = clock_timestamp(), "
                "checked_at = clock_timestamp(), cleared_at = NULL",
                (worker_id, executable, kind, why, boundary, project_id),
            )
            if before is None or not before["open"] or before["kind"] != kind:
                await append_event(
                    connection,
                    project_id,
                    "worker.cannot_launch",
                    payload={
                        "worker": str(worker_id),
                        "executable": executable,
                        "kind": kind,
                        "why": why,
                        "remedy": REMEDY[kind],
                    },
                )

    async def cleared(self, worker_id: uuid.UUID, executable: str, how: str) -> None:
        """The fault on this runtime is no longer seen."""
        async with self._pool.connection() as connection, connection.transaction():
            await _clear(connection, worker_id, executable, how)

    async def recheck(
        self,
        worker_id: uuid.UUID,
        answers: Callable[[str], Awaitable[bool]],
        passes: Callable[[Connection, str], Awaitable[bool]],
    ) -> None:
        """Look again at this worker's faults that have not been looked at for a minute:
        whether its CLI answers, or whether a pass for the runtime is now on record.
        Neither launches a model."""
        async with self._pool.connection() as connection:
            due = await (
                await connection.execute(
                    "SELECT executable, kind, boundary FROM worker_faults WHERE worker_id = %s "
                    "AND cleared_at IS NULL AND checked_at < clock_timestamp() - "
                    "make_interval(secs => %s)",
                    (worker_id, RECHECK_SECONDS),
                )
            ).fetchall()
        for each in due:
            async with self._pool.connection() as connection, connection.transaction():
                if each["kind"] == MISSING:
                    repaired = await answers(each["executable"])
                else:
                    repaired = each["boundary"] is not None and await passes(
                        connection, each["boundary"]
                    )
                if repaired:
                    await _clear(connection, worker_id, each["executable"], "checked again")
                else:
                    await connection.execute(
                        "UPDATE worker_faults SET checked_at = clock_timestamp() "
                        "WHERE worker_id = %s AND executable = %s",
                        (worker_id, each["executable"]),
                    )

    async def seen(self) -> list[dict[str, Any]]:
        """Every worker's faults, the open ones first, then those cleared in the last day."""
        async with self._pool.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT f.*, w.role, w.host FROM worker_faults f JOIN workers w "
                    "USING (worker_id) WHERE f.cleared_at IS NULL "
                    "OR f.cleared_at > clock_timestamp() - interval '1 day' "
                    "ORDER BY f.cleared_at IS NOT NULL, f.observed_at DESC"
                )
            ).fetchall()
        return [dict(row) for row in rows]


async def _clear(connection: Connection, worker_id: uuid.UUID, executable: str, how: str) -> None:
    cleared = await (
        await connection.execute(
            "UPDATE worker_faults SET cleared_at = clock_timestamp(), "
            "checked_at = clock_timestamp() WHERE worker_id = %s AND executable = %s "
            "AND cleared_at IS NULL RETURNING project_id, kind",
            (worker_id, executable),
        )
    ).fetchone()
    if cleared is not None:
        await append_event(
            connection,
            cleared["project_id"],
            "worker.can_launch",
            payload={
                "worker": str(worker_id),
                "executable": executable,
                "kind": cleared["kind"],
                "how": how,
            },
        )


async def answers(executable: str) -> bool:
    """Whether the CLI says its version when asked: no model is called."""
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            "--version",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            # What any run of the CLI is given, and nothing else of the supervisor's.
            env=environment_for_a_run(os.environ),
        )
    except OSError:
        return False
    try:
        async with asyncio.timeout(_ASKED_WITHIN):
            return await process.wait() == 0
    except TimeoutError:
        process.kill()
        await process.wait()
        return False
