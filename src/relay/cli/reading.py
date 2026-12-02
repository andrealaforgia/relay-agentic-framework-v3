"""What a person, or a model on their behalf, may read: where things stand, what is
waiting, the roadmap and the ledger. Each is a set of facts read from the record, and its
text and its JSON are the same facts."""

from __future__ import annotations

import dataclasses
from typing import Any

from relay.application.inbox import Item, items_in
from relay.cli.terminal import visible
from relay.persistence.database import Pool


async def status(pool: Pool, project_id: str) -> dict[str, Any]:
    """Each feature and where it stands, with its stories and their behaviours; what is
    owed and to whom; and how much is waiting for the Product Owner."""
    async with pool.connection() as connection:
        return await status_in(connection, project_id)


async def status_in(
    connection: Any, project_id: str, *, for_the_board: bool = False
) -> dict[str, Any]:
    """The same, read on the caller's connection. For the board, each piece of work owed
    also has its own identity, how long it has been owed and held, and who holds it."""
    features = await (
        await connection.execute(
            "SELECT feature_id, problem, state, closed_by FROM features "
            "WHERE project_id = %s ORDER BY feature_id",
            (project_id,),
        )
    ).fetchall()
    stories = await (
        await connection.execute(
            "SELECT story_id, feature_id, title, state FROM stories "
            "WHERE project_id = %s AND state <> 'withdrawn' ORDER BY position, story_id",
            (project_id,),
        )
    ).fetchall()
    behaviours = await (
        await connection.execute(
            "SELECT behaviour_id, story_id, summary, state FROM behaviours "
            "WHERE project_id = %s ORDER BY behaviour_id",
            (project_id,),
        )
    ).fetchall()
    owed = await (
        await connection.execute(
            # Who can act on each, read from what is open now and not from the state
            # the work was left in: work that asked is waiting only while its
            # question is open, and work stopped on a call is waiting for a person
            # only while a person is still being asked about it.
            "SELECT a.kind, a.role, a.state, a.feature_id, a.story_id, a.behaviour_id, "
            "a.parked, a.grant_id IS NOT NULL AS taken, "
            "a.not_before > clock_timestamp() AS waits, a.not_before, a.waiting_because, "
            # A budget that is used up stops the work of its scope, as a pause does.
            "(SELECT string_agg(CASE b.scope WHEN 'project' THEN 'the project' "
            "ELSE b.scope || ' ' || b.scope_id END, ', ') FROM budgets b "
            "WHERE b.project_id = a.project_id AND b.occasion_id IS NOT NULL "
            "AND (b.scope = 'project' OR (b.scope = 'feature' AND b.scope_id = a.feature_id) "
            "OR (b.scope = 'story' AND b.scope_id = a.story_id))) AS budget_used_up, "
            "EXISTS (SELECT 1 FROM questions q WHERE q.asked_for = a.assignment_id "
            "AND q.state = 'open') AS asking, "
            "EXISTS (SELECT 1 FROM inbox_items i JOIN invocations v USING (invocation_id) "
            "WHERE v.assignment_id = a.assignment_id AND i.state = 'open') AS asked_about "
            # Each with its own age, by its own identity: two reviews of one behaviour
            # are two pieces of work, owed at two times.
            ", a.assignment_id, a.granted_worker, "
            "extract(epoch FROM clock_timestamp() - a.created_at) AS owed_for, "
            # Since the hold it is under now began, as the table itself timed it:
            # whichever route granted it, and not counting a hold that was broken off.
            "extract(epoch FROM clock_timestamp() - a.held_since) AS held_for "
            "FROM assignments a WHERE a.project_id = %s "
            "AND a.state IN ('wanted', 'granted', 'asked') ORDER BY a.created_at",
            (project_id,),
        )
    ).fetchall()
    waiting = await items_in(connection, project_id)
    return {
        "project": project_id,
        "features": [
            {
                "feature": feature["feature_id"],
                "problem": feature["problem"],
                "state": feature["closed_by"] or feature["state"],
                "stories": [
                    {
                        "story": story["story_id"],
                        "title": story["title"],
                        "state": story["state"],
                        "behaviours": [
                            {
                                "behaviour": each["behaviour_id"],
                                "summary": each["summary"],
                                "state": each["state"],
                            }
                            for each in behaviours
                            if each["story_id"] == story["story_id"]
                        ],
                    }
                    for story in stories
                    if story["feature_id"] == feature["feature_id"]
                ],
            }
            for feature in features
        ],
        "owed": [
            {
                "work": each["kind"],
                "of": each["behaviour_id"] or each["story_id"] or each["feature_id"],
                "to": each["role"],
                "state": (
                    "stopped, waiting for the Product Owner"
                    if each["parked"] and each["asked_about"]
                    else "stopped, and set aside by the Product Owner"
                    if each["parked"]
                    else "waiting on a question to the Product Owner"
                    if each["state"] == "asked"
                    # Stopped by a budget: no worker will be given it until it is raised, whatever
                    # else it is waiting for.
                    else f"stopped: the budget of {each['budget_used_up']} is used up "
                    "(`relay budget show`, `relay inbox`)"
                    if each["budget_used_up"] and not each["taken"]
                    # Its calls have been giving nothing: why, in the provider's words,
                    # and from when it may be taken up (S5-2.5).
                    else f"waiting until {each['not_before']:%Y-%m-%d %H:%M:%S %Z} before it "
                    f"is tried again: {visible(each['waiting_because'] or '')}"
                    if each["waits"] and not each["taken"]
                    else "taken up"
                    if each["taken"]
                    # A red, an integration and a final check are the control plane's to
                    # take up: no worker can claim one, and starting another worker
                    # moves none of them on.
                    else "waiting for the control plane (`relay up`)"
                    if each["kind"] in ("red", "integrate", "complete")
                    else "waiting for a worker"
                ),
                **(
                    {
                        "assignment": str(each["assignment_id"]),
                        "owed_for_seconds": int(each["owed_for"]),
                        # Since its grant, where it has one: how long it has been held
                        # is not how long it has been owed.
                        # Held now only if granted now: work that asked keeps the grant
                        # it was done under as history, and nobody holds it.
                        "held_for_seconds": (
                            int(each["held_for"])
                            if each["state"] == "granted" and each["held_for"] is not None
                            else None
                        ),
                        # By a worker, or by the control plane itself, which takes up a
                        # red, an integration and a final check under no worker's name.
                        "holder": (
                            None
                            if each["state"] != "granted"
                            else "worker"
                            if each["granted_worker"] is not None
                            else "control plane"
                        ),
                        "held_by": (
                            str(each["granted_worker"])
                            if each["state"] == "granted" and each["granted_worker"] is not None
                            else None
                        ),
                    }
                    if for_the_board
                    else {}
                ),
            }
            for each in owed
            # Work that asked, and whose question has been answered, is done with: what
            # the answer left owed is another piece of work, and is in this list itself.
            if each["state"] != "asked" or each["asking"]
        ],
        "waiting_for_the_product_owner": len(waiting),
        **(
            {
                "waiting": [
                    {"handle": each.handle, "kind": each.kind, "about": each.about}
                    for each in waiting
                ]
            }
            if for_the_board
            else {}
        ),
    }


def status_text(facts: dict[str, Any]) -> str:
    lines = [f"project {facts['project']}"]
    if not facts["features"]:
        lines.append('  no feature yet: start one with `relay feature start "<the problem>"`')
    for feature in facts["features"]:
        lines.append(f"  {feature['feature']}  {feature['state']}  {visible(feature['problem'])}")
        for story in feature["stories"]:
            lines.append(f"    {story['story']}  {story['state']}  {visible(story['title'])}")
            for each in story["behaviours"]:
                lines.append(
                    f"      {each['behaviour']}  {each['state']}  {visible(each['summary'])}"
                )
    lines.append("owed:" if facts["owed"] else "owed: nothing")
    for each in facts["owed"]:
        lines.append(f"  {each['work']} of {each['of']}, to the {each['to']}: {each['state']}")
    waiting = facts["waiting_for_the_product_owner"]
    lines.append(
        f"waiting for the Product Owner: {waiting} (see `relay inbox`)"
        if waiting
        else "waiting for the Product Owner: nothing"
    )
    return "\n".join(lines)


def item_facts(item: Item) -> dict[str, Any]:
    return dataclasses.asdict(item)


def inbox_text(items: list[Item]) -> str:
    if not items:
        return "nothing is waiting for the Product Owner"
    lines = []
    for item in items:
        handle = item.handle or item.item_id
        lines.append(f"{handle}  {item.kind:<12}  {item.about}")
        # A kind with nothing done to the item itself says what can be done in what it shows.
        can_be = ", ".join(item.actions) or "see what can be done"
        lines.append(f"    can be: {can_be}   (`relay show {handle}`)")
    return "\n".join(lines)


def item_text(item: Item) -> str:
    import json

    return (
        f"{item.about}\n\nitem {item.item_id} ({item.kind}), waiting since {item.waiting_since}\n"
        f"can be: {', '.join(item.actions) or 'see what_can_be_done below'}\n\n"
        f"{json.dumps(item.evidence, indent=2, sort_keys=True, default=str)}\n\n"
        f"as shown: {item.basis}"
    )


async def roadmap(pool: Pool, project_id: str, feature_id: str | None) -> dict[str, Any]:
    """A feature's roadmap as it is in force, and whether a proposal is waiting."""
    async with pool.connection() as connection:
        features = await (
            await connection.execute(
                "SELECT feature_id, problem, state FROM features WHERE project_id = %s "
                "AND (%s::text IS NULL OR feature_id = %s) ORDER BY feature_id",
                (project_id, feature_id, feature_id),
            )
        ).fetchall()
        if feature_id is None and len(features) > 1:
            # The one being delivered, if there is one: then one being checked or waiting
            # on a decision, then one being planned. Otherwise the latest of them.
            # The feature whose story holds the project's one place in delivery, if a
            # story does: two features can both read `delivering` while only one of them
            # is being worked on.
            holding = await (
                await connection.execute(
                    "SELECT feature_id FROM stories WHERE project_id = %s AND state IN "
                    "('released', 'changes_requested', 'awaiting_approval') "
                    "ORDER BY position LIMIT 1",
                    (project_id,),
                )
            ).fetchone()
            if holding is not None:
                features = [
                    each for each in features if each["feature_id"] == holding["feature_id"]
                ]
            else:
                for state in ("checking", "needs_decision", "delivering", "planning", "discovery"):
                    standing = [each for each in features if each["state"] == state]
                    if standing:
                        features = standing[:1]
                        break
                else:
                    features = features[-1:]
        if not features:
            raise LookupError(
                f"there is no feature {feature_id!r} in {project_id}"
                if feature_id
                else f"there is no feature in {project_id} yet"
            )
        feature = features[0]
        stories = await (
            await connection.execute(
                "SELECT story_id, title, outcome, criteria, state, roadmap_revision FROM stories "
                "WHERE project_id = %s AND feature_id = %s AND state <> 'withdrawn' "
                "ORDER BY position, story_id",
                (project_id, feature["feature_id"]),
            )
        ).fetchall()
        proposal = await (
            await connection.execute(
                "SELECT gate_id FROM gates WHERE project_id = %s AND feature_id = %s "
                "AND kind = 'roadmap' AND state = 'open'",
                (project_id, feature["feature_id"]),
            )
        ).fetchone()
    return {
        "feature": feature["feature_id"],
        "problem": feature["problem"],
        "state": feature["state"],
        "stories": [
            {
                "story": story["story_id"],
                "title": story["title"],
                "outcome": story["outcome"],
                "criteria": dict(story["criteria"]),
                "state": story["state"],
            }
            for story in stories
        ],
        "proposal_waiting": str(proposal["gate_id"]) if proposal else None,
    }


def roadmap_text(facts: dict[str, Any]) -> str:
    lines = [f"{facts['feature']}  {facts['state']}  {visible(facts['problem'])}"]
    if not facts["stories"]:
        lines.append("  no story yet")
    for story in facts["stories"]:
        lines.append(f"  {story['story']}  {story['state']}  {visible(story['title'])}")
        lines.append(f"      so that: {visible(story['outcome'])}")
        for name, text in story["criteria"].items():
            lines.append(f"      {visible(name)}: {visible(text)}")
    if facts["proposal_waiting"]:
        lines.append(
            # By its whole identity: a start of it may be another item's too.
            f"a proposal is waiting for the Product Owner: `relay show {facts['proposal_waiting']}`"
        )
    return "\n".join(lines)


async def ledger(
    pool: Pool, project_id: str, subject: str | None, since: int, limit: int = 200
) -> list[dict[str, Any]]:
    """The events of a project, in order: Relay's record of what happened."""
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT sequence, event_type, subject_id, payload, recorded_at FROM events "
                "WHERE project_id = %s AND sequence > %s AND (%s::text IS NULL OR subject_id = %s) "
                "ORDER BY sequence LIMIT %s",
                (project_id, since, subject, subject, limit),
            )
        ).fetchall()
    return [
        {
            "sequence": row["sequence"],
            "event": row["event_type"],
            "subject": row["subject_id"],
            "at": row["recorded_at"].isoformat(timespec="seconds"),
            "payload": row["payload"],
        }
        for row in rows
    ]


def ledger_text(events: list[dict[str, Any]]) -> str:
    """One line an event, with what it recorded: the same facts as the JSON, on a line."""
    import json

    if not events:
        return "no events"
    return "\n".join(
        f"{each['sequence']:>6}  {each['at']}  {each['event']:<40}  {each['subject'] or '-'}  "
        # As JSON: whatever a model or a repository wrote into an event is shown escaped.
        f"{json.dumps(each['payload'], sort_keys=True, default=str)}"
        for each in events
    )


def budgets_text(found: list[dict[str, Any]]) -> str:
    """Every budget of a project as it stands. A figure of cost is never shown without
    what it leaves out, and never as if it were a bill (PO-9, D-20, D-22)."""
    if not found:
        return (
            "no budget is set: nothing bounds what this project may use but each call's own "
            "cap. Set one with `relay budget set --whole-project --calls N`"
        )
    lines = [
        (
            "Budgets bound use as Relay measures it. Cost is in US dollars at API prices: on a "
            "subscription it counts against the plan's limits and is not a bill. `relay doctor`'s "
            "boundary runs are no project's work and are not counted, here or in `relay costs`."
        ),
        "",
    ]
    for each in found:
        of = "the project" if each["scope"] == "project" else f"{each['scope']} {each['scope_id']}"
        limits, used = each["limits"], each["used"]
        lines.append(
            f"{of}: "
            + ("USED UP (" + ", ".join(each["reached"]) + "): its work is stopped"
               if each["exhausted"] else "available")
            + f"   (revision {each['revision']})"
        )  # fmt: skip
        lines.append(
            f"    calls   {used['calls']} of {limits['calls']}"
            + (
                f"; {each['calls_unresolved']} of them not yet known to have ended, with "
                "nothing counted yet of what they used"
                if each.get("calls_unresolved")
                else ""
            )
        )
        if limits["cost_usd"] is not None or used["calls_of_unknown_cost"]:
            lines.append(
                f"    cost    {used['cost_usd_known']} known"
                + (f" of {limits['cost_usd']}" if limits["cost_usd"] is not None else "")
                + f" US dollars at API prices; {used['calls_of_unknown_cost']} call(s) of "
                "unknown cost are not in that figure"
            )
        if limits["tokens"] is not None:
            lines.append(
                f"    tokens  {used['tokens_known']} known of {limits['tokens']}; "
                f"{used['calls_with_incomplete_tokens']} call(s) reported only part of theirs"
            )
        if used.get("other_counters"):
            lines.append(
                "    counted by a provider under names of its own, and not in the token figure: "
                + ", ".join(
                    f"{name} {total}" for name, total in sorted(used["other_counters"].items())
                )
            )
    return "\n".join(lines)


async def gate(pool: Pool, project_id: str, gate_id: str) -> dict[str, Any] | None:
    """Any gate of the project, open or decided, by the whole of its identity: what it
    showed, as frozen, who or what decided it, under which policy revision, and its
    digest (S6-3.6). Read-only."""
    import uuid

    try:
        uuid.UUID(gate_id)
    except ValueError:
        return None  # not an identity at all
    async with pool.connection() as connection:
        found = await (
            await connection.execute(
                "SELECT g.*, p.revision AS policy_revision FROM gates g LEFT JOIN "
                "autonomy_policies p ON p.policy_id = g.decided_under "
                "WHERE g.project_id = %s AND g.gate_id = %s::uuid",
                (project_id, gate_id),
            )
        ).fetchone()
        if found is None:
            return None
        decided = await (
            await connection.execute(
                "SELECT payload->>'by' AS by, recorded_at FROM events WHERE project_id = %s "
                "AND event_type LIKE 'gate.%%' AND payload->>'gate_id' = %s "
                "ORDER BY sequence DESC LIMIT 1",
                # By the identity as it is kept, however it was typed (S6-S2-3.3).
                (project_id, str(found["gate_id"])),
            )
        ).fetchone()
    return {
        "gate_id": str(found["gate_id"]),
        "kind": found["kind"],
        "feature_id": found["feature_id"],
        "story_id": found["story_id"],
        "state": found["state"],
        "outcome": found["outcome"],
        "opened_at": found["opened_at"].isoformat(),
        # What the gate itself keeps of its decision, where it keeps it: the time is the
        # decision's own, by the database's clock. For a gate decided before it kept
        # them, the ledger's event (S6-S2-3.3).
        "decided_by": found["decided_by"] or (decided["by"] if decided else None),
        "decided_at": (
            found["decided_at"].isoformat()
            if found["decided_at"]
            else decided["recorded_at"].isoformat()
            if decided and found["state"] != "open"
            else None
        ),
        "policy_revision": found["policy_revision"],
        "manifest_digest": found["manifest_digest"],
        "manifest": found["manifest"],
    }


def gate_text(facts: dict[str, Any]) -> str:
    import json

    of = facts["story_id"] or facts["feature_id"]
    how = (
        "open: waiting to be decided"
        if facts["state"] == "open"
        else f"{facts['state']}"
        + (f", {facts['outcome']}" if facts["outcome"] else "")
        + (f", by {facts['decided_by']}" if facts["decided_by"] else "")
        + (
            f" under revision {facts['policy_revision']} of the feature's autonomy policy"
            if facts["policy_revision"] is not None
            else ""
        )
        + (f", at {facts['decided_at']}" if facts["decided_at"] else "")
    )
    return (
        f"the {facts['kind']} gate of {of}\n\ngate {facts['gate_id']}, opened {facts['opened_at']}\n"
        f"{how}\n\nwhat it showed, as it was when it opened (digest {facts['manifest_digest']}):\n"
        f"{json.dumps(facts['manifest'], indent=2, sort_keys=True, default=str)}"
    )


async def autonomy_of(pool: Pool, project_id: str, feature_id: str | None) -> list[dict[str, Any]]:
    """Each feature's policy as it stands, with what it has counted: the one in force, or
    the last there was."""
    from relay.application import autonomy

    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT DISTINCT ON (feature_id) *, (state = 'on' AND deadline IS NOT NULL "
                "AND clock_timestamp() >= deadline) AS hours_passed "
                "FROM autonomy_policies WHERE project_id = %s "
                "AND (%s::text IS NULL OR feature_id = %s) ORDER BY feature_id, revision DESC",
                (project_id, feature_id, feature_id),
            )
        ).fetchall()
        return [
            {
                **autonomy.facts(each),
                "counted": await autonomy.counted(connection, each),
                # In force on record, and over: the next gate will say so and wait
                # (S6-S2-1.6).
                "hours_passed": each["hours_passed"],
                "ended_by": await autonomy.how_it_ended(connection, each),
            }
            for each in rows
        ]


def autonomy_text(found: list[dict[str, Any]]) -> str:
    if not found:
        return (
            "no feature has an autonomy policy: every story gate waits for you. Set one "
            "with `relay autonomy on F1 --stories N`"
        )
    lines = [
        (
            "Under a policy Relay approves story gates whose assessment's verdict is `met`, and "
            "nothing else: roadmaps, questions, parked calls, refused pushes, failed final checks "
            "and budgets stay yours."
        ),
        "",
    ]
    for each in found:
        limits, counted = each["limits"], each["counted"]
        lines.append(
            f"{each['feature_id']}: "
            + (
                "ON, but its hours have passed: the next story gate waits for you"
                if each["state"] == "on" and each.get("hours_passed")
                else "ON"
                if each["state"] == "on"
                else f"off ({each['ended_because']}): its story gates wait for you"
            )
            + f"   (revision {each['revision']}, set by {each['set_by']} at {each['set_at']})"
        )
        lines.append(f"    stories   {each['stories_approved']} approved of {limits['stories']}")
        if limits["hours"] is not None:
            lines.append(f"    hours     {limits['hours']}, until {each['deadline']}")
        if limits["cost_usd"] is not None:
            lines.append(
                f"    cost      {counted['cost_usd_known']} known of {limits['cost_usd']} US dollars "
                f"at API prices; {counted['calls_of_unknown_cost']} call(s) of unknown cost, "
                "and while there is one no gate is approved"
            )
        if limits["retries"] is not None:
            lines.append(f"    retries   {counted['retries']} of {limits['retries']}")
        if limits["findings"] is not None:
            lines.append(f"    findings  {counted['findings']} of {limits['findings']}")
    return "\n".join(lines)
