"""What the dashboard's pages show, as facts: each read is of one project, in one
snapshot, and returns named fields and no others (S7-1.2, S7-1.3). Nothing here returns a
row or a manifest whole; what a template is given is what may be published."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from relay.application import autonomy

# How many ledger events a page, or one read of the stream, holds at most.
WINDOW = 200

# The fields of a ledger event's payload that are shown: identities, counts and states,
# which say what happened to what. What somebody wrote (a problem, a reason, an answer, a
# finding's claim) is not shown in the ledger: it is in the page of the conversation it
# belongs to. A field not named here is not published, whatever an event carries.
SHOWN_OF_A_PAYLOAD = (
    "gate_id", "kind", "manifest_digest", "request_id", "invocation_id", "assignment_id",
    "attempt", "grant_id", "limit", "count", "reached_by", "revision", "policy_revision",
    "to", "state", "outcome", "verdict", "list_revision", "exchange_id", "decision_id",
    "question_id", "scope", "scope_id", "reached", "occasion_id", "stories_approved", "of",
    "candidate_revision", "integrated_revision", "cycle_id", "role",
)  # fmt: skip
_LONGEST = 200


def shown_of(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """The named fields of a payload, each a plain value of bounded length."""
    shown: dict[str, Any] = {}
    for name in SHOWN_OF_A_PAYLOAD:
        value = (payload or {}).get(name)
        if isinstance(value, bool | int) or value is None:
            if value is not None:
                shown[name] = value
        elif isinstance(value, str):
            shown[name] = value if len(value) <= _LONGEST else value[:_LONGEST] + "…"
        elif isinstance(value, list) and all(isinstance(each, str) for each in value):
            shown[name] = ", ".join(value)[:_LONGEST]
    return shown


@dataclass(frozen=True)
class Filters:
    """What a ledger view is narrowed to. Each is of what an event concerns: a worker's
    filter finds what concerns that worker's work, whoever acted (S7-3.2)."""

    event: str | None = None
    feature: str | None = None
    story: str | None = None
    behaviour: str | None = None
    role: str | None = None
    worker: str | None = None
    provider: str | None = None
    agent: str | None = None
    invocation: str | None = None

    NAMES = (
        "event", "feature", "story", "behaviour", "role", "worker", "provider", "agent",
        "invocation",
    )  # fmt: skip

    @classmethod
    def of(cls, asked: Mapping[str, str]) -> Filters:
        return cls(**{name: (asked.get(name) or "").strip() or None for name in cls.NAMES})

    def as_asked(self) -> dict[str, str]:
        return {name: value for name in self.NAMES if (value := getattr(self, name))}


# Each event with what it concerns, from what was recorded at the time: the call it
# names, and through that or by itself the work; never who holds the work today
# (S7-2.3). A grant's worker is as the event recorded it.
_ATTRIBUTED = """
SELECT e.sequence, e.event_type, e.subject_id, e.recorded_at, e.payload,
       coalesce(v.worker_id::text,
                nullif(split_part(e.payload->>'worker', '@', 2), ''),
                e.payload->>'worker', e.payload->>'worker_id') AS worker,
       coalesce(v.role, a.role, e.payload->>'role') AS role,
       v.provider, v.model AS requested_model, v.agent_name AS agent,
       coalesce(e.payload->>'invocation_id', v.invocation_id::text) AS invocation,
       coalesce(a.behaviour_id,
                (SELECT b.behaviour_id FROM behaviours b WHERE b.project_id = e.project_id
                  AND b.behaviour_id = e.subject_id)) AS behaviour,
       coalesce(a.story_id,
                (SELECT s.story_id FROM stories s WHERE s.project_id = e.project_id
                  AND s.story_id = e.subject_id),
                (SELECT b.story_id FROM behaviours b WHERE b.project_id = e.project_id
                  AND b.behaviour_id = e.subject_id)) AS story,
       coalesce(a.feature_id,
                (SELECT f.feature_id FROM features f WHERE f.project_id = e.project_id
                  AND f.feature_id = e.subject_id),
                (SELECT s.feature_id FROM stories s WHERE s.project_id = e.project_id
                  AND s.story_id = e.subject_id),
                (SELECT s.feature_id FROM behaviours b JOIN stories s
                    ON s.project_id = b.project_id AND s.story_id = b.story_id
                  WHERE b.project_id = e.project_id AND b.behaviour_id = e.subject_id)) AS feature
  FROM events e
  LEFT JOIN invocations v ON v.project_id = e.project_id
       AND v.invocation_id::text = e.payload->>'invocation_id'
  LEFT JOIN assignments a ON a.project_id = e.project_id
       AND a.assignment_id::text = coalesce(e.payload->>'assignment_id', v.assignment_id::text)
 WHERE e.project_id = %(project)s
"""

_MATCHING = (
    f"SELECT * FROM ({_ATTRIBUTED}) attributed WHERE "
    "(%(event)s::text IS NULL OR event_type = %(event)s) "
    "AND (%(feature)s::text IS NULL OR feature = %(feature)s) "
    "AND (%(story)s::text IS NULL OR story = %(story)s) "
    "AND (%(behaviour)s::text IS NULL OR behaviour = %(behaviour)s) "
    "AND (%(role)s::text IS NULL OR role = %(role)s) "
    "AND (%(worker)s::text IS NULL OR worker = %(worker)s) "
    "AND (%(provider)s::text IS NULL OR provider = %(provider)s) "
    "AND (%(agent)s::text IS NULL OR agent = %(agent)s) "
    "AND (%(invocation)s::text IS NULL OR invocation = %(invocation)s) "
)


def _event(row: Mapping[str, Any]) -> dict[str, Any]:
    """One ledger event as it is shown, in a page and in the stream alike."""
    payload = row["payload"] or {}
    by = payload.get("by")
    return {
        "sequence": row["sequence"],
        "event": row["event_type"],
        "subject": row["subject_id"],
        "at": row["recorded_at"].isoformat(timespec="seconds"),
        # Who acted, as the event itself recorded it: a person's retry of a worker's call
        # concerns that worker's work, and is the person's act (S7-3.2).
        "actor": by
        if isinstance(by, str)
        else (f"{row['role']}@{row['worker']}" if row["worker"] and row["role"] else "relay"),
        "concerns": {
            name: row[name]
            for name in (
                "feature",
                "story",
                "behaviour",
                "role",
                "worker",
                "provider",
                "requested_model",
                "agent",
                "invocation",
            )
            if row[name] is not None
        },
        "details": shown_of(payload),
    }


async def _through(connection: Any, project_id: str) -> int:
    """The greatest sequence this snapshot has of the project, matching or not: what a
    read accounts for, and where the next begins (S7-2.4, S7-3.1)."""
    row = await (
        await connection.execute(
            "SELECT coalesce(max(sequence), 0) AS through FROM events WHERE project_id = %s",
            (project_id,),
        )
    ).fetchone()
    return int(row["through"])


async def ledger_window(
    connection: Any, project_id: str, filters: Filters, *, before: int | None = None
) -> dict[str, Any]:
    """The latest matching events, at most a window of them, oldest first; or, with
    `before`, the window that ends before that sequence. `older` is where the window
    before this one ends, if there is one. `through` is the sequence the snapshot
    accounts for: every matching event is in this window, in an older one, or above
    `through`, and in exactly one of them."""
    through = await _through(connection, project_id)
    rows = await (
        await connection.execute(
            _MATCHING + "AND (%(before)s::bigint IS NULL OR sequence < %(before)s) "
            "ORDER BY sequence DESC LIMIT %(limit)s",
            {"project": project_id, **_asked(filters), "before": before, "limit": WINDOW + 1},
        )
    ).fetchall()
    more, rows = len(rows) > WINDOW, rows[:WINDOW]
    return {
        "events": [_event(each) for each in reversed(rows)],
        "older": rows[-1]["sequence"] if more and rows else None,
        "through": through,
    }


async def ledger_after(
    connection: Any, project_id: str, filters: Filters, after: int
) -> tuple[list[dict[str, Any]], int]:
    """The matching events above a cursor, at most a window of them, in order; and the
    cursor to resume from. A full window resumes at its last event: there may be more.
    Otherwise it resumes at what the snapshot accounts for, so that events that do not
    match are not read again."""
    through = await _through(connection, project_id)
    rows = await (
        await connection.execute(
            _MATCHING + "AND sequence > %(after)s ORDER BY sequence LIMIT %(limit)s",
            {"project": project_id, **_asked(filters), "after": after, "limit": WINDOW},
        )
    ).fetchall()
    events = [_event(each) for each in rows]
    return events, (rows[-1]["sequence"] if len(rows) == WINDOW else max(through, after))


def _asked(filters: Filters) -> dict[str, str | None]:
    return {name: getattr(filters, name) for name in Filters.NAMES}


async def ledger_choices(connection: Any, project_id: str) -> dict[str, list[str]]:
    """What each filter can be set to, from what the project's ledger has."""
    rows = await (
        await connection.execute(
            "SELECT 'event' AS of, event_type AS value FROM events WHERE project_id = %(p)s "
            "UNION SELECT 'feature', feature_id FROM features WHERE project_id = %(p)s "
            "UNION SELECT 'story', story_id FROM stories WHERE project_id = %(p)s "
            "UNION SELECT 'behaviour', behaviour_id FROM behaviours WHERE project_id = %(p)s "
            "UNION SELECT 'role', role FROM invocations WHERE project_id = %(p)s "
            "UNION SELECT 'role', role FROM assignments WHERE project_id = %(p)s "
            "UNION SELECT 'worker', worker_id::text FROM invocations WHERE project_id = %(p)s "
            "UNION SELECT 'provider', provider FROM invocations WHERE project_id = %(p)s "
            "UNION SELECT 'agent', agent_name FROM invocations WHERE project_id = %(p)s "
            "ORDER BY 1, 2",
            {"p": project_id},
        )
    ).fetchall()
    choices: dict[str, list[str]] = {name: [] for name in Filters.NAMES if name != "invocation"}
    for each in rows:
        if each["value"] is not None:
            choices[each["of"]].append(str(each["value"]))
    return choices


async def roadmap(connection: Any, project_id: str) -> dict[str, Any]:
    """Every feature of the project, with its stories, their criteria and behaviours, and
    for each, apart: whether one of its stories holds the project's place in delivery,
    what stops it, who approves its stories, and whose each story's gate is (S7-1.6,
    S7-2.5)."""
    features = await _all(
        connection,
        "SELECT feature_id, problem, state, closed_by, standing(project_id, feature_id, NULL) "
        "AS stopped FROM features WHERE project_id = %s ORDER BY feature_id",
        project_id,
    )
    stories = await _all(
        connection,
        "SELECT story_id, feature_id, title, outcome, criteria, state, revision, "
        "standing(project_id, feature_id, story_id) AS stopped FROM stories "
        "WHERE project_id = %s AND state <> 'withdrawn' ORDER BY position, story_id",
        project_id,
    )
    behaviours = await _all(
        connection,
        "SELECT b.behaviour_id, b.story_id, b.summary, b.state, b.demonstrates, "
        "b.red_execution_id, b.candidate_revision, b.superseded_by, "
        "(SELECT count(*) FROM findings f WHERE f.project_id = b.project_id "
        "AND f.behaviour_id = b.behaviour_id) AS findings, "
        "(SELECT count(*) FROM findings f WHERE f.project_id = b.project_id "
        "AND f.behaviour_id = b.behaviour_id AND f.status = 'open') AS findings_open "
        "FROM behaviours b WHERE b.project_id = %s ORDER BY b.position, b.behaviour_id",
        project_id,
    )
    gates = await _all(
        connection,
        "SELECT DISTINCT ON (g.story_id) g.gate_id, g.story_id, g.state, g.outcome, "
        "g.opened_at, g.decided_by, p.revision AS policy_revision, "
        "g.manifest->'autonomy'->>'why_not' AS why_not, "
        "g.manifest->'autonomy' IS NOT NULL AS a_policy_was_asked, "
        "(SELECT e.payload->>'by' FROM events e WHERE e.project_id = g.project_id "
        "AND e.event_type LIKE 'gate.%%' AND e.payload->>'gate_id' = g.gate_id::text "
        "ORDER BY e.sequence DESC LIMIT 1) AS decided_on_the_ledger_by "
        "FROM gates g LEFT JOIN autonomy_policies p ON p.policy_id = g.decided_under "
        "WHERE g.project_id = %s AND g.kind = 'story' ORDER BY g.story_id, g.opened_at DESC",
        project_id,
    )
    policies = {
        each["feature_id"]: each
        for each in await _all(
            connection,
            "SELECT * FROM autonomy_policies WHERE project_id = %s AND state = 'on'",
            project_id,
        )
    }
    holding = [
        each["story_id"]
        for each in stories
        if each["state"] in ("released", "changes_requested", "awaiting_approval")
    ]
    gate_of = {each["story_id"]: each for each in gates}
    return {
        "project": project_id,
        "order": (
            "Stories are delivered in the roadmap's order, one at a time across the project. "
            "Relay keeps no other dependency between stories."
        ),
        "features": [
            {
                "feature": feature["feature_id"],
                "problem": feature["problem"],
                "state": feature["closed_by"] or feature["state"],
                "holds_the_place": next(
                    (
                        each["story_id"]
                        for each in stories
                        if each["feature_id"] == feature["feature_id"]
                        and each["story_id"] in holding
                    ),
                    None,
                ),
                "stopped_by": feature["stopped"],
                "approver": _approver(policies.get(feature["feature_id"])),
                "stories": [
                    {
                        "story": story["story_id"],
                        "title": story["title"],
                        "outcome": story["outcome"],
                        "criteria": dict(story["criteria"] or {}),
                        "state": story["state"],
                        "revision": story["revision"],
                        "stopped_by": story["stopped"],
                        "gate": _gate(
                            gate_of.get(story["story_id"]), policies.get(feature["feature_id"])
                        ),
                        "behaviours": [
                            {
                                "behaviour": each["behaviour_id"],
                                "summary": each["summary"],
                                "state": each["state"],
                                "demonstrates": list(each["demonstrates"] or []),
                                "replaced_by": each["superseded_by"],
                                "evidence": {
                                    "red_execution": _text(each["red_execution_id"]),
                                    "candidate": each["candidate_revision"],
                                    "findings": each["findings"],
                                    "findings_open": each["findings_open"],
                                },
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
    }


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _approver(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Who approves a feature's stories: the person, or the policy in force with what it
    has left. Never a stop."""
    if policy is None:
        return {"who": "you", "said": "each story waits for your approval"}
    said = autonomy.facts(policy)
    left = policy["stories_limit"] - policy["stories_approved"]
    return {
        "who": "the autonomy policy",
        "revision": said["revision"],
        "said": (
            f"revision {said['revision']} approves up to {left} more story(ies) whose "
            "assessment's verdict is met"
            + (f", until {said['deadline']}" if said["deadline"] else "")
        ),
    }


def _gate(
    gate: Mapping[str, Any] | None, policy: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """A story's latest gate, and whose it is, read from the gate itself (S7-2.5)."""
    if gate is None:
        return None
    if gate["state"] != "open":
        by = gate["decided_by"] or gate["decided_on_the_ledger_by"]
        whose = (
            f"decided by the autonomy policy, revision {gate['policy_revision']}"
            if gate["policy_revision"] is not None
            else f"decided by {by}"
            if by and gate["state"] == "decided"
            else gate["state"]
        )
    elif gate["a_policy_was_asked"]:
        whose = f"waiting for you: the policy did not decide it ({gate['why_not']})"
    elif policy is not None:
        whose = "waiting for you: it was open before the policy was set"
    else:
        whose = "waiting for you"
    return {
        "gate": str(gate["gate_id"]),
        "state": gate["state"],
        "outcome": gate["outcome"],
        "opened_at": gate["opened_at"].isoformat(timespec="seconds"),
        "whose": whose,
    }


async def _all(connection: Any, query: str, project_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = await (await connection.execute(query, (project_id,))).fetchall()
    return rows
