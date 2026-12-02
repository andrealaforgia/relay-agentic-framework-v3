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


# The longest a policy may run: ten years, well within what a time can hold (S6-S2-3.4).
MOST_HOURS = 87600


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


async def lock_project(connection: Connection, project_id: str) -> None:
    """The project's row before a policy's, by whoever takes both: an event written after
    the policy is locked takes the project's row, and a decision on the policy holds it
    already (S6-S2-1.5)."""
    await connection.execute(
        "SELECT 1 FROM projects WHERE project_id = %s FOR NO KEY UPDATE", (project_id,)
    )


async def in_force(
    connection: Connection, project_id: str, feature_id: str, *, lock: bool = False
) -> dict[str, Any] | None:
    if lock:
        await lock_project(connection, project_id)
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
    if bounds.hours is not None and not (
        bounds.hours.is_finite() and 0 < bounds.hours <= MOST_HOURS
    ):
        raise AutonomyRefused(f"--hours is a number above nought, and at most {MOST_HOURS}")
    if bounds.cost_usd is not None and not (bounds.cost_usd.is_finite() and bounds.cost_usd >= 0):
        raise AutonomyRefused("--cost is a number of US dollars, not negative")
    if any(each is not None and each < 0 for each in (bounds.retries, bounds.findings)):
        raise AutonomyRefused("a limit cannot be negative")
    if bounds.stories > 2**31 - 1 or any(
        each is not None and each > 2**31 - 1 for each in (bounds.retries, bounds.findings)
    ):
        raise AutonomyRefused("that is more than a policy can hold")
    before = await in_force(connection, project_id, feature_id, lock=True)
    if before is not None and await _settle(connection, before, None, None):
        # Its hours had passed, or its cost was at its limit: it ended of that, and the
        # ledger says so, before the one that follows it is set (S6-S2-3.2).
        before = None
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
    if await _settle(connection, policy, None, None):
        # Over already, of a limit: said as that, and there is nothing left to turn off.
        return await latest(connection, project_id, feature_id)
    off = await _end(connection, policy, "off", "turned off")
    await append_event(
        connection,
        project_id,
        "autonomy.changed",
        subject_id=feature_id,
        payload={"to": "off", "by": by, **facts(off)},
    )
    return off


async def retire_for_cancelled(connection: Connection, project_id: str, feature_id: str) -> None:
    """The feature is cancelled: its policy in force is off, here, and says why."""
    policy = await in_force(connection, project_id, feature_id, lock=True)
    if policy is None:
        return
    off = await _end(connection, policy, "off", "the feature was cancelled")
    await append_event(
        connection,
        project_id,
        "autonomy.changed",
        subject_id=feature_id,
        payload={"to": "off", "by": "relay/control-plane", **facts(off)},
    )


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


# A cost that can be one: not negative, and a number. The provider's if it is, else
# Relay's estimate if that is: the figure a budget uses for the same call (S6-S2-1.1).
_COST = (
    "coalesce(CASE WHEN provider_cost_usd >= 0 AND provider_cost_usd < 'Infinity'::numeric "
    "THEN provider_cost_usd END, CASE WHEN estimated_cost_usd >= 0 AND estimated_cost_usd < "
    "'Infinity'::numeric THEN estimated_cost_usd END)"
)


async def counted(connection: Connection, policy: Mapping[str, Any]) -> dict[str, Any]:
    """What a policy's limits are measured against: now, or as it stood when it ended."""
    calls = await (
        await connection.execute(
            "SELECT count(*) FILTER (WHERE autonomy_failure) AS retries, "
            # Unknown: in flight or of unknown end, or ended with no price. One proved
            # never to have started cost nothing, and that is known (S6-3.4).
            "count(*) FILTER (WHERE state IN ('intended', 'uncertain') OR (state <> "
            f"'not_started' AND {_COST} IS NULL)) AS of_unknown_cost, "
            f"coalesce(sum({_COST}) FILTER (WHERE state <> 'not_started'), 0) AS cost_known "
            "FROM invocations WHERE autonomy_policy = %s",
            (policy["policy_id"],),
        )
    ).fetchone()
    findings = await (
        await connection.execute(
            # By the identity each was first raised under: one that stands in a later
            # round, or is carried to a successor review, is the same finding (S6-1.8).
            # Raised while the revision was in force: from when it was set, to when it
            # ended if it has (S6-S2-1.8).
            "SELECT (SELECT count(*) FROM findings f JOIN behaviours b "
            "ON b.project_id = f.project_id AND b.behaviour_id = f.behaviour_id "
            "JOIN stories s ON s.project_id = b.project_id AND s.story_id = b.story_id "
            "WHERE f.project_id = %s AND s.feature_id = %s AND f.raised_at >= %s "
            "AND (%s::timestamptz IS NULL OR f.raised_at <= %s)) "
            "+ (SELECT count(*) FROM exchange_findings x JOIN exchanges e USING (exchange_id) "
            "WHERE e.project_id = %s AND e.feature_id = %s AND x.inherited_of IS NULL "
            "AND x.raised_at >= %s AND (%s::timestamptz IS NULL OR x.raised_at <= %s)) "
            "AS findings",
            (
                policy["project_id"],
                policy["feature_id"],
                policy["set_at"],
                policy["ended_at"],
                policy["ended_at"],
            )
            * 2,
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
    connection: Connection,
    project_id: str,
    feature_id: str,
    limit: str,
    *,
    reached_by: str | None = None,
) -> None:
    """Something has just happened that counts towards `limit` (`retries` or `findings`):
    end the policy in force if that reaches it, naming what did, in the transaction that
    records it (S6-1.8). The feature is not stopped: its work goes on to the gate, and
    waits there for the person."""
    policy = await in_force(connection, project_id, feature_id, lock=True)
    if policy is not None:
        await _settle(connection, policy, limit, reached_by)


async def _settle(
    connection: Connection, policy: Mapping[str, Any], limit: str | None, reached_by: str | None
) -> bool:
    """End a policy that has reached a limit, naming the limit that did: one already
    reached before this event, its hours say, is what ended it, and this event is not
    said to have (S6-S2-2.7). True if it is ended."""
    late = await (
        await connection.execute("SELECT clock_timestamp() >= %s AS late", (policy["deadline"],))
    ).fetchone()
    assert late is not None
    if policy["deadline"] is not None and late["late"]:
        await _reached(connection, policy, "hours", str(policy["hours_limit"]), None)
        return True
    now = await counted(connection, policy)
    if policy["cost_limit_usd"] is not None and (
        Decimal(now["cost_usd_known"]) >= policy["cost_limit_usd"]
    ):
        # Known to be at its limit already, whatever this event is (S6-S2-3.1).
        await _reached(
            connection,
            policy,
            "cost",
            now["cost_usd_known"],
            reached_by if limit == "cost" else None,
        )
        return True
    if limit in ("retries", "findings"):
        most = policy[f"{limit}_limit"]
        if most is not None and now[limit] >= most:
            await _reached(connection, policy, limit, now[limit], reached_by)
            return True
    return False


async def cost_recorded(connection: Connection, call: uuid.UUID) -> None:
    """A call's use has just been recorded. If what is known of the cost under the
    revision that admitted it is now at its limit, the revision ends here, for cost,
    naming the call: not later, of whatever happens next (S6-S2-3.1)."""
    of = await (
        await connection.execute(
            "SELECT p.project_id, p.policy_id FROM invocations i JOIN autonomy_policies p "
            "ON p.policy_id = i.autonomy_policy WHERE i.invocation_id = %s AND p.state = 'on' "
            "AND p.cost_limit_usd IS NOT NULL",
            (call,),
        )
    ).fetchone()
    if of is None:
        return
    await lock_project(connection, of["project_id"])
    policy = await (
        await connection.execute(
            "SELECT * FROM autonomy_policies WHERE policy_id = %s AND state = 'on' FOR UPDATE",
            (of["policy_id"],),
        )
    ).fetchone()
    if policy is not None:
        await _settle(connection, policy, "cost", str(call))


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
        await check_limits(connection, project_id, of["feature_id"], "findings", reached_by=finding)


async def failed(connection: Connection, call: uuid.UUID) -> None:
    """A call has just ended giving nothing, as its recorder classifies endings. It is
    marked, once, by its identity; and counts against the revision it was admitted under,
    if that is still in force, and against no later one (S6-1.8, S6-2.6)."""
    marked = await (
        await connection.execute(
            "UPDATE invocations SET autonomy_failure = true WHERE invocation_id = %s "
            "AND NOT autonomy_failure AND autonomy_policy IS NOT NULL "
            "RETURNING project_id, autonomy_policy",
            (call,),
        )
    ).fetchone()
    if marked is None:
        return
    await connection.execute(
        "SELECT 1 FROM projects WHERE project_id = %s FOR NO KEY UPDATE", (marked["project_id"],)
    )
    of = await (
        await connection.execute(
            "SELECT * FROM autonomy_policies WHERE policy_id = %s AND state = 'on' FOR UPDATE",
            (marked["autonomy_policy"],),
        )
    ).fetchone()
    if of is not None:
        await _settle(connection, of, "retries", str(call))


async def _reached(
    connection: Connection, policy: Mapping[str, Any], limit: str, count: Any, by: str | None
) -> None:
    # What it had consumed, as it ended: kept with the event, since a call admitted under
    # it may yet fail and be marked against it (S6-S2-2.6).
    consumed = await counted(connection, policy)
    ended = await _end(connection, policy, "ended", f"limit reached: {limit}")
    await append_event(
        connection,
        policy["project_id"],
        "autonomy.limit_reached",
        subject_id=policy["feature_id"],
        payload={
            "limit": limit,
            "count": count,
            "reached_by": by,
            "counted_when_it_ended": consumed,
            **facts(ended),
        },
    )


async def may_approve(
    connection: Connection, policy: Mapping[str, Any], verdict: str | None
) -> tuple[bool, str]:
    """Whether the policy approves a story gate opening now, and why not if not. The
    caller holds the decision's locks and the policy's row: the deadline is read against
    the database's clock here, after them (S6-3.5). A limit found reached here ends the
    policy."""
    # The deadline first, whatever the verdict: a policy whose hours have passed is over,
    # and says so, whether or not this gate would have been its to approve (S6-S2-1.6).
    late = await (
        await connection.execute("SELECT clock_timestamp() >= %s AS late", (policy["deadline"],))
    ).fetchone()
    assert late is not None
    if policy["deadline"] is not None and late["late"]:
        await _reached(connection, policy, "hours", str(policy["hours_limit"]), None)
        return False, f"the policy's {policy['hours_limit']} hour(s) have passed"
    if verdict != "met":
        return False, (
            "the Analyst's assessment has no verdict: it was made before there was one"
            if verdict is None
            else f"the Analyst's verdict is {verdict}"
        )
    now = await counted(connection, policy)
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
        if Decimal(now["cost_usd_known"]) >= policy["cost_limit_usd"]:
            # What is known is at the limit already, whatever is not known: no cost is
            # negative (S6-S2-2.5).
            await _reached(connection, policy, "cost", now["cost_usd_known"], None)
            return False, (
                f"{now['cost_usd_known']} US dollars at API prices used under this policy, "
                f"at or over its limit of {policy['cost_limit_usd']}"
            )
        if now["calls_of_unknown_cost"]:
            # Not ended: a later report may make the cost known for the next gate.
            return False, (
                "cost under this policy cannot be known: "
                f"{now['calls_of_unknown_cost']} call(s) have no price, or have not ended"
            )
    return True, ""


async def approved(connection: Connection, policy: Mapping[str, Any]) -> dict[str, Any]:
    """One more story approved under the policy. The last it was set for ends it there,
    in the transaction that spends it: no later gate need come to say so (S6-S2-1.6)."""
    row = await (
        await connection.execute(
            "UPDATE autonomy_policies SET stories_approved = stories_approved + 1 "
            "WHERE policy_id = %s RETURNING *",
            (policy["policy_id"],),
        )
    ).fetchone()
    assert row is not None
    return row


async def spent(connection: Connection, policy: Mapping[str, Any], gate: str) -> None:
    """After an approval is on the ledger: if it was the last the policy was set for, the
    policy ends here, naming the gate that spent it."""
    if policy["stories_approved"] >= policy["stories_limit"]:
        await _reached(connection, policy, "stories", policy["stories_approved"], gate)


async def how_it_ended(connection: Connection, policy: Mapping[str, Any]) -> dict[str, Any] | None:
    """What ended a revision that a limit ended, as the ledger has it: which limit, the
    count, and the call or finding that reached it."""
    row = await (
        await connection.execute(
            "SELECT payload FROM events WHERE project_id = %s AND event_type = "
            "'autonomy.limit_reached' AND payload->>'policy_id' = %s ORDER BY sequence DESC LIMIT 1",
            (policy["project_id"], str(policy["policy_id"])),
        )
    ).fetchone()
    if row is None:
        return None
    said = row["payload"]
    return {
        "limit": said["limit"],
        "count": said["count"],
        "reached_by": said["reached_by"],
        "counted_when_it_ended": said.get("counted_when_it_ended"),
    }
