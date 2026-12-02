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
from relay.application.inbox import FINAL_CHECK, REFUSED_PUSH, items_in
from relay.application.leadership import installation_of
from relay.application.workers import is_alive
from relay.cli.reading import status_in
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
) -> list[str]:
    """The command for each thing that can be done to an item, as the command line takes
    it for an item of this kind (S7-S3-1.1, S7-S3-1.2). An action with no command here is
    said to have none, and is not passed over in silence."""
    commands = []
    for action in actions:
        if action == "retry" and kind == REFUSED_PUSH:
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


def _shown_of(item: Any) -> dict[str, Any]:
    """What an item's page of operations shows of its evidence: for a final check that
    failed, each check with what was expected, whether it was satisfied and how its run
    ended, and never what the run printed (S7-1.3, S7-S3-1.5)."""
    if item.kind != FINAL_CHECK:
        return {}
    return {
        "checks": [
            {
                "check": run.get("check"),
                "expected": _plain_expectation(run.get("expected")),
                "satisfied": run.get("satisfied"),
                "exit_code": run.get("exit_code"),
                "why_the_run_does_not_count": run.get("why_the_run_does_not_count"),
            }
            for run in item.evidence.get("observed") or []
            if isinstance(run, dict)
        ]
    }


def _plain_expectation(expected: Any) -> str:
    if not isinstance(expected, dict):
        return "not said"
    said = [f"exit code {expected['exit_code']}"] if "exit_code" in expected else []
    if "stdout" in expected:
        said.append(f"printing {str(expected['stdout'])[:200]!r}")
    return ", ".join(said) or "not said"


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
    # As `relay status` and the board have it, by the same read: work whose question was
    # answered or whose call was set aside is not said to wait for anyone, and what only
    # the control plane can take up is said to be the control plane's (S7-S3-1.3,
    # S7-S3-1.4).
    standing_now = await status_in(connection, project_id, for_the_board=True)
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
    waiting = await items_in(connection, project_id)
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
            {
                "work": each["work"],
                "of": each["of"],
                "to": each["to"],
                "state": each["state"],
                "owed_for_seconds": each["owed_for_seconds"],
                "held_by": (
                    "the control plane" if each["holder"] == "control plane" else each["held_by"]
                ),
                "held_for_seconds": each["held_for_seconds"],
            }
            for each in standing_now["owed"]
        ],
        "calls_in_flight": [
            {
                "call": str(each["invocation_id"]),
                "role": each["role"],
                "of": each["of"],
                "asked_for": f"{each['provider']} / {each['model']}",
                "worker": None if each["worker_id"] is None else str(each["worker_id"]),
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
                ),
                **_shown_of(each),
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
