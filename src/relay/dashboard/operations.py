"""The dashboard's operations page (slice 7, step 3): who is working, what is owed, what
waits for the Product Owner with the command for each, budgets and policies as they
stand, and the health of the queues.

What is PostgreSQL's is the record, and is read whole whether or not Redis can be
reached. What is Redis's is transport, labelled as that, and only observed: this module
asks Redis whether a key exists, how long a stream is, what its groups have pending, and
what the installation's control marker says. It never creates a stream or a group, and
never reads an entry (S7-1.9, S7-2.8)."""

from __future__ import annotations

import asyncio
from typing import Any

from relay.application import autonomy, budgets
from relay.application.inbox import (
    COUNTERPART_NEEDED,
    FINAL_CHECK,
    PARKED_CALL,
    REFUSED_PUSH,
    items_in,
)
from relay.application.leadership import installation_of
from relay.application.workers import is_alive
from relay.runtime import WORKER_ROLES

# How long Redis is waited for before its health is said to be unknown, in seconds.
PATIENCE = 2.0

# The command that does each thing that can be done to an item, by the action as the
# inbox names it, with its project named and the item's whole identity: copied into a
# terminal that sits in another project, it is still of this one (S7-2.9, D-23).
_COMMAND = {
    "approve": "relay approve {item} --project {project}",
    "request-changes": 'relay request-changes {item} --reason "..." --project {project}',
    "reject": 'relay reject {item} --reason "..." --project {project}',
    "retry": "relay retry {item} --project {project}",
    "set-aside": "relay set-aside {item} --project {project}",
    "answer": 'relay answer {item} "..." --project {project}',
    "waive": "relay waive {item} --project {project}",
}
# What `relay budget raise` is given for each limit a budget can have reached.
_RAISES = {"calls": "--calls N", "cost": "--cost X", "tokens": "--tokens N"}


def commands_for(
    project_id: str,
    item_id: str,
    kind: str,
    actions: tuple[str, ...],
    reached: tuple[str, ...] = (),
    more_calls_for: str | None = None,
) -> list[str]:
    """The command for each thing that can be done to an item, as the command line takes
    it for an item of this kind (S7-S3-1.1, S7-S3-1.2). An action with no command here is
    said to have none, and is not passed over in silence."""
    commands = []
    for action in actions:
        if action == "retry" and more_calls_for is not None:
            # Its review has no call left: a retry alone would be refused. More are
            # allowed first, of the feature, and then it is retried (S7-S3-2.5).
            commands.append(f"relay extend {more_calls_for} N --project {project_id}")
            # Each is a command as it is typed, and nothing else: that they are to be
            # run in this order is said beside them, not in them (S7-S3-3.1).
            commands.append(f"relay retry {item_id} --project {project_id}")
        elif action == "retry" and kind == REFUSED_PUSH:
            # A refused push is retried with a reason; a parked call with none.
            commands.append(f'relay retry {item_id} --reason "..." --project {project_id}')
        elif action == "raise":
            # Each limit it has reached: raising another leaves it stopped.
            wanted = " ".join(_RAISES[each] for each in reached if each in _RAISES)
            commands.append(
                f"relay budget raise {item_id} {wanted or '--calls N'} --project {project_id}"
            )
        elif action in _COMMAND:
            commands.append(_COMMAND[action].format(item=item_id, project=project_id))
        else:
            commands.append(f"({action}: see `relay show {item_id} --project {project_id}`)")
    return [*commands, f"relay show {item_id} --project {project_id}"]


async def _checks(connection: Any, project_id: str, gate_id: str) -> list[dict[str, Any]]:
    """The checks of a final check that failed, from the gate's own batch: each with the
    execution that ran it, what its contract expects in full, whether it was satisfied
    and how its run ended. What the run printed is not read (S7-1.3, S7-S3-2.4)."""
    runs = await (
        await connection.execute(
            "SELECT o.name, o.contract->'expect' AS expected, r.satisfied, e.exit_code, "
            "e.execution_id, e.ineligibility FROM gates g JOIN completion_receipts r "
            "ON r.batch_id::text = g.manifest->>'batch_id' JOIN obligations o "
            "USING (obligation_id) JOIN executions e USING (execution_id) "
            "WHERE g.project_id = %s AND g.gate_id::text = %s ORDER BY o.name",
            (project_id, gate_id),
        )
    ).fetchall()
    return [
        {
            "check": run["name"],
            "execution": str(run["execution_id"]),
            # The contract's own expectation, whole: the oracle compares all of it.
            "expected_exit_code": (run["expected"] or {}).get("exit_code"),
            "expected_output": (run["expected"] or {}).get("stdout"),
            "satisfied": run["satisfied"],
            "exit_code": run["exit_code"],
            "why_the_run_does_not_count": run["ineligibility"],
        }
        for run in runs
    ]


async def _more_calls_for(connection: Any, project_id: str, item: Any) -> str | None:
    """The feature whose review must be allowed more calls before this item can be
    retried, if a retry would otherwise be refused for want of one."""
    if item.kind == COUNTERPART_NEEDED:
        return item.evidence.get("feature") if item.evidence.get("to_allow_more_calls") else None
    if item.kind != PARKED_CALL:
        return None
    row = await (
        await connection.execute(
            "SELECT x.feature_id FROM invocations v JOIN assignments a USING (assignment_id) "
            "JOIN exchanges x ON x.exchange_id::text = a.issued_on->>'exchange_id' "
            "WHERE v.project_id = %s AND v.invocation_id::text = %s AND a.kind = 'counterpart' "
            "AND x.used >= x.allowance",
            (project_id, item.item_id),
        )
    ).fetchone()
    return None if row is None else str(row["feature_id"])


async def record(connection: Any, project_id: str) -> dict[str, Any]:
    """What PostgreSQL has of the project's operation, from one snapshot."""
    workers = await (
        await connection.execute(
            "SELECT worker_id, role, host, started_at FROM workers ORDER BY role, started_at"
        )
    ).fetchall()
    faults = await (
        await connection.execute(
            # A worker's fault as it was seen in this project, and in no other (S7-1.2).
            "SELECT worker_id, kind, model, effort, remedy FROM worker_faults "
            "WHERE project_id = %s AND cleared_at IS NULL",
            (project_id,),
        )
    ).fetchall()
    # The facts `relay status` reads of each piece of work, and Relay's own words for
    # them: nothing a provider said, and no command without its project (S7-S3-2.1,
    # S7-S3-2.3).
    owed = await (
        await connection.execute(
            "SELECT a.kind, a.role, a.state, a.parked, a.granted_worker, "
            "coalesce(a.behaviour_id, a.story_id, a.feature_id) AS of, "
            "a.grant_id IS NOT NULL AS taken, "
            # What stops its scope: a pause, a question another piece of work asked, a
            # budget used up (S7-S3-2.2).
            "standing(a.project_id, a.feature_id, a.story_id) AS stopped, "
            "a.not_before > clock_timestamp() AS waits, a.not_before, "
            "EXISTS (SELECT 1 FROM questions q WHERE q.asked_for = a.assignment_id "
            "AND q.state = 'open') AS asking, "
            "EXISTS (SELECT 1 FROM inbox_items i JOIN invocations v USING (invocation_id) "
            "WHERE v.assignment_id = a.assignment_id AND i.state = 'open') AS asked_about, "
            "extract(epoch FROM clock_timestamp() - a.created_at)::int AS owed_for, "
            "extract(epoch FROM clock_timestamp() - a.held_since)::int AS held_for "
            "FROM assignments a WHERE a.project_id = %s "
            "AND a.state IN ('wanted', 'granted', 'asked') ORDER BY a.created_at",
            (project_id,),
        )
    ).fetchall()
    flying = await (
        await connection.execute(
            "SELECT v.invocation_id, v.role, v.provider, v.model, v.worker_id, "
            "coalesce(a.behaviour_id, a.story_id, a.feature_id) AS of, "
            "extract(epoch FROM clock_timestamp() - v.started_at)::int AS for_seconds "
            "FROM invocations v JOIN assignments a USING (assignment_id) "
            "WHERE v.project_id = %s AND v.state = 'intended' "
            # And a turn of the Interpreter's that is still being answered: a call of the
            # project's, and of no feature. One past its deadline is not in flight: it is
            # one nobody knows the end of (S7-S3-1.7).
            "UNION ALL SELECT t.turn_id, t.role, 'claude', t.model, NULL, 'the project', "
            "extract(epoch FROM clock_timestamp() - t.started_at)::int FROM conversation_turns t "
            "WHERE t.project_id = %s AND t.state = 'intended' AND (t.gives_up_at IS NULL "
            "OR t.gives_up_at >= clock_timestamp()) ORDER BY 7 DESC",
            (project_id, project_id),
        )
    ).fetchall()
    counts = await (
        await connection.execute(
            "SELECT (SELECT count(*) FROM outbox WHERE published_at IS NULL "
            "AND envelope->>'project_id' = %s) AS unpublished, "
            "(SELECT count(*) FROM dead_letters WHERE project_id = %s) AS dead_letters",
            (project_id, project_id),
        )
    ).fetchone()
    waiting = await items_in(connection, project_id, with_output=False)
    features = await (
        await connection.execute(
            "SELECT feature_id, state, closed_by FROM features WHERE project_id = %s "
            "ORDER BY feature_id",
            (project_id,),
        )
    ).fetchall()
    policies = await (
        await connection.execute(
            # With whether its hours have passed, by the database's clock: on record it
            # is still on, and the next gate will wait (S7-S3-1.9).
            "SELECT DISTINCT ON (feature_id) *, (state = 'on' AND deadline IS NOT NULL "
            "AND clock_timestamp() >= deadline) AS hours_passed "
            "FROM autonomy_policies WHERE project_id = %s "
            "ORDER BY feature_id, revision DESC",
            (project_id,),
        )
    ).fetchall()
    alive = {each["worker_id"]: await is_alive(connection, each["worker_id"]) for each in workers}
    more = {each.item_id: await _more_calls_for(connection, project_id, each) for each in waiting}
    return {
        # Workers serve the installation, and are shown as that: who is alive is not a
        # fact of one project.
        "workers": [
            {
                "worker": str(each["worker_id"]),
                "role": each["role"],
                "host": each["host"],
                "alive": alive[each["worker_id"]],
                # Which profile it cannot serve, and what Relay says to do about it: a
                # worker that can serve another is still alive for that one (S7-S3-1.8).
                "cannot_launch": [
                    {
                        "kind": fault["kind"],
                        "model": fault["model"],
                        "effort": fault["effort"],
                        "remedy": fault["remedy"],
                    }
                    for fault in faults
                    if fault["worker_id"] == each["worker_id"]
                ],
            }
            for each in workers
            if alive[each["worker_id"]]
            or any(fault["worker_id"] == each["worker_id"] for fault in faults)
        ],
        "roles_with_no_worker": [
            role
            for role in WORKER_ROLES
            if not any(each["role"] == role and alive[each["worker_id"]] for each in workers)
        ],
        "owed": [
            _owed(each, alive)
            for each in owed
            # Work that asked, and whose question was answered, is done with: what the
            # answer left owed is another piece of work, in this list itself.
            if each["state"] != "asked" or each["asking"]
        ],
        "calls_in_flight": [
            {
                "call": str(each["invocation_id"]),
                "role": each["role"],
                "of": each["of"],
                "asked_for": f"{each['provider']} / {each['model']}",
                "worker": None if each["worker_id"] is None else str(each["worker_id"]),
                # Its worker has gone, and nothing has yet settled the call: the
                # provider may still answer, and nobody is there to hear (S7-S3-2.6).
                "worker_gone": each["worker_id"] is not None
                and not alive.get(each["worker_id"], False),
                "for_seconds": each["for_seconds"],
            }
            for each in flying
        ],
        "waiting_for_you": [
            {
                "item": each.item_id,
                "kind": each.kind,
                "about": each.about,
                "since": str(each.waiting_since),
                "commands": commands_for(
                    project_id,
                    each.item_id,
                    each.kind,
                    tuple(each.actions),
                    tuple(each.evidence.get("reached") or ()),
                    more[each.item_id],
                ),
                # More calls are allowed first, and then it is retried.
                "in_this_order": more[each.item_id] is not None,
                "checks": (
                    await _checks(connection, project_id, each.item_id)
                    if each.kind == FINAL_CHECK
                    else []
                ),
            }
            for each in waiting
        ],
        # What can be done to each feature itself, which no item waits for: pause it,
        # resume it, cancel it, each with its project (D-23, S7-S3-1.6).
        "features": [
            {
                "feature": each["feature_id"],
                "state": each["closed_by"] or each["state"],
                "commands": (
                    []
                    if each["closed_by"] == "cancelled" or each["state"] == "completed"
                    else [
                        f"relay resume {each['feature_id']} --project {project_id}"
                        if each["closed_by"] == "paused"
                        else f'relay pause {each["feature_id"]} --reason "..." --project {project_id}',
                        f'relay cancel {each["feature_id"]} --reason "..." --project {project_id}',
                    ]
                ),
            }
            for each in features
        ],
        "budgets": await budgets.of_project(connection, project_id),
        "policies": [
            {
                **autonomy.facts(each),
                "counted": await autonomy.counted(connection, each),
                "hours_passed": each["hours_passed"],
            }
            for each in policies
        ],
        "unpublished": counts["unpublished"],
        "dead_letters": counts["dead_letters"],
        "installation": await installation_of(connection),
        "term": await _term(connection),
    }


def _owed(each: Any, alive: dict[Any, bool]) -> dict[str, Any]:
    """A piece of work owed, and how it stands, in Relay's own words."""
    taken, held_by = each["state"] == "granted", each["granted_worker"]
    gone = taken and held_by is not None and not alive.get(held_by, False)
    state = (
        "stopped, waiting for you"
        if each["parked"] and each["asked_about"]
        else "stopped, and set aside by you"
        if each["parked"]
        else "waiting on a question to you"
        if each["state"] == "asked"
        # What is known, and no more: what becomes of it is recovery's to find, and it
        # may be the person who is asked (S7-S3-3.2).
        else "taken up by a worker whose lock has since gone: its call may still answer"
        if gone
        else "taken up"
        if taken
        else f"stopped: {each['stopped']}"
        if each["stopped"]
        # Its calls gave nothing, and it waits before another: when, and not what a
        # provider said of it.
        else f"waiting until {each['not_before']:%Y-%m-%d %H:%M:%S %Z} to be tried again, "
        "after calls that gave nothing"
        if each["waits"]
        else "waiting for the control plane (`relay up`)"
        if each["kind"] in ("red", "integrate", "complete")
        else "waiting for a worker"
    )
    return {
        "work": each["kind"],
        "of": each["of"],
        "to": each["role"],
        "state": state,
        "owed_for_seconds": each["owed_for"],
        "held_by": (
            None if not taken else "the control plane" if held_by is None else str(held_by)
        ),
        "held_for_seconds": each["held_for"] if taken else None,
    }


async def term_now(connection: Any) -> int:
    """The installation's term as it is now: asked again after Redis was looked at, since
    a control plane that started meanwhile may use another Redis, and the one looked at
    would then be the old one (S7-S3-3.5)."""
    return await _term(connection)


async def _term(connection: Any) -> int:
    row = await (await connection.execute("SELECT term FROM installation")).fetchone()
    return int(row["term"]) if row else 0


async def transport(broker: Any, installation: str, term: int, project_id: str) -> dict[str, Any]:
    """What Redis says of the project's queues, observed and nothing more; or that its
    health is unknown, and why, where it cannot be reached or is not the installation's."""
    try:
        return await asyncio.wait_for(_observed(broker, installation, term, project_id), PATIENCE)
    except Exception as failed:  # noqa: BLE001 - whatever went wrong, the page still shows
        return {
            "known": False,
            "why": f"Redis could not be asked: {type(failed).__name__}",
            "streams": [],
        }


async def _observed(broker: Any, installation: str, term: int, project_id: str) -> dict[str, Any]:
    # Whether this is the Redis the control plane uses, as `relay doctor` asks: by the
    # mark the control plane left in it, and its term.
    marked = await broker.get(f"{installation}:control")
    if marked is None or int(marked) < term:
        return {
            "known": False,
            "why": (
                "this Redis has no mark of the control plane's: it may not be the one Relay uses"
                if marked is None
                else f"this Redis was marked by the control plane of term {int(marked)}, and the "
                f"installation is at term {term}: it is not the one Relay uses now"
            ),
            "streams": [],
        }
    streams = []
    for role in WORKER_ROLES:
        key = f"{installation}:relay:{project_id}:cmd:{role}"
        if not await broker.exists(key):
            streams.append({"role": role, "there": False})
            continue
        groups = [
            each for each in await broker.xinfo_groups(key) if _text(each.get("name")) == role
        ]
        streams.append(
            {
                "role": role,
                "there": True,
                # Kept in the stream, read or not: an acknowledged entry stays until trimmed.
                "retained": await broker.xlen(key),
                # Delivered to a worker and not yet acknowledged.
                "unacknowledged": groups[0].get("pending") if groups else None,
                # Not yet delivered to any worker. None where Redis does not say, or the
                # group has not been made yet: no worker has read this stream.
                "undelivered": groups[0].get("lag") if groups else None,
                "has_a_group": bool(groups),
            }
        )
    return {"known": True, "why": None, "streams": streams}


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
