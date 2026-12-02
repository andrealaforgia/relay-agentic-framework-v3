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

# What is shown of a ledger event's payload, by the family of its type: identities,
# counts and states, which say what happened to what. What somebody wrote (a problem, a
# reason, an answer, a finding's claim) is not shown in the ledger: it is in the page of
# the conversation it belongs to. A field not named for its family is not published,
# whatever an event carries; and an event of a family not named here shows no details at
# all (S7-1.3, S7-S1-1.5).
_IDENTITY = ("request_id",)
SHOWN_BY_FAMILY: dict[str, tuple[str, ...]] = {
    "gate": ("gate_id", "kind", "manifest_digest", "policy_revision", *_IDENTITY),
    "roadmap": ("gate_id", "manifest_digest", "revision"),
    "story": ("gate_id", "manifest_digest", "list_revision", "verdict", "revision"),
    "feature": ("state", *_IDENTITY),
    "behaviour": ("candidate_revision", "integrated_revision", "cycle_id", "state"),
    "review": ("cycle_id", "role", "candidate_revision", "decision", "task_id"),
    "integration": ("candidate_revision", "cycle_id", "intent_id", "state"),
    "build": ("candidate_revision", "attempt"),
    "red": ("attempt",),
    "assignment": ("assignment_id", "grant_id", "kind", "role"),
    "invocation": ("invocation_id", "assignment_id", "attempt", "state", *_IDENTITY),
    "exchange": ("exchange_id", "round", "disposition", "policy", "outcome", "calls"),
    "question": ("question_id", *_IDENTITY),
    "decision": ("decision_id", "question_id", *_IDENTITY),
    "budget": ("scope", "scope_id", "revision", "occasion_id", "reached", "exhausted"),
    "autonomy": (
        "to", "revision", "state", "limit", "count", "reached_by", "gate_id",
        "policy_revision", "stories_approved", "of", "manifest_digest",
    ),
    "completion": ("gate_id", "state"),
    "transport": ("state",),
    "worker": ("role",),
}  # fmt: skip
_LONGEST = 200


def shown_of(event_type: str, payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """The fields of a payload named for its event's family, each a plain value of
    bounded length."""
    shown: dict[str, Any] = {}
    for name in SHOWN_BY_FAMILY.get(event_type.partition(".")[0], ()):
        value = (payload or {}).get(name)
        if isinstance(value, bool | int):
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
# names, and through that or by itself the work; the gate or the review it names; never
# who holds the work today (S7-2.3). Where none of those says, the subject is read as
# what its event's family is about, a story for `story.*` and so on: one name is never
# looked up as a feature, a story and a behaviour at once, since a feature and another
# feature's story may share one (S7-S1-1.2). A grant's worker is as the event recorded it.
_ATTRIBUTED = """
SELECT e.sequence, e.event_type, e.subject_id, e.recorded_at, e.payload,
       coalesce(v.worker_id::text,
                nullif(split_part(e.payload->>'worker', '@', 2), ''),
                e.payload->>'worker', e.payload->>'worker_id',
                -- Who reclaimed a delivery, and not who had it before (S7-S1-3.4).
                CASE WHEN e.event_type = 'delivery.reclaimed' THEN e.payload->>'consumer' END
               ) AS worker,
       coalesce(v.role, a.role,
                CASE WHEN e.event_type LIKE 'review.%%' THEN e.payload->>'role' END) AS role,
       v.provider, v.model AS requested_model, v.agent_name AS agent,
       coalesce(e.payload->>'invocation_id', v.invocation_id::text) AS invocation,
       coalesce(a.behaviour_id, b.behaviour_id) AS behaviour,
       coalesce(a.story_id, g.story_id, q.scope_story, d.scope_story, b.story_id, s.story_id,
                CASE WHEN e.event_type LIKE 'budget.%%' AND e.payload->>'scope' = 'story'
                     THEN e.payload->>'scope_id' END) AS story,
       coalesce(a.feature_id, g.feature_id, x.feature_id, q.feature_id, d.feature_id,
                sb.feature_id, s.feature_id, f.feature_id, bs.feature_id,
                CASE WHEN e.event_type LIKE 'budget.%%' AND e.payload->>'scope' = 'feature'
                     THEN e.payload->>'scope_id' END) AS feature
  FROM (SELECT *, CASE split_part(event_type, '.', 1)
                    WHEN 'story' THEN 'story'
                    WHEN 'feature' THEN 'feature' WHEN 'roadmap' THEN 'feature'
                    WHEN 'autonomy' THEN 'feature' WHEN 'completion' THEN 'feature'
                    WHEN 'correction' THEN 'feature' WHEN 'delivery' THEN 'feature'
                    WHEN 'behaviour' THEN 'behaviour' WHEN 'review' THEN 'behaviour'
                    WHEN 'integration' THEN 'behaviour' WHEN 'build' THEN 'behaviour'
                    WHEN 'red' THEN 'behaviour' WHEN 'obligation' THEN 'behaviour'
                  END AS about
          FROM events WHERE project_id = %(project)s) e
  LEFT JOIN invocations v ON v.project_id = e.project_id
       AND v.invocation_id::text = e.payload->>'invocation_id'
  LEFT JOIN assignments a ON a.project_id = e.project_id
       AND a.assignment_id::text = coalesce(e.payload->>'assignment_id', v.assignment_id::text)
  LEFT JOIN gates g ON g.project_id = e.project_id AND g.gate_id::text = e.payload->>'gate_id'
  LEFT JOIN exchanges x ON x.project_id = e.project_id
       AND x.exchange_id::text = coalesce(e.payload->>'exchange_id',
            CASE WHEN e.event_type LIKE 'exchange.%%' THEN e.subject_id END)
  LEFT JOIN questions q ON q.project_id = e.project_id
       AND q.question_id::text = e.payload->>'question_id'
  LEFT JOIN decisions d ON d.project_id = e.project_id
       AND d.decision_id::text = e.payload->>'decision_id'
  LEFT JOIN stories bs ON e.event_type LIKE 'budget.%%' AND e.payload->>'scope' = 'story'
       AND bs.project_id = e.project_id AND bs.story_id = e.payload->>'scope_id'
  LEFT JOIN behaviours b ON e.about = 'behaviour' AND b.project_id = e.project_id
       AND b.behaviour_id = e.subject_id
  LEFT JOIN stories sb ON sb.project_id = b.project_id AND sb.story_id = b.story_id
  LEFT JOIN stories s ON e.about = 'story' AND s.project_id = e.project_id
       AND s.story_id = e.subject_id
  LEFT JOIN features f ON e.about = 'feature' AND f.project_id = e.project_id
       AND f.feature_id = e.subject_id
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


# Events Relay itself writes of something it found or did, whoever set up what led to
# it: a limit a policy reached, a budget used up.
_RELAYS_OWN = ("autonomy.limit_reached", "budget.exhausted", "budget.available")
# Events written by the worker they name.
# Events written by the worker they name, and under which name.
_ITS_WORKERS = {"delivery.dead_lettered": "worker", "delivery.reclaimed": "consumer"}


def _actor(event_type: str, payload: Mapping[str, Any]) -> str:
    """Who acted, by what each event records of it (S7-S1-1.3, S7-S1-2.1). A person or a
    role where the event names one as having done it; Relay for what Relay found; the
    worker for what a worker did and said so. An event that does not say is shown as
    that, and is never given the worker whose work it concerns: recovery writes of a
    worker that has gone. Who set a policy is not who reached its limit."""
    if event_type in _RELAYS_OWN:
        return "relay"
    named = payload.get(_ITS_WORKERS.get(event_type, ""))
    if isinstance(named, str):
        return f"worker {named}"
    if event_type == "review.submitted" and isinstance(payload.get("role"), str):
        return str(payload["role"])
    for name in ("by", "asked_by"):
        if isinstance(payload.get(name), str):
            return str(payload[name])
    return "not recorded"


def _event(row: Mapping[str, Any]) -> dict[str, Any]:
    """One ledger event as it is shown, in a page and in the stream alike."""
    payload = row["payload"] or {}
    actor = _actor(row["event_type"], payload)
    return {
        "sequence": row["sequence"],
        "event": row["event_type"],
        "subject": row["subject_id"],
        "at": row["recorded_at"].isoformat(timespec="seconds"),
        "actor": actor,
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
        "details": shown_of(row["event_type"], payload),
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
            # And every worker an event names: one that lost its grant before any call
            # made none, and is still to be found (S7-S1-1.4).
            "UNION SELECT 'worker', coalesce(nullif(split_part(payload->>'worker', '@', 2), ''), "
            "payload->>'worker', payload->>'worker_id') FROM events WHERE project_id = %(p)s "
            "AND (payload ? 'worker' OR payload ? 'worker_id') "
            "UNION SELECT 'worker', payload->>'consumer' FROM events WHERE project_id = %(p)s "
            "AND event_type = 'delivery.reclaimed' "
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
    cycles = await _all(
        connection,
        # Each behaviour's latest review: what was run green, what was reviewed, by whom
        # and with what result.
        "SELECT DISTINCT ON (c.behaviour_id) c.behaviour_id, c.cycle_id, c.state, "
        "c.green_execution_id, c.candidate_revision, c.required_roles, "
        "(SELECT coalesce(json_agg(json_build_object('role', t.role, 'received_at', "
        "u.received_at, 'findings', cardinality(u.finding_ids)) ORDER BY t.role), '[]') "
        "FROM review_tasks t JOIN review_submissions u ON u.task_id = t.task_id "
        "AND u.disposition = 'effective' WHERE t.cycle_id = c.cycle_id) AS reviewed "
        "FROM review_cycles c WHERE c.project_id = %s ORDER BY c.behaviour_id, c.created_at DESC",
        project_id,
    )
    raised = await _all(
        connection,
        "SELECT f.behaviour_id, f.finding_id, f.role, f.severity, f.claim, f.status, "
        # Verified fixed on the candidate that is on the trunk: its status stays `open`,
        # since a finding is never closed, and it is not an unresolved blocker
        # (S7-S1-2.3).
        "EXISTS (SELECT 1 FROM finding_verifications v JOIN integration_intents i "
        "ON i.cycle_id = v.cycle_id AND i.state = 'integrated' "
        "WHERE v.finding_id = f.finding_id) AS verified_on_trunk, "
        # On the candidate under review now, the behaviour's latest: a fix verified on an
        # earlier candidate says nothing of this one, which the finding may block
        # (S7-S1-3.2).
        "EXISTS (SELECT 1 FROM finding_verifications v WHERE v.finding_id = f.finding_id "
        "AND v.cycle_id = (SELECT c.cycle_id FROM review_cycles c WHERE c.project_id = "
        "f.project_id AND c.behaviour_id = f.behaviour_id ORDER BY c.created_at DESC LIMIT 1)) "
        "AS verified_on_latest, "
        "EXISTS (SELECT 1 FROM finding_verifications v WHERE v.finding_id = f.finding_id) "
        "AS verified FROM findings f WHERE f.project_id = %s ORDER BY f.behaviour_id, f.finding_id",
        project_id,
    )
    landed = await _all(
        connection,
        "SELECT behaviour_id, candidate_revision FROM integration_intents "
        "WHERE project_id = %s AND state = 'integrated'",
        project_id,
    )
    proposals = await _all(
        connection,
        "SELECT feature_id, gate_id, kind, opened_at FROM gates WHERE project_id = %s "
        "AND state = 'open' AND kind <> 'story' ORDER BY opened_at",
        project_id,
    )
    cycle_of = {each["behaviour_id"]: each for each in cycles}
    on_trunk = {each["behaviour_id"]: each["candidate_revision"] for each in landed}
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
                # What waits for the person about the feature itself: a roadmap
                # proposed, a final check that failed, a replacement proposed.
                "waiting": [
                    {
                        "gate": str(each["gate_id"]),
                        "kind": each["kind"],
                        "opened_at": each["opened_at"].isoformat(timespec="seconds"),
                    }
                    for each in proposals
                    if each["feature_id"] == feature["feature_id"]
                ],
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
                                "evidence": _evidence(
                                    each,
                                    cycle_of.get(each["behaviour_id"]),
                                    [
                                        f
                                        for f in raised
                                        if f["behaviour_id"] == each["behaviour_id"]
                                    ],
                                    on_trunk.get(each["behaviour_id"]),
                                ),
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


def _evidence(
    behaviour: Mapping[str, Any],
    cycle: Mapping[str, Any] | None,
    findings: list[dict[str, Any]],
    integrated: str | None,
) -> dict[str, Any]:
    """What shows a behaviour was built as Relay requires: the red run, the green run and
    the candidate of its latest review, who reviewed it and what they found, and the
    revision that reached the trunk. Each absent where it has not happened yet."""
    return {
        "red_execution": _text(behaviour["red_execution_id"]),
        "green_execution": _text(cycle["green_execution_id"]) if cycle else None,
        "candidate": (cycle["candidate_revision"] if cycle else None)
        or behaviour["candidate_revision"],
        "review": (
            {
                "state": cycle["state"],
                "required": list(cycle["required_roles"]),
                "reviewed": [
                    {"role": each["role"], "findings": each["findings"]}
                    for each in cycle["reviewed"]
                ],
            }
            if cycle
            else None
        ),
        "findings": [
            {
                "finding": each["finding_id"],
                "role": each["role"],
                "severity": each["severity"],
                "status": (
                    "verified fixed on the integrated candidate"
                    if each["verified_on_trunk"]
                    else "verified fixed on the candidate under review"
                    if each["verified_on_latest"]
                    else f"{each['status']} on the candidate under review (its fix was "
                    "verified on an earlier candidate, which is history)"
                    if each["verified"] and each["status"] == "open"
                    else each["status"]
                ),
                # What the reviewer wrote, as written.
                "claim": each["claim"],
            }
            for each in findings
        ],
        "integrated_revision": integrated,
    }


# What a story gate's frozen manifest is shown as: named fields, and of each behaviour
# in it named fields. Anything else a manifest holds is not published.
_OF_A_GATE_BEHAVIOUR = (
    "behaviour_id", "summary", "demonstrates", "integrated_revision", "red_execution_id",
    "green_execution_id", "state", "superseded_by",
)  # fmt: skip
# And of each finding frozen with it: who raised it, how severe, and how it was settled,
# in the gate's own words.
_OF_A_GATE_FINDING = ("finding_id", "role", "severity", "status", "claim", "settled")


async def gate(connection: Any, project_id: str, gate_id: str) -> dict[str, Any] | None:
    """A gate of this project as it was frozen when it opened, and whose it is; None for
    any other identity, another project's included (S7-1.2)."""
    import uuid

    try:
        uuid.UUID(gate_id)
    except ValueError:
        return None
    row = await (
        await connection.execute(
            "SELECT g.gate_id, g.kind, g.feature_id, g.story_id, g.state, g.outcome, "
            "g.opened_at, g.decided_by, g.decided_at, g.manifest, g.manifest_digest, "
            "p.revision AS policy_revision, g.manifest->'autonomy'->>'why_not' AS why_not, "
            "g.manifest->'autonomy' IS NOT NULL AS a_policy_was_asked, "
            "(SELECT e.payload->>'by' FROM events e WHERE e.project_id = g.project_id "
            "AND e.event_type LIKE 'gate.%%' AND e.payload->>'gate_id' = g.gate_id::text "
            "ORDER BY e.sequence DESC LIMIT 1) AS decided_on_the_ledger_by, "
            # A person's decision is timed by its event; a policy's by the gate itself.
            "(SELECT e.recorded_at FROM events e WHERE e.project_id = g.project_id "
            "AND e.event_type LIKE 'gate.%%' AND e.payload->>'gate_id' = g.gate_id::text "
            "ORDER BY e.sequence DESC LIMIT 1) AS decided_on_the_ledger_at "
            "FROM gates g LEFT JOIN autonomy_policies p ON p.policy_id = g.decided_under "
            "WHERE g.project_id = %s AND g.gate_id = %s::uuid",
            (project_id, gate_id),
        )
    ).fetchone()
    if row is None:
        return None
    manifest = row["manifest"] or {}
    assessment = manifest.get("assessment") or {}
    costs = manifest.get("costs") or {}
    # The same account of whose it is as the roadmap gives (S7-S1-2.4).
    policy = await autonomy.in_force(connection, project_id, row["feature_id"])
    shown = _gate(row, policy)
    assert shown is not None
    decided_at = row["decided_at"] or (
        row["decided_on_the_ledger_at"] if row["state"] != "open" else None
    )
    return {
        **shown,
        "kind": row["kind"],
        "feature": row["feature_id"],
        "story": row["story_id"],
        "digest": row["manifest_digest"],
        "decided_at": decided_at.isoformat(timespec="seconds") if decided_at else None,
        # Of a story's gate: what it showed. Of any other kind, its identity and the
        # command that reads it in full.
        "showed": (
            {
                "title": manifest.get("title"),
                "outcome": manifest.get("outcome"),
                "criteria": dict(manifest.get("criteria") or {}),
                "behaviours": [
                    {
                        **{name: each.get(name) for name in _OF_A_GATE_BEHAVIOUR if name in each},
                        "findings": [
                            {name: found.get(name) for name in _OF_A_GATE_FINDING if name in found}
                            for found in each.get("findings") or []
                            if isinstance(found, Mapping)
                        ],
                    }
                    for each in manifest.get("behaviours") or []
                    if isinstance(each, Mapping)
                ],
                "assessment": {
                    "statement": assessment.get("statement"),
                    "verdict": assessment.get("verdict"),
                },
                "costs": (
                    {
                        # Ended, in flight, and of unknown end, each as the account froze
                        # them: three counts, not one (S7-S1-3.6).
                        "calls": costs.get("calls"),
                        "calls_in_flight": costs.get("calls_in_flight"),
                        "calls_whose_end_is_not_known": costs.get("calls_whose_end_is_not_known"),
                        "known": (costs.get("cost_by_the_budgets_rule") or {}).get(
                            "cost_usd_known"
                        ),
                        "calls_of_unknown_cost": (costs.get("cost_by_the_budgets_rule") or {}).get(
                            "calls_of_unknown_cost"
                        ),
                    }
                    if costs
                    else None
                ),
            }
            if row["kind"] == "story"
            else None
        ),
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
    elif policy is not None and gate.get("kind", "story") == "story":
        whose = "waiting for you: it was open before the policy was set"
    elif policy is not None:
        # A policy approves story gates and no others (S7-S1-3.3).
        whose = "waiting for you: an autonomy policy does not decide a gate of this kind"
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


# --- Conversations (S7-4) -----------------------------------------------------------


# What was written in a review is shown as written: a reply's verdicts and findings,
# the Analyst's answers. It is given to a page as plain values only, strings, numbers and
# the lists and maps of them, each string of bounded length: never an object of another
# kind, and never more than was said.
_LONGEST_SAID = 4000


def _plain(said: Any, depth: int = 0) -> Any:
    if isinstance(said, str):
        return said if len(said) <= _LONGEST_SAID else said[:_LONGEST_SAID] + "…"
    if isinstance(said, bool | int | float) or said is None:
        return said
    if depth >= 10:
        return "…"
    if isinstance(said, Mapping):
        return {str(name): _plain(value, depth + 1) for name, value in said.items()}
    if isinstance(said, list | tuple):
        return [_plain(each, depth + 1) for each in said]
    return str(said)[:_LONGEST_SAID]


def _reply_shown(reply: Mapping[str, Any]) -> dict[str, Any]:
    said = reply["said"] if isinstance(reply.get("said"), Mapping) else {}
    return {
        "took_effect": reply["took_effect"],
        "disposition": reply["disposition"],
        "arrived": reply["arrived"],
        # What the counterpart wrote in it: its verdict and reason on each earlier
        # finding, and what it raised. A late reply's findings are here and nowhere
        # else, since nothing of a late reply is applied (S7-S2-1.4).
        "verdicts": _plain(said.get("verdicts") or []),
        "findings": _plain(said.get("findings") or []),
        # What it asked for: new questions, and earlier requests it asks again, as the
        # counterpart's reply names them (S7-S2-2.1).
        "asks": _plain(said.get("asks") or []),
        "repeats": _plain(said.get("repeats") or []),
    }


def _reviewed(material: Any) -> list[dict[str, Any]]:
    """What a round put before the counterpart, of its frozen material: each story with
    its title, outcome and criteria."""
    stories = material.get("stories") if isinstance(material, Mapping) else None
    return [
        {
            "story": _plain(each.get("story_id") or each.get("story")),
            "title": _plain(each.get("title")),
            "outcome": _plain(each.get("outcome")),
            "criteria": _plain(each.get("criteria") or {}),
        }
        for each in stories or []
        if isinstance(each, Mapping)
    ]


def _decisions_reviewed(material: Any) -> Any:
    """The decisions a round put before the counterpart with the stories: a review is of
    both, and an acceptance is of exactly these (S7-S2-2.3)."""
    return _plain(material.get("decisions") if isinstance(material, Mapping) else None)


async def review(connection: Any, project_id: str, exchange_id: str) -> dict[str, Any] | None:
    """A roadmap review of this project's, for its page: its outcome as stored, what a
    person decided about it, and each round's retained replies, kept apart (S7-2.6)."""
    import uuid

    from relay.application import exchanges

    try:
        identity = uuid.UUID(exchange_id)
    except ValueError:
        return None
    whole = await exchanges.in_full(connection, project_id, identity)
    if whole is None:
        return None
    decided = await (
        await connection.execute(
            # What people decided about this review, in order: a waiver, a retry and more
            # calls allowed, each recorded with the review as its subject and who did it;
            # and the decision on its gate. Not what Relay did of itself, such as putting
            # another review in its place (S7-S2-1.2).
            "SELECT e.sequence, e.event_type, e.payload, e.recorded_at FROM events e "
            "WHERE e.project_id = %s AND ((e.event_type IN ('exchange.waive', "
            "'exchange.retry', 'exchange.extended') AND e.subject_id = %s) "
            "OR (e.event_type LIKE 'gate.%%' AND e.payload->>'gate_id' = %s)) "
            "AND (e.payload ? 'by') ORDER BY e.sequence",
            (project_id, str(identity), whole["gate_id"] or ""),
        )
    ).fetchall()
    frozen = await (
        await connection.execute(
            # What the gate showed of the review when it opened: what a person approved
            # past, if they did, stays here whatever was disposed of since (S7-S2-1.3).
            "SELECT manifest->'review'->'outstanding' AS outstanding, "
            # And the requests still open then, and why an acceptance did not make it
            # agreed, if that is what happened (S7-S2-2.2, S7-S2-2.3).
            "manifest->'review'->'asked' AS asked, "
            "manifest->'review'->'accepted_other_material' AS accepted_other_material "
            "FROM gates "
            "WHERE project_id = %s AND gate_id::text = %s",
            (project_id, whole["gate_id"] or ""),
        )
    ).fetchone()
    return {
        "exchange": whole["exchange_id"],
        "feature": whole["feature"],
        "outstanding_when_the_gate_opened": (
            None if frozen is None else _plain(frozen["outstanding"] or [])
        ),
        "asked_and_open_when_the_gate_opened": (
            None if frozen is None else _plain(frozen["asked"] or [])
        ),
        "accepted_other_material": (
            None if frozen is None else _plain(frozen["accepted_other_material"])
        ),
        "this_review": whole["exchange_id"],
        "state": whole["state"],
        "outcome": {
            "agreed": "agreed: a counterpart reviewed it and accepted what was shown",
            "not_agreed": "not agreed: a counterpart reviewed it, and what is outstanding is below",
            "not_reviewed": "not reviewed: no review by a counterpart was received",
            None: "none yet: its gate has not opened",
        }[whole["outcome"]],
        "policy": whole["policy"],
        "asked_of": whole["asked_of"],
        "calls": whole["calls"],
        "gate": whole["gate_id"],
        "decisions": [
            {
                "sequence": each["sequence"],
                "what": each["event_type"],
                "by": _actor(each["event_type"], each["payload"] or {}),
                "at": each["recorded_at"].isoformat(timespec="seconds"),
            }
            for each in decided
        ],
        "rounds": [
            {
                "number": each["number"],
                "roadmap_revision": each["roadmap_revision"],
                "digest": each["digest"],
                "state": each["state"],
                "issued_at": each["issued_at"].isoformat(timespec="seconds"),
                "reviewed": _reviewed(each["material"]),
                "decisions_reviewed": _decisions_reviewed(each["material"]),
                # What the proposal changed, as the round's material recorded it: a
                # story dropped is here and in no list of stories (S7-S2-3.2).
                "changes_reviewed": _plain(
                    each["material"].get("changes")
                    if isinstance(each["material"], Mapping)
                    else None
                ),
                "replies": [_reply_shown(reply) for reply in each["replies"]],
                # The Analyst's answer in this round, as written.
                "the_analyst_responded": _plain(each["response"]),
            }
            for each in whole["rounds"]
        ],
        # Unresolved disagreement: what blocks agreement and is still outstanding.
        "outstanding": [each for each in whole["findings"] if each["state"] == "outstanding"],
        "other_findings": [each for each in whole["findings"] if each["state"] != "outstanding"],
        # Missing information: asked, and not yet answered or not yet reviewed.
        "information_missing": [
            each for each in whole["requests"] if each["state"] in ("unanswered", "answered")
        ],
        "requests_closed": [
            each for each in whole["requests"] if each["state"] not in ("unanswered", "answered")
        ],
        # Late: retained, and applied to nothing.
        "late_replies": [
            {"round": each["number"], **_reply_shown(reply)}
            for each in whole["rounds"]
            for reply in each["replies"]
            if not reply["took_effect"]
        ],
    }


async def conversations(connection: Any, project_id: str) -> dict[str, Any]:
    """What was said in this project, by kind: reviews of roadmaps, the Interpreter's
    analyses by version, questions and how each was answered, decisions in force, and
    sessions. Each with who said it; nothing is a model's private reasoning."""
    return {
        "reviews": [
            {
                "exchange": str(each["exchange_id"]),
                "feature": each["feature_id"],
                "state": each["state"],
                "outcome": each["outcome"],
                "rounds": each["rounds"],
                "outstanding": each["outstanding"],
                "started_at": each["started_at"].isoformat(timespec="seconds"),
            }
            for each in await _all(
                connection,
                "SELECT x.exchange_id, x.feature_id, x.state, x.outcome, x.started_at, "
                "(SELECT count(*) FROM exchange_rounds r WHERE r.exchange_id = x.exchange_id "
                "AND r.number > 0) AS rounds, (SELECT count(*) FROM exchange_findings f "
                "WHERE f.exchange_id = x.exchange_id AND f.state = 'outstanding') AS outstanding "
                "FROM exchanges x WHERE x.project_id = %s ORDER BY x.started_at",
                project_id,
            )
        ],
        "analyses": [
            {
                "version": each["version"],
                "feature": each["feature_id"],
                "written_by": each["written_by"],
                "at": each["recorded_at"].isoformat(timespec="seconds"),
                "text": each["text"],
            }
            for each in await _all(
                connection,
                "SELECT version, feature_id, written_by, recorded_at, text FROM analyses "
                "WHERE project_id = %s ORDER BY version",
                project_id,
            )
        ],
        "questions": [
            {
                "question": str(each["question_id"]),
                "feature": each["feature_id"],
                "story": each["scope_story"],
                "asked_by": each["asked_by"],
                "state": each["state"],
                "at": each["asked_at"].isoformat(timespec="seconds"),
                "text": each["text"],
                "why": each["why"],
                # Its own answer, by the link the decision keeps to it: two questions of
                # one story are each beside their own (S7-S2-1.7).
                "answered": each["answered"],
            }
            for each in await _all(
                connection,
                "SELECT q.question_id, q.feature_id, q.scope_story, q.asked_by, q.state, "
                "q.asked_at, q.text, q.why, (SELECT json_agg(json_build_object('decision', "
                "d.feature_id || '/D' || d.number, 'source', d.source, 'text', d.text) "
                "ORDER BY d.number) FROM decisions d WHERE d.question_id = q.question_id) "
                "AS answered FROM questions q WHERE q.project_id = %s ORDER BY q.asked_at",
                project_id,
            )
        ],
        "decisions": [
            {
                "decision": f"{each['feature_id']}/D{each['number']}",
                "story": each["scope_story"],
                # A person's answer, or what a model assumed: told apart.
                "source": each["source"],
                "replaced": each["replaced"],
                "at": each["decided_at"].isoformat(timespec="seconds"),
                "text": each["text"],
            }
            for each in await _all(
                connection,
                "SELECT d.feature_id, d.number, d.scope_story, d.source, d.decided_at, d.text, "
                "EXISTS (SELECT 1 FROM decisions n WHERE n.replaces = d.decision_id) AS replaced "
                "FROM decisions d WHERE d.project_id = %s ORDER BY d.feature_id, d.number",
                project_id,
            )
        ],
        "sessions": [
            {
                "conversation": str(each["conversation_id"]),
                "opened_at": each["opened_at"].isoformat(timespec="seconds"),
                "turns": each["turns"],
            }
            for each in await _all(
                connection,
                "SELECT c.conversation_id, c.opened_at, (SELECT count(*) FROM conversation_turns "
                "t WHERE t.conversation_id = c.conversation_id) AS turns FROM conversations c "
                "WHERE c.project_id = %s ORDER BY c.opened_at",
                project_id,
            )
        ],
    }


_TURN_NOW = (
    "CASE WHEN t.state = 'intended' AND t.gives_up_at IS NOT NULL "
    "AND t.gives_up_at < clock_timestamp() THEN 'uncertain' ELSE t.state END"
)
# Why a turn has no reply, in words of Relay's own.
_WHY_NOTHING = {
    "intended": "the call is still being made",
    "errored": "the call ended in an error; `relay session` said why when it happened",
    "uncertain": "nobody knows how the call ended",
    "not_started": "the call was never started",
}


async def session(connection: Any, project_id: str, conversation_id: str) -> dict[str, Any] | None:
    """A session of this project's: what the person said and what the Interpreter
    replied, turn by turn. The provider's session identifier and its raw report are not
    read (S7-1.3)."""
    import uuid

    try:
        identity = uuid.UUID(conversation_id)
    except ValueError:
        return None
    turns = await (
        await connection.execute(
            # As it stands now: a turn left open past its deadline is one nobody knows the
            # end of, here as in the usage page (S7-S2-1.8). Why a turn gave nothing is
            # not read: a diagnostic may name a provider's sessions (S7-S2-1.1).
            f"SELECT t.number, t.said, t.reply, {_TURN_NOW} AS state, t.model, t.started_at "
            "FROM conversation_turns t JOIN conversations c USING (conversation_id) "
            "WHERE c.project_id = %s AND c.conversation_id = %s ORDER BY t.number",
            (project_id, identity),
        )
    ).fetchall()
    there = await (
        await connection.execute(
            "SELECT 1 FROM conversations WHERE project_id = %s AND conversation_id = %s",
            (project_id, identity),
        )
    ).fetchone()
    if there is None:
        return None
    return {
        "conversation": str(identity),
        "turns": [
            {
                "number": each["number"],
                "at": each["started_at"].isoformat(timespec="seconds"),
                "you_said": each["said"],
                "the_interpreter_replied": each["reply"],
                "state": each["state"],
                "why": _WHY_NOTHING.get(each["state"]),
                "model_asked_for": each["model"],
            }
            for each in turns
        ],
    }


# --- Usage and cost (S7-5, scenario 12) ---------------------------------------------


async def usage(connection: Any, project_id: str) -> dict[str, Any]:
    """The project's account and its parts, from one read: by feature, and within a
    feature by story with the feature's own work apart; the project's own, which is the
    Interpreter's turns and of no feature; by role and by provider as the account gives
    them; and by the model each call asked for. Every call is in the project's total
    once, in one feature or in none, and in one story or in none: the parts add up to
    the whole by calls, and a roadmap's cost is not counted once per story (S7-1.8)."""
    from relay.application.conversations import STATE_NOW

    calls = await (
        await connection.execute(
            "SELECT v.invocation_id::text AS call, v.role, v.state, v.usage, "
            "v.provider_cost_usd, v.estimated_cost_usd, "
            "v.price_table, v.provider, v.model, v.envelope->'modelUsage' AS billed_by_model, "
            "a.feature_id, a.story_id FROM invocations v JOIN assignments a USING (assignment_id) "
            "WHERE a.project_id = %s ORDER BY v.started_at",
            (project_id,),
        )
    ).fetchall()
    turns = await (
        await connection.execute(
            f"SELECT turn_id::text AS call, role, {STATE_NOW} AS state, usage, "
            "provider_cost_usd, estimated_cost_usd, "
            "price_table, 'claude' AS provider, model, envelope->'modelUsage' AS billed_by_model, "
            "NULL AS feature_id, NULL AS story_id FROM conversation_turns WHERE project_id = %s "
            "ORDER BY started_at",
            (project_id,),
        )
    ).fetchall()
    # Ingestion's calls are the project's own too, of no feature: counted once, here, as
    # `relay costs` counts them (I-3-R2.6).
    from relay.ingest.calls import AS_A_CALL

    ingestion = await (await connection.execute(AS_A_CALL, (project_id,))).fetchall()
    return usage_of(project_id, list(calls), list(turns), list(ingestion))


def _billed(call: Mapping[str, Any]) -> set[str]:
    """The models a call's report says it was billed under."""
    return {
        str(line["model"])
        for line in call["usage"] or ()
        if isinstance(line, Mapping) and line.get("model")
    }


def _divided(call: Mapping[str, Any]) -> bool:
    """Whether the provider said what each model it billed a call under was charged: on
    the lines of its usage, or, for a call recorded before those kept it, in the
    provider's own breakdown by model. The rule the account itself goes by (S7-S2-2.6)."""
    from relay.application.usage import _money

    # An amount that can be one, as the account itself reads it: a figure that cannot be
    # divides nothing, and the whole charge stays with the call (S7-S2-3.3).
    if any(
        isinstance(line, Mapping) and _money(line.get("provider_cost_usd")) is not None
        for line in call["usage"] or ()
    ):
        return True
    breakdown = call.get("billed_by_model")
    return isinstance(breakdown, Mapping) and any(
        isinstance(each, Mapping) and _money(each.get("costUSD")) is not None
        for each in breakdown.values()
    )


def _amount(value: Any) -> str:
    return "unknown" if value is None else str(value)


def usage_of(
    project_id: str, calls: list[Any], turns: list[Any], ingestion: list[Any] | None = None
) -> dict[str, Any]:
    """The account of a project's calls, its Interpreter's turns and its ingestion's
    calls, and its parts: each under its own heading, and each in the total once
    (I-3-B1.9)."""
    ingestion = ingestion or []
    from relay.application.usage import _by_the_budgets_rule, account_of, account_text, cost_text

    everything = [*calls, *turns, *ingestion]

    def part(of: list[Any]) -> dict[str, Any]:
        account = {**account_of(of), "cost_call_by_call": _by_the_budgets_rule(of)}
        # As `relay costs` words it: every figure said to be observed, estimated or
        # unknown, in the same words in both places.
        # Without that text's first line, which names a project or a feature: what each
        # of these is of is said by the heading it is under (S7-S2-1.10).
        said = account_text({**account, "project": project_id, "feature": None})
        account["as_relay_costs_says_it"] = "\n".join(
            [*said.split("\n")[1:], *cost_text(account["cost_call_by_call"])]
        )
        return account

    features: dict[str, list[Any]] = {}
    for call in calls:
        features.setdefault(call["feature_id"], []).append(call)
    requested: dict[str, list[Any]] = {}
    for call in everything:
        requested.setdefault(f"{call['provider']} / {call['model']}", []).append(call)
    return {
        "project": project_id,
        "said": (
            "Tokens are what a provider reported. A charge is what the provider reported, at "
            "API prices. An estimate is Relay's, from a dated table of list prices. Neither is "
            "a bill: what a subscription actually charges is not something Relay can know. "
            "What is not known is said to be unknown, and is never shown as nought."
        ),
        "whole": part(everything),
        "of_the_project_and_no_feature": part(turns),
        "of_ingestion": part(ingestion),
        "features": [
            {
                "feature": feature,
                "whole": part(of),
                "of_the_feature_and_no_story": part(
                    [each for each in of if each["story_id"] is None]
                ),
                "stories": [
                    {"story": story, **part([each for each in of if each["story_id"] == story])}
                    for story in sorted({each["story_id"] for each in of if each["story_id"]})
                ],
            }
            for feature, of in sorted(features.items())
        ],
        # Every call asked one model of one provider: these add up to the whole.
        "by_model_asked_for": {name: part(of) for name, of in sorted(requested.items())},
        # Each provider's calls, with what is known of their cost and how many have none.
        "by_provider": {
            name: part([each for each in everything if each["provider"] == name])
            for name in sorted({each["provider"] for each in everything})
        },
        # A charge the provider gave for a whole call that it billed under more than one
        # model, and did not divide between them: it stays with the call (S7-2.7).
        "charges_not_divided_between_models": [
            {
                "call": each.get("call"),
                "role": each["role"],
                "asked_for": f"{each['provider']} / {each['model']}",
                "billed_under": sorted(_billed(each)),
                "charge_usd": str(each["provider_cost_usd"]),
            }
            for each in everything
            if each["provider_cost_usd"] is not None
            and len(_billed(each)) > 1
            and not _divided(each)
        ],
        # Each call, so that any one can be traced: what it was for, what it asked, what
        # it was billed under, and what is known of its cost (S7-S2-2.7).
        "calls": [
            {
                "call": each.get("call"),
                "role": each["role"],
                "feature": each["feature_id"],
                "story": each["story_id"],
                "state": each["state"],
                "asked_for": f"{each['provider']} / {each['model']}",
                "billed_under": sorted(_billed(each)),
                "charged_usd": _amount(each["provider_cost_usd"]),
                "estimated_usd": _amount(each["estimated_cost_usd"]),
            }
            for each in everything
        ],
    }
