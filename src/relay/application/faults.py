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


def remedy(
    kind: str, counterpart: bool, feature: str | None, project: str, exchange: str | None = None
) -> str:
    """What puts it right, for the provider, the project and the review it is about: the
    command names its project, so run from any checkout it tries this one (S5-S2B-1.6,
    S5-S2B-2.7)."""
    if kind == MISSING:
        return f"install or repair the {'Codex' if counterpart else 'Claude'} CLI on this host"
    if counterpart:
        review = f" --review {feature}" if feature else ""
        # Bound to the review it was seen for: refused once another has replaced it.
        review += f" --exchange {exchange}" if feature and exchange else ""
        return (
            "run its boundary suite: `relay doctor --boundary --counterpart --calls 1 "
            f"--project {project}{review}`"
        )
    return f"run the boundary suite on this host: `relay doctor --boundary --project {project}`"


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
    # The call it was seen for: what a later check works the runtime out for.
    model: str | None = None
    effort: str | None = None
    # The review a counterpart's call was for.
    exchange_id: str | None = None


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
        discover: Callable[[str | None, str | None], Awaitable[Mapping[str, str]]],
        digest_of: Callable[[Confinement, Mapping[str, str]], str],
        passes: Callable[[Connection, str, Mapping[str, str]], Awaitable[bool]],
    ) -> None:
        """Look again at this worker's faults that have not been looked at for a minute.
        The runtime is worked out as it is now, by the worker's own discovery for the
        call's model and effort under the policy stated now, as an admission would work
        it out (S5-S2B-2.1, S5-S2B-2.2), and its pass asked for: a CLI that answers and
        has no pass is the other fault, said with its remedy, and only a runtime with a
        pass clears it (S5-S2B-1.4). No model is called."""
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
            runtime = await discover(each["model"], each["effort"])
            confinement = Confinement(
                tuple(each["confinement"]["tools"]), each["confinement"]["settings"]
            )
            now = digest_of(confinement, runtime)
            async with self._pool.connection() as connection, connection.transaction():
                if runtime.get("cli", "unavailable") == "unavailable":
                    kind, why = MISSING, "its CLI does not answer"
                elif await passes(connection, now, runtime):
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
                        each["model"],
                        each["effort"],
                        each["exchange_id"],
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
    said = remedy(
        fault.kind, fault.counterpart, fault.feature_id, fault.project_id, fault.exchange_id
    )
    before = await (
        await connection.execute(
            "SELECT cleared_at IS NULL AS open, kind FROM worker_faults "
            "WHERE worker_id = %s AND boundary = %s AND project_id = %s FOR UPDATE",
            (fault.worker_id, fault.boundary, fault.project_id),
        )
    ).fetchone()
    await connection.execute(
        "INSERT INTO worker_faults (worker_id, boundary, executable, remote_policy, "
        "confinement, kind, why, remedy, counterpart, feature_id, project_id, model, effort, "
        "exchange_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (worker_id, boundary, project_id) DO UPDATE SET kind = EXCLUDED.kind, "
        "why = EXCLUDED.why, remedy = EXCLUDED.remedy, feature_id = EXCLUDED.feature_id, "
        "model = EXCLUDED.model, effort = EXCLUDED.effort, exchange_id = EXCLUDED.exchange_id, "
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
            fault.model,
            fault.effort,
            fault.exchange_id,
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


async def clear(
    connection: Connection,
    worker_id: uuid.UUID,
    boundary: str,
    how: str,
    also: str | None = None,
) -> None:
    """The fault within this boundary is no longer so, in every project it was seen in,
    each said on its own project's ledger (S5-S2B-2.8): in the caller's transaction, which
    for an admission is the one that admits the call (S5-S2B-1.1)."""
    # Every project this writes on, with `also` (the project the caller writes on next),
    # is locked in one order before anything is written, so that two workers clearing
    # one boundary across projects cannot each hold what the other needs (S5-S2B-3.7).
    projects = await (
        await connection.execute(
            "SELECT DISTINCT project_id FROM worker_faults WHERE worker_id = %s "
            "AND boundary = %s AND cleared_at IS NULL",
            (worker_id, boundary),
        )
    ).fetchall()
    await connection.execute(
        # The lock an event's own write takes, and no stronger: one that a reference to
        # the project (an invocation just inserted, say) does not wait behind, so that
        # two admissions that have each written in their own project cannot each wait
        # for the other's (S6-S1-2.4).
        "SELECT 1 FROM projects WHERE project_id = ANY(%s) ORDER BY project_id FOR NO KEY UPDATE",
        (sorted({row["project_id"] for row in projects} | ({also} if also else set())),),
    )
    rows = await (
        await connection.execute(
            "UPDATE worker_faults SET cleared_at = clock_timestamp(), "
            "checked_at = clock_timestamp() WHERE worker_id = %s AND boundary = %s "
            "AND cleared_at IS NULL RETURNING project_id, kind, executable",
            (worker_id, boundary),
        )
    ).fetchall()
    for cleared in rows:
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
