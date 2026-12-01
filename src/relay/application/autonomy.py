"""Bounded autonomy (slice 6, step 2). A feature's policy, set by the Product Owner,
under which Relay approves story gates and nothing else, within limits. What it has
consumed is kept with its revision. A limit reached ends it, and the gate is the
person's, as it is with no policy at all."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

# Who a gate decided under a policy is decided by.
AUTONOMY = "relay/autonomy"

# A call that ended giving nothing usable: what a limit on retries counts (S6-1.8).
GAVE_NOTHING = ("rejected", "errored", "throttled")


class AutonomyRefused(ValueError):
    """A policy that cannot be: said before anything is changed."""


@dataclass(frozen=True)
class Bounds:
    """What a policy may do. A count of stories always: the one bound that can always be
    measured (S6-1.3)."""

    stories: int
    hours: Decimal | None = None
    cost_usd: Decimal | None = None
    retries: int | None = None
    findings: int | None = None


async def in_force(
    connection: Connection, project_id: str, feature_id: str, *, lock: bool = False
) -> dict[str, Any] | None:
    return await (
        await connection.execute(
            "SELECT * FROM autonomy_policies WHERE project_id = %s AND feature_id = %s "
            "AND state = 'on'" + (" FOR UPDATE" if lock else ""),
            (project_id, feature_id),
        )
    ).fetchone()


async def latest(connection: Connection, project_id: str, feature_id: str) -> dict[str, Any] | None:
    return await (
        await connection.execute(
            "SELECT * FROM autonomy_policies WHERE project_id = %s AND feature_id = %s "
            "ORDER BY revision DESC LIMIT 1",
            (project_id, feature_id),
        )
    ).fetchone()


def facts(policy: Mapping[str, Any]) -> dict[str, Any]:
    """A policy revision as it is shown and written on the ledger."""
    return {
        "policy_id": str(policy["policy_id"]),
        "feature_id": policy["feature_id"],
        "revision": policy["revision"],
        "state": policy["state"],
        "limits": {
            "stories": policy["stories_limit"],
            "hours": None if policy["hours_limit"] is None else str(policy["hours_limit"]),
            "cost_usd": (
                None if policy["cost_limit_usd"] is None else str(policy["cost_limit_usd"])
            ),
            "retries": policy["retries_limit"],
            "findings": policy["findings_limit"],
        },
        "stories_approved": policy["stories_approved"],
        "set_by": policy["set_by"],
        "set_at": policy["set_at"].isoformat(),
        "deadline": None if policy["deadline"] is None else policy["deadline"].isoformat(),
        "ended_because": policy["ended_because"],
    }


async def turn_on(
    connection: Connection, project_id: str, feature_id: str, bounds: Bounds, by: str
) -> dict[str, Any]:
    """A new revision, in force from now. One in force is replaced by it: what that one
    had left is not carried over. The caller holds the feature's lock."""
    if bounds.stories <= 0:
        raise AutonomyRefused("a policy approves at least one story: --stories N, above nought")
    if bounds.hours is not None and not (bounds.hours.is_finite() and bounds.hours > 0):
        raise AutonomyRefused("--hours is a number above nought")
    if bounds.cost_usd is not None and not (bounds.cost_usd.is_finite() and bounds.cost_usd >= 0):
        raise AutonomyRefused("--cost is a number of US dollars, not negative")
    if any(each is not None and each < 0 for each in (bounds.retries, bounds.findings)):
        raise AutonomyRefused("a limit cannot be negative")
    if bounds.stories > 2**31 - 1 or any(
        each is not None and each > 2**31 - 1 for each in (bounds.retries, bounds.findings)
    ):
        raise AutonomyRefused("that is more than a policy can hold")
    before = await in_force(connection, project_id, feature_id, lock=True)
    if before is not None:
        await connection.execute(
            "UPDATE autonomy_policies SET state = 'off', ended_at = clock_timestamp(), "
            "ended_because = 'replaced' WHERE policy_id = %s",
            (before["policy_id"],),
        )
    last = await latest(connection, project_id, feature_id)
    policy = await (
        await connection.execute(
            "INSERT INTO autonomy_policies (policy_id, project_id, feature_id, revision, state, "
            "stories_limit, hours_limit, cost_limit_usd, retries_limit, findings_limit, set_by, "
            "deadline) VALUES (%s, %s, %s, %s, 'on', %s, %s, %s, %s, %s, %s, "
            "clock_timestamp() + make_interval(secs => %s::numeric * 3600)) RETURNING *",
            (
                uuid.uuid7(),
                project_id,
                feature_id,
                (last["revision"] if last else 0) + 1,
                bounds.stories,
                bounds.hours,
                bounds.cost_usd,
                bounds.retries,
                bounds.findings,
                by,
                bounds.hours,
            ),
        )
    ).fetchone()
    assert policy is not None
    await append_event(
        connection,
        project_id,
        "autonomy.changed",
        subject_id=feature_id,
        payload={"to": "on", "by": by, **facts(policy),
                 "replaces": None if before is None else before["revision"]},
    )  # fmt: skip
    return policy


async def turn_off(
    connection: Connection, project_id: str, feature_id: str, by: str
) -> dict[str, Any] | None:
    """The policy in force is off from now. None if none was."""
    policy = await in_force(connection, project_id, feature_id, lock=True)
    if policy is None:
        return None
    off = await _end(connection, policy, "off", "turned off")
    await append_event(
        connection,
        project_id,
        "autonomy.changed",
        subject_id=feature_id,
        payload={"to": "off", "by": by, **facts(off)},
    )
    return off


async def _end(
    connection: Connection, policy: Mapping[str, Any], state: str, because: str
) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "UPDATE autonomy_policies SET state = %s, ended_at = clock_timestamp(), "
            "ended_because = %s WHERE policy_id = %s RETURNING *",
            (state, because, policy["policy_id"]),
        )
    ).fetchone()
    assert row is not None
    return row


async def bind(connection: Connection, project_id: str, feature_id: str, call: uuid.UUID) -> None:
    """At admission: the call counts under the revision then in force, whatever is in
    force when its cost or its failure comes to be known (S6-2.6)."""
    await connection.execute(
        "UPDATE invocations SET autonomy_policy = (SELECT policy_id FROM autonomy_policies "
        "WHERE project_id = %s AND feature_id = %s AND state = 'on') WHERE invocation_id = %s",
        (project_id, feature_id, call),
    )


async def counted(connection: Connection, policy: Mapping[str, Any]) -> dict[str, Any]:
    """What a policy's limits are measured against, now."""
    calls = await (
        await connection.execute(
            "SELECT count(*) FILTER (WHERE state = ANY(%s)) AS retries, "
            # Unknown: in flight or of unknown end, or ended with no price. One proved
            # never to have started cost nothing, and that is known (S6-3.4).
            "count(*) FILTER (WHERE state IN ('intended', 'uncertain') OR (state <> "
            "'not_started' AND provider_cost_usd IS NULL AND estimated_cost_usd IS NULL)) "
            "AS of_unknown_cost, coalesce(sum(coalesce(provider_cost_usd, estimated_cost_usd)) "
            "FILTER (WHERE state <> 'not_started'), 0) AS cost_known "
            "FROM invocations WHERE autonomy_policy = %s",
            (list(GAVE_NOTHING), policy["policy_id"]),
        )
    ).fetchone()
    findings = await (
        await connection.execute(
            # By the identity each was first raised under: one that stands in a later
            # round, or is carried to a successor review, is the same finding (S6-1.8).
            "SELECT (SELECT count(*) FROM findings f JOIN behaviours b "
            "ON b.project_id = f.project_id AND b.behaviour_id = f.behaviour_id "
            "JOIN stories s ON s.project_id = b.project_id AND s.story_id = b.story_id "
            "WHERE f.project_id = %s AND s.feature_id = %s AND f.raised_at >= %s) "
            "+ (SELECT count(*) FROM exchange_findings x JOIN exchanges e USING (exchange_id) "
            "WHERE e.project_id = %s AND e.feature_id = %s AND x.inherited_of IS NULL "
            "AND x.raised_at >= %s) AS findings",
            (policy["project_id"], policy["feature_id"], policy["set_at"]) * 2,
        )
    ).fetchone()
    assert calls is not None and findings is not None
    return {
        "stories_approved": policy["stories_approved"],
        "retries": calls["retries"],
        "findings": findings["findings"],
        "cost_usd_known": str(calls["cost_known"]),
        "calls_of_unknown_cost": calls["of_unknown_cost"],
    }


async def check_limits(
    connection: Connection, project_id: str, feature_id: str, *, reached_by: str | None = None
) -> None:
    """End the policy in force if its retries or its findings have reached their limit:
    called in the transaction that records what may have reached it, and naming it
    (S6-1.8). The feature is not stopped: its work goes on to the gate, and waits there
    for the person."""
    policy = await in_force(connection, project_id, feature_id, lock=True)
    if policy is None:
        return
    now = await counted(connection, policy)
    for limit in ("retries", "findings"):
        most = policy[f"{limit}_limit"]
        if most is not None and now[limit] >= most:
            await _reached(connection, policy, limit, now[limit], reached_by)
            return


async def finding_raised(
    connection: Connection, project_id: str, behaviour_id: str, finding: str
) -> None:
    """A finding has just been raised against a behaviour: its feature's policy is ended
    here if that reaches its limit."""
    of = await (
        await connection.execute(
            "SELECT s.feature_id FROM behaviours b JOIN stories s ON s.project_id = b.project_id "
            "AND s.story_id = b.story_id WHERE b.project_id = %s AND b.behaviour_id = %s",
            (project_id, behaviour_id),
        )
    ).fetchone()
    if of is not None:
        await check_limits(connection, project_id, of["feature_id"], reached_by=finding)


async def failed(connection: Connection, call: uuid.UUID) -> None:
    """A call has just ended giving nothing. It counts once, by its identity, against the
    revision it was admitted under, and against no later one (S6-2.6)."""
    of = await (
        await connection.execute(
            "SELECT p.* FROM invocations i JOIN autonomy_policies p ON p.policy_id = "
            "i.autonomy_policy WHERE i.invocation_id = %s AND p.state = 'on' FOR UPDATE OF p",
            (call,),
        )
    ).fetchone()
    if of is None or of["retries_limit"] is None:
        return
    now = await counted(connection, of)
    if now["retries"] >= of["retries_limit"]:
        await _reached(connection, of, "retries", now["retries"], str(call))


async def _reached(
    connection: Connection, policy: Mapping[str, Any], limit: str, count: Any, by: str | None
) -> None:
    ended = await _end(connection, policy, "ended", f"limit reached: {limit}")
    await append_event(
        connection,
        policy["project_id"],
        "autonomy.limit_reached",
        subject_id=policy["feature_id"],
        payload={"limit": limit, "count": count, "reached_by": by, **facts(ended)},
    )


async def may_approve(
    connection: Connection, policy: Mapping[str, Any], verdict: str | None
) -> tuple[bool, str]:
    """Whether the policy approves a story gate opening now, and why not if not. The
    caller holds the decision's locks and the policy's row: the deadline is read against
    the database's clock here, after them (S6-3.5). A limit found reached here ends the
    policy."""
    if verdict != "met":
        return False, (
            "the Analyst's assessment has no verdict: it was made before there was one"
            if verdict is None
            else f"the Analyst's verdict is {verdict}"
        )
    late = await (
        await connection.execute("SELECT clock_timestamp() >= %s AS late", (policy["deadline"],))
    ).fetchone()
    assert late is not None
    now = await counted(connection, policy)
    if policy["deadline"] is not None and late["late"]:
        await _reached(connection, policy, "hours", str(policy["hours_limit"]), None)
        return False, f"the policy's {policy['hours_limit']} hour(s) have passed"
    if policy["stories_approved"] >= policy["stories_limit"]:
        await _reached(connection, policy, "stories", policy["stories_approved"], None)
        return False, (
            f"the policy has approved the {policy['stories_limit']} story(ies) it was set for"
        )
    for limit in ("retries", "findings"):
        most = policy[f"{limit}_limit"]
        if most is not None and now[limit] >= most:
            await _reached(connection, policy, limit, now[limit], None)
            return False, f"{now[limit]} {limit} under this policy: its limit of {most} is reached"
    if policy["cost_limit_usd"] is not None:
        if now["calls_of_unknown_cost"]:
            # Not ended: a later report may make the cost known for the next gate.
            return False, (
                "cost under this policy cannot be known: "
                f"{now['calls_of_unknown_cost']} call(s) have no price, or have not ended"
            )
        if Decimal(now["cost_usd_known"]) >= policy["cost_limit_usd"]:
            await _reached(connection, policy, "cost", now["cost_usd_known"], None)
            return False, (
                f"{now['cost_usd_known']} US dollars at API prices used under this policy, "
                f"at or over its limit of {policy['cost_limit_usd']}"
            )
    return True, ""


async def approved(connection: Connection, policy: Mapping[str, Any]) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "UPDATE autonomy_policies SET stories_approved = stories_approved + 1 "
            "WHERE policy_id = %s RETURNING *",
            (policy["policy_id"],),
        )
    ).fetchone()
    assert row is not None
    return row
