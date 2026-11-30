"""Whether a counterpart can be had for a round owed to one (S4-2.8, S4-3.7): decided by
the control plane's pass over every live worker of the role and every pass of its bounds,
and by nothing a single worker does."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from relay.application.closure import closure_of_feature, lock_gate
from relay.application.exchanges import policy_in
from relay.application.invocations import BOUNDS_NOT_SHOWN
from relay.application.stories import counterpart_unavailable, offer_to_a_counterpart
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
            # Seen to serve lately: its lock held and its Redis the control plane's
            # (S4-S3A-2.6).
            "SELECT worker_id, host FROM workers WHERE role = 'counterpart' "
            "AND serving_at > clock_timestamp() - interval '30 seconds' ORDER BY started_at"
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
                "AND p.runtime->>'model' = %s AND coalesce(p.runtime->>'effort', '') = %s "
                "AND p.passed "
                "AND p.observed_at > clock_timestamp() - %s "
                # The latest run on that boundary: a later failure takes a pass away.
                "AND NOT EXISTS (SELECT 1 FROM boundary_passes q WHERE q.digest = p.digest "
                "AND (q.observed_at, q.pass_id) > (p.observed_at, p.pass_id))",
                (
                    exchange["provider"],
                    worker["host"],
                    exchange["model"],
                    exchange["effort"] or "",
                    good_for,
                ),
            )
        ).fetchone()
        if passed is None:
            continue
        said = await (
            await connection.execute(
                "SELECT reason FROM counterpart_unable u WHERE exchange_id = %s AND worker_id = %s "
                # A worker that said its exact runtime had no pass is not taken at its word
                # once a pass is on record after it said so (S4-S3B-2.5).
                # A pass of exactly the boundary it lacked (S4-S3B-3.5).
                "AND NOT (reason = %s AND EXISTS (SELECT 1 FROM boundary_passes p WHERE "
                "p.digest = u.digest AND p.passed AND p.observed_at > u.recorded_at))",
                (exchange["exchange_id"], worker["worker_id"], BOUNDS_NOT_SHOWN),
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
                # The patience the review started with (S4-S3B-1.12).
                "r.issued_at < clock_timestamp() - make_interval(secs => coalesce(e.patience, "
                "%s)) AS waited, "
                "e.exchange_id, e.provider, e.model, e.effort, e.used, e.allowance "
                "FROM assignments a "
                "JOIN exchange_rounds r ON r.round_id = (a.issued_on->>'round_id')::uuid "
                "JOIN exchanges e USING (exchange_id) WHERE a.project_id = %s "
                "AND a.kind = 'counterpart' AND a.state IN ('wanted', 'granted') "
                "AND a.parked IS NULL AND r.state = 'owed' AND e.state = 'open' "
                "AND NOT EXISTS (SELECT 1 FROM invocations i WHERE i.assignment_id = "
                "a.assignment_id AND i.state IN ('intended', 'uncertain', 'returned'))",
                (policy.patience, project_id),
            )
        ).fetchall()
    async with pool.connection() as connection:
        waited = await (
            await connection.execute(
                "SELECT exchange_id FROM exchanges e WHERE project_id = %s AND state = 'waiting' "
                "AND waiting_for = 'counterpart' AND used < allowance AND NOT EXISTS (SELECT 1 "
                "FROM assignments a WHERE a.kind = 'counterpart' AND a.state IN ('wanted', "
                "'granted') AND a.issued_on->>'exchange_id' = e.exchange_id::text)",
                (project_id,),
            )
        ).fetchall()
    for each in waited:
        # A review that waited only for want of a counterpart is taken up again by one that
        # has appeared (S4-2.5, S4-S3B-1.5): the item closes as the work is wanted, and a
        # waiver sent for the wait as it was is stale.
        async with pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            review = await (
                await connection.execute(
                    "SELECT * FROM exchanges WHERE exchange_id = %s AND state = 'waiting' "
                    "AND waiting_for = 'counterpart' FOR UPDATE",
                    (each["exchange_id"],),
                )
            ).fetchone()
            if review is None or review["used"] >= review["allowance"]:
                continue
            eligible, _ = await _eligible_hosts(connection, review, good_for)
            if not eligible:
                continue
            if await offer_to_a_counterpart(connection, dict(review)):
                await append_event(
                    connection,
                    project_id,
                    "exchange.counterpart_returned",
                    subject_id=str(review["exchange_id"]),
                    payload={"hosts": eligible, "what": "its round is offered again"},
                )
    async with pool.connection() as connection:
        set_aside = await (
            await connection.execute(
                # A counterpart's call the Product Owner set aside: the work is parked and
                # nobody is asked about it any more. The review goes on without it.
                "SELECT (a.issued_on->>'round_id')::uuid AS round_id, e.exchange_id "
                "FROM assignments a JOIN exchange_rounds r ON r.round_id = "
                "(a.issued_on->>'round_id')::uuid JOIN exchanges e USING (exchange_id) "
                "WHERE a.project_id = %s AND a.kind = 'counterpart' AND a.state IN "
                "('wanted', 'granted') AND a.parked IS NOT NULL AND r.state = 'owed' "
                "AND e.state = 'open' AND NOT EXISTS (SELECT 1 FROM inbox_items i JOIN "
                "invocations v USING (invocation_id) WHERE v.assignment_id = a.assignment_id "
                "AND i.state = 'open')",
                (project_id,),
            )
        ).fetchall()
    for each in set_aside:
        async with pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            await append_event(
                connection,
                project_id,
                "exchange.counterpart_unavailable",
                subject_id=str(each["exchange_id"]),
                payload={
                    "round_id": str(each["round_id"]),
                    "why": "the Product Owner set the counterpart's call aside",
                },
            )
            await counterpart_unavailable(connection, each["round_id"], "set_aside")
    for each in owed:
        async with pool.connection() as connection, connection.transaction():
            await lock_gate(connection, project_id, exclusive=True)
            # Asked again under the lock: a worker may have been admitted a call meanwhile.
            busy = await (
                await connection.execute(
                    "SELECT 1 FROM assignments a WHERE a.assignment_id = %s AND (a.state NOT IN "
                    "('wanted', 'granted') OR a.parked IS NOT NULL OR EXISTS (SELECT 1 FROM "
                    "invocations i WHERE i.assignment_id = a.assignment_id AND i.state IN "
                    "('intended', 'uncertain', 'returned')) "
                    # Or a call of an earlier round of the exchange is running: whatever it
                    # turns out to be, its slot may come back (S4-S3A-1.10).
                    "OR EXISTS (SELECT 1 FROM invocations i JOIN assignments b USING "
                    "(assignment_id) WHERE b.kind = 'counterpart' AND b.issued_on->>'exchange_id' "
                    "= a.issued_on->>'exchange_id' AND i.state IN ('intended', 'returned')))",
                    (each["assignment_id"],),
                )
            ).fetchone()
            if busy is not None:
                continue
            feature = await (
                await connection.execute(
                    "SELECT e.feature_id, e.used, e.allowance FROM exchanges e "
                    "WHERE e.exchange_id = %s FOR UPDATE",
                    (each["exchange_id"],),
                )
            ).fetchone()
            assert feature is not None
            if await closure_of_feature(connection, project_id, feature["feature_id"]) is not None:
                # Paused, or otherwise stopped: no worker is admitted a call now, and the
                # review is not given up for want of one (S4-S3A-1.11).
                continue
            # The allowance as it is now, under the lock: a slot may have come back.
            used = feature["used"] >= feature["allowance"]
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
            await counterpart_unavailable(
                connection, each["round_id"], "allowance" if used else "counterpart"
            )
