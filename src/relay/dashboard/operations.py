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
from relay.application.inbox import items_in
from relay.application.leadership import installation_of
from relay.application.workers import is_alive
from relay.runtime import WORKER_ROLES

# How long Redis is waited for before its health is said to be unknown, in seconds.
PATIENCE = 2.0

# The command that does each thing that can be done to an item, with its project named
# and the item's whole identity: copied into a terminal that sits in another project, it
# is still of this one (S7-2.9, D-23).
_COMMAND = {
    "approve": "relay approve {item} --project {project}",
    "request_changes": 'relay request-changes {item} --reason "..." --project {project}',
    "reject": 'relay reject {item} --reason "..." --project {project}',
    "retry": "relay retry {item} --project {project}",
    "set_aside": "relay set-aside {item} --project {project}",
    "answer": 'relay answer {item} "..." --project {project}',
    "waive": "relay waive {item} --project {project}",
    "raise": "relay budget raise {item} --calls N --project {project}",
}


def commands_for(project_id: str, item_id: str, actions: tuple[str, ...]) -> list[str]:
    return [
        _COMMAND[each].format(item=item_id, project=project_id)
        for each in actions
        if each in _COMMAND
    ] + [f"relay show {item_id} --project {project_id}"]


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
            "SELECT worker_id, boundary, kind FROM worker_faults "
            "WHERE project_id = %s AND cleared_at IS NULL",
            (project_id,),
        )
    ).fetchall()
    owed = await (
        await connection.execute(
            "SELECT a.kind, a.role, a.state, a.parked, a.granted_worker, "
            "coalesce(a.behaviour_id, a.story_id, a.feature_id) AS of, "
            "standing(a.project_id, a.feature_id, a.story_id) AS stopped, "
            "a.not_before > clock_timestamp() AS waits, a.not_before, "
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
            "WHERE v.project_id = %s AND v.state = 'intended' ORDER BY v.started_at",
            (project_id,),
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
    policies = await (
        await connection.execute(
            "SELECT DISTINCT ON (feature_id) * FROM autonomy_policies WHERE project_id = %s "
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
                "cannot_launch": sorted(
                    f"{fault['boundary']}: {fault['kind']}"
                    for fault in faults
                    if fault["worker_id"] == each["worker_id"]
                ),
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
                "work": each["kind"],
                "of": each["of"],
                "to": each["role"],
                "state": (
                    "stopped, waiting for you"
                    if each["parked"]
                    else f"stopped: {each['stopped']}"
                    if each["stopped"] and each["state"] != "granted"
                    else "waiting on a question to you"
                    if each["state"] == "asked"
                    else f"waiting until {each['not_before']:%Y-%m-%d %H:%M:%S %Z} to be tried again"
                    if each["waits"] and each["state"] != "granted"
                    else "taken up"
                    if each["state"] == "granted"
                    else "waiting for a worker"
                ),
                "owed_for_seconds": each["owed_for"],
                "held_by": None if each["granted_worker"] is None else str(each["granted_worker"]),
                "held_for_seconds": each["held_for"] if each["state"] == "granted" else None,
            }
            for each in owed
        ],
        "calls_in_flight": [
            {
                "call": str(each["invocation_id"]),
                "role": each["role"],
                "of": each["of"],
                "asked_for": f"{each['provider']} / {each['model']}",
                "worker": str(each["worker_id"]),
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
                "commands": commands_for(project_id, each.item_id, tuple(each.actions)),
            }
            for each in waiting
        ],
        "budgets": await budgets.of_project(connection, project_id),
        "policies": [
            {**autonomy.facts(each), "counted": await autonomy.counted(connection, each)}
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
