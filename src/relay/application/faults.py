"""What stopped a worker launching, per runtime boundary, as it last found it.

A worker that is refused an admission for want of a pass records why, against the
boundary it lacked: its CLI missing or not answering, or no pass for its exact runtime.
It is the host's fault, not the work's: nothing is counted against the work. It is
cleared by the admission of a new call within that boundary, in the transaction that
admits it, and the worker looks again, on its own loop and with no model call, working
out the runtime as it is now and asking for its pass. `relay doctor` and the board show
each as the last observation, with when it was made, whether its worker is still alive,
and what puts it right (S5-3.5). The ledger has an event when a fault is first seen,
when it changes, and when it is cleared, and none in between.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from psycopg.types.json import Jsonb

from relay.application.workers import is_alive
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event
from relay.providers.claude import Confinement

# How often a fault is looked at again, at most.
RECHECK_SECONDS = 60

MISSING = "missing"
NO_PASS = "no_pass"


def remedy(kind: str, counterpart: bool, feature: str | None) -> str:
    """What puts it right, for the provider and the review it is about (S5-S2B-1.6)."""
    if kind == MISSING:
        return f"install or repair the {'Codex' if counterpart else 'Claude'} CLI on this host"
    if counterpart:
        review = f" --review {feature}" if feature else ""
        return f"run its boundary suite: `relay doctor --boundary --counterpart --calls 1{review}`"
    return "run the boundary suite on this host: `relay doctor --boundary`"


@dataclasses.dataclass(frozen=True)
class Fault:
    worker_id: uuid.UUID
    boundary: str
    runtime: Mapping[str, str]
    confinement: Mapping[str, Any]
    kind: str
    why: str
    counterpart: bool
    feature_id: str | None
    project_id: str


class Faults:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def found(self, fault: Fault) -> None:
        """Record what stopped this worker launching within a boundary. Said on the ledger
        only when it is first seen, changes, or is seen again after it was cleared."""
        async with self._pool.connection() as connection, connection.transaction():
            await _found(connection, fault)

    async def recheck(
        self,
        worker_id: uuid.UUID,
        discover: Callable[[str, str | None], Awaitable[Mapping[str, str]]],
        digest_of: Callable[[Confinement, Mapping[str, str]], str],
        passes: Callable[[Connection, str], Awaitable[bool]],
    ) -> None:
        """Look again at this worker's faults that have not been looked at for a minute.
        The runtime is worked out as it is now, as an admission would work it out, and
        its pass asked for: a CLI that answers and has no pass is the other fault, said
        with its remedy, and only a runtime with a pass clears it (S5-S2B-1.4). No model
        is called."""
        async with self._pool.connection() as connection:
            due = await (
                await connection.execute(
                    "SELECT * FROM worker_faults WHERE worker_id = %s "
                    "AND cleared_at IS NULL AND checked_at < clock_timestamp() - "
                    "make_interval(secs => %s)",
                    (worker_id, RECHECK_SECONDS),
                )
            ).fetchall()
        for each in due:
            runtime = await discover(each["executable"], each["remote_policy"])
            confinement = Confinement(
                tuple(each["confinement"]["tools"]), each["confinement"]["settings"]
            )
            now = digest_of(confinement, runtime)
            async with self._pool.connection() as connection, connection.transaction():
                if runtime.get("cli", "unavailable") == "unavailable":
                    kind, why = MISSING, "its CLI does not answer"
                elif await passes(connection, now):
                    await clear(connection, worker_id, each["boundary"], "checked again")
                    continue
                else:
                    kind, why = NO_PASS, f"no pass for its runtime: {runtime.get('cli')}"
                await _found(
                    connection,
                    Fault(
                        worker_id,
                        each["boundary"],
                        {**runtime, "executable": each["executable"]},
                        each["confinement"],
                        kind,
                        why,
                        each["counterpart"],
                        each["feature_id"],
                        each["project_id"],
                    ),
                )

    async def seen(self) -> list[dict[str, Any]]:
        """Every worker's faults, the open ones first, then those cleared in the last day,
        each with whether its worker is alive now (S5-S2B-1.5)."""
        async with self._pool.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT f.*, w.role, w.host FROM worker_faults f JOIN workers w "
                    "USING (worker_id) WHERE f.cleared_at IS NULL "
                    "OR f.cleared_at > clock_timestamp() - interval '1 day' "
                    "ORDER BY f.cleared_at IS NOT NULL, f.observed_at DESC"
                )
            ).fetchall()
            return [{**row, "alive": await is_alive(connection, row["worker_id"])} for row in rows]


async def _found(connection: Connection, fault: Fault) -> None:
    said = remedy(fault.kind, fault.counterpart, fault.feature_id)
    before = await (
        await connection.execute(
            "SELECT cleared_at IS NULL AS open, kind FROM worker_faults "
            "WHERE worker_id = %s AND boundary = %s FOR UPDATE",
            (fault.worker_id, fault.boundary),
        )
    ).fetchone()
    await connection.execute(
        "INSERT INTO worker_faults (worker_id, boundary, executable, remote_policy, "
        "confinement, kind, why, remedy, counterpart, feature_id, project_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (worker_id, boundary) DO UPDATE SET kind = EXCLUDED.kind, "
        "why = EXCLUDED.why, remedy = EXCLUDED.remedy, project_id = EXCLUDED.project_id, "
        "observed_at = CASE WHEN worker_faults.cleared_at IS NULL "
        "AND worker_faults.kind = EXCLUDED.kind THEN worker_faults.observed_at "
        "ELSE clock_timestamp() END, checked_at = clock_timestamp(), cleared_at = NULL",
        (
            fault.worker_id,
            fault.boundary,
            fault.runtime.get("executable", ""),
            fault.runtime.get("remote_policy"),
            Jsonb(dict(fault.confinement)),
            fault.kind,
            fault.why,
            said,
            fault.counterpart,
            fault.feature_id,
            fault.project_id,
        ),
    )
    if before is None or not before["open"] or before["kind"] != fault.kind:
        await append_event(
            connection,
            fault.project_id,
            "worker.cannot_launch",
            payload={
                "worker": str(fault.worker_id),
                "boundary": fault.boundary,
                "executable": fault.runtime.get("executable", ""),
                "kind": fault.kind,
                "why": fault.why,
                "remedy": said,
            },
        )


async def clear(connection: Connection, worker_id: uuid.UUID, boundary: str, how: str) -> None:
    """The fault within this boundary is no longer so: said in the caller's transaction,
    which for an admission is the one that admits the call (S5-S2B-1.1)."""
    cleared = await (
        await connection.execute(
            "UPDATE worker_faults SET cleared_at = clock_timestamp(), "
            "checked_at = clock_timestamp() WHERE worker_id = %s AND boundary = %s "
            "AND cleared_at IS NULL RETURNING project_id, kind, executable",
            (worker_id, boundary),
        )
    ).fetchone()
    if cleared is not None:
        await append_event(
            connection,
            cleared["project_id"],
            "worker.can_launch",
            payload={
                "worker": str(worker_id),
                "boundary": boundary,
                "executable": cleared["executable"],
                "kind": cleared["kind"],
                "how": how,
            },
        )
