"""Whether a counterpart can be had for a round owed to one (S4-2.8, S4-3.7): decided by
the control plane's pass over every live worker of the role and every pass of its bounds,
and by nothing a single worker does."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from relay.application.closure import lock_gate
from relay.application.exchanges import policy_in
from relay.application.stories import counterpart_unavailable
from relay.application.workers import is_alive
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event


async def _eligible_hosts(
    connection: Connection, exchange: Mapping[str, Any], good_for: timedelta
) -> tuple[list[str], dict[str, str]]:
    """The hosts with a counterpart worker alive and a fresh pass for the exchange's
    provider and model that have not said they cannot serve it; and, of those with a
    worker and a pass, each that has said so, with why (S4-2.8, S4-3.7)."""
    workers = await (
        await connection.execute(
            "SELECT worker_id, host FROM workers WHERE role = 'counterpart' ORDER BY started_at"
        )
    ).fetchall()
    eligible: list[str] = []
    unable: dict[str, str] = {}
    for worker in workers:
        if worker["host"] in eligible or not await is_alive(connection, worker["worker_id"]):
            continue
        passed = await (
            await connection.execute(
                "SELECT 1 FROM boundary_passes p WHERE p.role = 'counterpart' "
                "AND p.runtime->>'provider' = %s AND p.runtime->>'host' = %s "
                "AND p.runtime->>'model' = %s AND p.passed "
                "AND p.observed_at > clock_timestamp() - %s "
                # The latest run on that boundary: a later failure takes a pass away.
                "AND NOT EXISTS (SELECT 1 FROM boundary_passes q WHERE q.digest = p.digest "
                "AND (q.observed_at, q.pass_id) > (p.observed_at, p.pass_id))",
                (exchange["provider"], worker["host"], exchange["model"], good_for),
            )
        ).fetchone()
        if passed is None:
            continue
        said = await (
            await connection.execute(
                "SELECT reason FROM counterpart_unable WHERE exchange_id = %s AND host = %s",
                (exchange["exchange_id"], worker["host"]),
            )
        ).fetchone()
        if said is not None:
            unable[worker["host"]] = said["reason"]
        else:
            eligible.append(worker["host"])
    return eligible, unable


async def counterparts_wanted(
    pool: Pool, project_id: str, good_for: timedelta = timedelta(hours=24)
) -> None:
    """The control plane's part (S4-2.8): for each round owed to a counterpart and not at
    work, whether one can be had. It cannot when no worker of the role is alive on a host
    with a fresh pass for the exchange's provider and model that can serve it, or when the
    exchange's allowance is used; and no call of the round is in flight, parked, or
    waiting to be applied. Then the round is the policy's: the exchange waits, or its gate
    opens. Decided here and by nothing a single worker does."""
    async with pool.connection() as connection:
        policy = await policy_in(connection)
        owed = await (
            await connection.execute(
                "SELECT a.assignment_id, (a.issued_on->>'round_id')::uuid AS round_id, "
                "r.issued_at < clock_timestamp() - make_interval(secs => %s) AS waited, "
                "e.exchange_id, e.provider, e.model, e.used, e.allowance FROM assignments a "
                "JOIN exchange_rounds r ON r.round_id = (a.issued_on->>'round_id')::uuid "
                "JOIN exchanges e USING (exchange_id) WHERE a.project_id = %s "
                "AND a.kind = 'counterpart' AND a.state IN ('wanted', 'granted') "
                "AND a.parked IS NULL AND r.state = 'owed' AND e.state = 'open' "
                "AND NOT EXISTS (SELECT 1 FROM invocations i WHERE i.assignment_id = "
                "a.assignment_id AND i.state IN ('intended', 'uncertain', 'returned'))",
                (policy.patience, project_id),
            )
        ).fetchall()
    for each in owed:
        async with pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            # Asked again under the lock: a worker may have been admitted a call meanwhile.
            busy = await (
                await connection.execute(
                    "SELECT 1 FROM assignments a WHERE a.assignment_id = %s AND (a.state NOT IN "
                    "('wanted', 'granted') OR a.parked IS NOT NULL OR EXISTS (SELECT 1 FROM "
                    "invocations i WHERE i.assignment_id = a.assignment_id AND i.state IN "
                    "('intended', 'uncertain', 'returned')))",
                    (each["assignment_id"],),
                )
            ).fetchone()
            if busy is not None:
                continue
            used = each["used"] >= each["allowance"]
            eligible, unable = await _eligible_hosts(connection, each, good_for)
            if not used and (eligible or not each["waited"]):
                # A counterpart is there to take it; or none is yet, and the round has not
                # waited as long as the policy says one is waited for.
                continue
            why = (
                f"the review's allowance of {each['allowance']} call(s) is used"
                if used
                else "no counterpart worker is running on a host with a fresh pass for "
                f"{each['provider']} {each['model']}"
                + (
                    "; "
                    + "; ".join(f"{host} cannot serve it: {said}" for host, said in unable.items())
                    if unable
                    else ""
                )
            )
            await append_event(
                connection,
                project_id,
                "exchange.counterpart_unavailable",
                subject_id=str(each["exchange_id"]),
                payload={"round_id": str(each["round_id"]), "why": why},
            )
            await counterpart_unavailable(connection, each["round_id"])
