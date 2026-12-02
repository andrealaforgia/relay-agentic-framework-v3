"""Everything waiting for the Product Owner, in one list.

Seven kinds of thing, each with what there is to see and what can be done about it:

    gate           a roadmap, a story or a replacement put to the person
    final_check    a feature's final check that failed on trunk
    question       something a role asked before going on
    parked_call    work stopped on a call a person has to say something about
    refused_push   an integration the repository refused
    counterpart_needed
                   a roadmap's review that requires a counterpart, and none can be had
    budget_used_up a budget that has reached a limit, whose scope is stopped until it is
                   raised

Each item has an identity, which is the identity of the record it is about, and a
`basis`: what the person was shown of it. A decision names the item and, where the
service can hold it to that, the basis; an item that has been closed since, or is no
longer what was shown, is not decided on.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from relay.persistence.database import Connection, Pool

GATE, FINAL_CHECK, QUESTION, PARKED_CALL, REFUSED_PUSH, COUNTERPART_NEEDED, BUDGET_USED_UP = (
    "gate",
    "final_check",
    "question",
    "parked_call",
    "refused_push",
    "counterpart_needed",
    "budget_used_up",
)

# What can be done about each kind. `reject` is a story gate's alone.
ACTIONS: dict[str, tuple[str, ...]] = {
    GATE: ("approve", "request-changes"),
    FINAL_CHECK: ("retry", "request-changes"),
    QUESTION: ("answer",),
    PARKED_CALL: ("retry", "set-aside"),
    REFUSED_PUSH: ("retry",),
    # Want the counterpart's work again, or go on without it. More calls are allowed by
    # `relay extend`, of the feature.
    COUNTERPART_NEEDED: ("retry", "waive"),
    # Raised, by `relay budget raise` of the item: bound to this exhaustion, and keeping
    # the limits that are not raised. Or its feature is cancelled, or it is left stopped.
    BUDGET_USED_UP: ("raise",),
}


@dataclass(frozen=True)
class Item:
    item_id: str
    kind: str
    # What it is about, in a line.
    about: str
    feature_id: str | None
    # What there is to see before deciding.
    evidence: dict[str, Any]
    actions: tuple[str, ...]
    # A digest of what was shown: an item decided on is this item, as it was shown.
    basis: str
    waiting_since: str
    # The shortest start of its identity that is this item's alone among what is waiting:
    # what a person is shown to type.
    handle: str = ""


def _text(recorded: Any, most: int = 2000) -> str:
    """What a run printed, as text a person can read, cut where it is very long."""
    text = bytes(recorded or b"").decode(errors="replace")
    return text if len(text) <= most else text[:most] + f"... ({len(text) - most} more characters)"


def _handle(item_id: str, among: list[Item]) -> str:
    """The shortest start of an identity, of eight characters or more, that no other item
    waiting begins with. Identities made in the same moment begin alike."""
    for length in range(8, len(item_id) + 1):
        start = item_id[:length]
        if sum(1 for other in among if other.item_id.startswith(start)) == 1:
            return start
    return item_id


def _basis(of: Any) -> str:
    canonical = json.dumps(of, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


async def parked_evidence(connection: Connection, invocation_id: Any) -> dict[str, Any] | None:
    """What a person is shown of work stopped on a call: the work, how many calls were
    really launched for it, and what they cost, with what is known kept apart from what
    is estimated and from what is not known at all. None if no such call is parked."""
    call = await (
        await connection.execute(
            "SELECT v.role, v.state, v.reason, a.assignment_id, a.kind, a.feature_id, "
            "a.story_id, a.behaviour_id, a.parked FROM invocations v JOIN assignments a "
            "USING (assignment_id) WHERE v.invocation_id = %s",
            (invocation_id,),
        )
    ).fetchone()
    if call is None:
        return None
    account = await (
        await connection.execute(
            # A call that never started was not made, and cost nothing. A charge the
            # provider reported is a charge; an estimate is Relay's own and is said to
            # be one; a call launched with neither is not known, and is counted so.
            # Launched: the provider said so, or a result came of it. A call still on
            # record as intended, or one nobody can say the end of, may never have been
            # launched at all: a worker can die after a call is admitted and before the
            # provider is started. Those are counted apart.
            "SELECT count(*) FILTER (WHERE state NOT IN ('not_started', 'uncertain', 'intended')) "
            "AS launched, count(*) FILTER (WHERE state IN ('uncertain', 'intended')) AS unsure, "
            "count(*) FILTER (WHERE state = 'not_started') AS never_started, "
            "sum(provider_cost_usd) AS charged, "
            "sum(estimated_cost_usd) FILTER (WHERE provider_cost_usd IS NULL) AS estimated, "
            "count(*) FILTER (WHERE state <> 'not_started' AND provider_cost_usd IS NULL "
            "AND estimated_cost_usd IS NULL) AS unknown FROM invocations WHERE assignment_id = %s",
            (call["assignment_id"],),
        )
    ).fetchone()
    assert account is not None
    subject = call["behaviour_id"] or call["story_id"] or call["feature_id"]
    # A counterpart's call is one of its review's allowance: what a retry buys, and that
    # it has no price Relay knows, are said before it is bought (S4-S3B-1.13).
    review = (
        await (
            await connection.execute(
                "SELECT e.provider, e.model, e.used, e.allowance, (SELECT s.released_at IS NULL "
                "FROM exchange_slots s WHERE s.invocation_id = %s) AS holds_a_slot "
                "FROM exchanges e JOIN assignments a "
                "ON a.issued_on->>'exchange_id' = e.exchange_id::text WHERE a.assignment_id = %s",
                (invocation_id, call["assignment_id"]),
            )
        ).fetchone()
        if call["kind"] == "counterpart"
        else None
    )
    allowance = (
        {
            "review_calls_allowed": review["allowance"],
            "review_calls_used": review["used"],
            # As the call's slot actually stands: held, or given back because the call was
            # found never to have started (S4-S3B-3.10).
            "a_retry": (
                f"authorises one more call of {review['provider']} {review['model']}, whose "
                "price Relay does not know; "
                + (
                    "it needs a call of the allowance free besides the one this call holds"
                    if review["holds_a_slot"]
                    else "this call's slot was given back, and the retry is within the allowance"
                )
            ),
        }
        if review is not None
        else {}
    )
    return {
        **allowance,
        "work": f"{call['kind']} of {subject}",
        "role": call["role"],
        "feature": call["feature_id"],
        "calls_launched": int(account["launched"]),
        "calls_that_may_or_may_not_have_been_launched": int(account["unsure"]),
        "calls_that_never_started": int(account["never_started"]),
        "why_parked": call["parked"],
        "how_the_call_ended": call["state"],
        "what_it_said": call["reason"],
        "charged_usd": str(account["charged"]) if account["charged"] is not None else "0",
        "estimated_usd_where_no_charge_was_reported": (
            str(account["estimated"]) if account["estimated"] is not None else "0"
        ),
        "calls_whose_cost_is_not_known": int(account["unknown"]),
    }


def parked_basis(invocation_id: Any, evidence: dict[str, Any]) -> str:
    """What a decision about a parked call is held to: the call, and all that was shown."""
    return _basis({"call": str(invocation_id), **evidence})


async def review_evidence(connection: Connection, exchange_id: Any) -> dict[str, Any] | None:
    """What a person is shown of a review waiting for a counterpart that cannot be had:
    what it is, how far it got, and why none can be had. None if it is not waiting."""
    review = await (
        await connection.execute(
            "SELECT e.*, (SELECT count(*) FROM exchange_rounds r WHERE r.exchange_id = "
            "e.exchange_id AND r.number >= 1) AS issued, (SELECT count(*) FROM "
            "exchange_findings f WHERE f.exchange_id = e.exchange_id AND f.state = "
            "'outstanding') AS outstanding, (SELECT v.payload->>'why' FROM events v WHERE "
            "v.project_id = e.project_id AND v.event_type = 'exchange.counterpart_unavailable' "
            "AND v.subject_id = e.exchange_id::text ORDER BY v.sequence DESC LIMIT 1) AS why "
            "FROM exchanges e WHERE e.exchange_id = %s AND e.state = 'waiting'",
            (exchange_id,),
        )
    ).fetchone()
    if review is None:
        return None
    used_up = review["used"] >= review["allowance"]
    # The dispute itself, and the proposal it is about: what a waiver opens the gate on
    # (S4-S3B-1.6).
    findings = await (
        await connection.execute(
            "SELECT finding_id, claim, resolution, answer FROM exchange_findings "
            "WHERE exchange_id = %s AND state = 'outstanding' ORDER BY finding_id",
            (exchange_id,),
        )
    ).fetchall()
    requests = await (
        await connection.execute(
            "SELECT request_id, asked, answer, state FROM exchange_requests "
            "WHERE exchange_id = %s AND state IN ('unanswered', 'answered') ORDER BY request_id",
            (exchange_id,),
        )
    ).fetchall()
    proposal = await (
        await connection.execute(
            "SELECT revision FROM roadmaps WHERE project_id = %s AND feature_id = %s "
            "AND state = 'proposed' ORDER BY revision DESC LIMIT 1",
            (review["project_id"], review["feature_id"]),
        )
    ).fetchone()
    last = await (
        await connection.execute(
            "SELECT number, digest FROM exchange_rounds WHERE exchange_id = %s AND number >= 1 "
            "ORDER BY number DESC LIMIT 1",
            (exchange_id,),
        )
    ).fetchone()
    # The proposal as its gate would show it now, decisions and all: what a waiver opens the
    # gate on, and is held to (S4-S3B-2.3). Read here, in the caller's transaction.
    from relay.application.stories import proposal_material_digest  # it imports this module

    return {
        "proposal_revision": proposal["revision"] if proposal else None,
        "proposal_material": await proposal_material_digest(
            connection, review["project_id"], review["feature_id"]
        ),
        "last_round": {"number": last["number"], "material": last["digest"]} if last else None,
        "findings": [
            {
                "finding": str(each["finding_id"]),
                "claim": each["claim"],
                "resolution": each["resolution"],
                "analysts_answer": each["answer"],
            }
            for each in findings
        ],
        "requests": [
            {
                "request": str(each["request_id"]),
                "asked": each["asked"],
                "answer": each["answer"],
                "state": each["state"],
            }
            for each in requests
        ],
        # This occasion of waiting, and why: a decision is held to it, and to no earlier
        # one that looked the same.
        "waiting_for": review["waiting_for"],
        "waiting_since": (review["waiting_since"].isoformat() if review["waiting_since"] else None),
        "feature": review["feature_id"],
        "policy": review["policy"],
        "provider": review["provider"],
        "model_asked_for": review["model"],
        "effort_asked_for": review["effort"],
        "rounds_issued": int(review["issued"]),
        "rounds_at_most": review["cap"],
        "calls_used": review["used"],
        "calls_allowed": review["allowance"],
        "findings_outstanding": int(review["outstanding"]),
        "why_no_counterpart": review["why"] or "none could be had",
        "to_allow_more_calls": (
            f"relay extend {review['feature_id']} <calls>, then retry" if used_up else None
        ),
    }


def review_basis(exchange_id: Any, evidence: dict[str, Any]) -> str:
    """What a decision about a waiting review is held to: the review, and all that was shown."""
    return _basis({"review": str(exchange_id), **evidence})


class Inbox:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def item(self, project_id: str, item_id: str) -> Item | None:
        """One open item, by the whole of its identity or by the start of it, if that is
        the start of one item's only."""
        matching = [
            each for each in await self.items(project_id) if each.item_id.startswith(item_id)
        ]
        exact = [each for each in matching if each.item_id == item_id]
        if exact:
            return exact[0]
        return matching[0] if len(matching) == 1 and len(item_id) >= 6 else None

    async def items(self, project_id: str) -> list[Item]:
        """What is waiting for the Product Owner in a project, longest-waiting first."""
        async with self._pool.connection() as connection:
            return await items_in(connection, project_id)


async def items_in(
    connection: Connection, project_id: str, *, with_output: bool = True
) -> list[Item]:
    """The same, read on the caller's connection: in the caller's snapshot, if it has one.
    `with_output=False`: what a failed final check's runs printed is not read at all, for
    a reader that must not have it (S7-S3-3.4)."""
    found: list[Item] = []
    gates = await (
        await connection.execute(
            "SELECT g.gate_id, g.kind, g.feature_id, g.story_id, g.manifest, "
            "g.manifest_digest, i.opened_at FROM inbox_items i JOIN gates g USING (gate_id) "
            "WHERE i.project_id = %s AND i.state = 'open' AND g.state = 'open'",
            (project_id,),
        )
    ).fetchall()
    for gate in gates:
        observed: dict[str, Any] = {}
        if gate["kind"] == "completion":
            kind, about = FINAL_CHECK, f"the final check of {gate['feature_id']} failed"
            actions = ACTIONS[FINAL_CHECK]
            # What each check was to produce and what the oracle saw it produce:
            # the two things a person weighs between checking again and changing
            # the roadmap.
            runs = await (
                await connection.execute(
                    "SELECT o.name, o.contract, r.satisfied, e.exit_code, "
                    + (
                        "e.stdout, e.stderr, "
                        if with_output
                        else "NULL AS stdout, NULL AS stderr, "
                    )
                    + "e.ineligibility FROM completion_receipts r JOIN obligations o "
                    "USING (obligation_id) JOIN executions e USING (execution_id) "
                    "WHERE r.batch_id = %s ORDER BY o.name",
                    (gate["manifest"].get("batch_id"),),
                )
            ).fetchall()
            observed = {
                "observed": [
                    {
                        "check": run["name"],
                        "satisfied": run["satisfied"],
                        "expected": run["contract"].get("expect"),
                        "ran": run["contract"].get("launch"),
                        # Why the run does not count, where the oracle said so:
                        # a run that timed out has no exit status and may have
                        # printed nothing, and that is the whole explanation.
                        "why_the_run_does_not_count": run["ineligibility"],
                        "exit_code": run["exit_code"],
                        "stdout": _text(run["stdout"]),
                        "stderr": _text(run["stderr"]),
                    }
                    for run in runs
                ]
            }
        else:
            kind = GATE
            about = {
                "roadmap": f"the roadmap of {gate['feature_id']}",
                "story": f"story {gate['story_id']} of {gate['feature_id']}",
                "supersession": f"a replacement in {gate['feature_id']}",
            }[gate["kind"]]
            actions = ACTIONS[GATE] + (("reject",) if gate["kind"] == "story" else ())
        found.append(
            Item(
                str(gate["gate_id"]),
                kind,
                about,
                gate["feature_id"],
                {
                    "gate": gate["kind"],
                    "story": gate["story_id"],
                    **gate["manifest"],
                    **observed,
                },
                actions,
                str(gate["manifest_digest"]),
                gate["opened_at"].isoformat(timespec="seconds"),
            )
        )
    questions = await (
        await connection.execute(
            "SELECT q.question_id, q.feature_id, q.scope_story, q.asked_by, q.text, "
            "q.why, q.options, i.opened_at FROM inbox_items i JOIN questions q "
            "USING (question_id) WHERE i.project_id = %s AND i.state = 'open' "
            "AND q.state = 'open'",
            (project_id,),
        )
    ).fetchall()
    for question in questions:
        evidence = {
            "text": question["text"],
            "why": question["why"],
            "options": list(question["options"]),
            "asked_by": question["asked_by"],
            "story": question["scope_story"] or None,
        }
        found.append(
            Item(
                str(question["question_id"]),
                QUESTION,
                f"a question from the {question['asked_by']} in {question['feature_id']}",
                question["feature_id"],
                evidence,
                ACTIONS[QUESTION],
                _basis({"question": str(question["question_id"]), **evidence}),
                question["opened_at"].isoformat(timespec="seconds"),
            )
        )
    parked = await (
        await connection.execute(
            "SELECT v.invocation_id, i.opened_at FROM inbox_items i JOIN invocations v "
            "USING (invocation_id) JOIN assignments a USING (assignment_id) "
            "WHERE i.project_id = %s AND i.state = 'open' AND i.kind = 'invocation' "
            "AND a.state IN ('wanted', 'granted')",
            (project_id,),
        )
    ).fetchall()
    for call in parked:
        about_call = await parked_evidence(connection, call["invocation_id"])
        assert about_call is not None
        found.append(
            Item(
                str(call["invocation_id"]),
                PARKED_CALL,
                f"the {about_call['role']}'s {about_call['work']} is stopped",
                about_call["feature"],
                about_call,
                ACTIONS[PARKED_CALL],
                parked_basis(call["invocation_id"], about_call),
                call["opened_at"].isoformat(timespec="seconds"),
            )
        )
    refused = await (
        await connection.execute(
            # A behaviour's latest intent, refused, with the behaviour blocked on
            # it: once a person has allowed a retry the behaviour is no longer
            # blocked, and a later refusal is another intent and another item.
            "SELECT i.intent_id, i.behaviour_id, i.candidate_revision, i.expected_trunk, "
            "i.trunk, i.reason, i.created_at, i.sends_started FROM integration_intents i "
            "JOIN behaviours b USING (project_id, behaviour_id) "
            "WHERE i.project_id = %s AND i.state = 'rejected' AND b.state = 'blocked' "
            "AND i.created_at = (SELECT max(x.created_at) FROM integration_intents x "
            "WHERE x.project_id = i.project_id AND x.behaviour_id = i.behaviour_id)",
            (project_id,),
        )
    ).fetchall()
    for push in refused:
        evidence = {
            "behaviour": push["behaviour_id"],
            "candidate": push["candidate_revision"],
            "onto": push["expected_trunk"],
            "branch": push["trunk"],
            "what_the_repository_said": push["reason"],
            "sends_made": int(push["sends_started"]),
        }
        found.append(
            Item(
                str(push["intent_id"]),
                REFUSED_PUSH,
                f"the repository refused {push['behaviour_id']} onto {push['trunk']}",
                None,
                evidence,
                ACTIONS[REFUSED_PUSH],
                _basis({"intent": str(push["intent_id"]), **evidence}),
                push["created_at"].isoformat(timespec="seconds"),
            )
        )
    waiting = await (
        await connection.execute(
            "SELECT e.exchange_id, (SELECT max(v.recorded_at) FROM events v WHERE "
            "v.project_id = e.project_id AND v.event_type = 'exchange.counterpart_unavailable' "
            "AND v.subject_id = e.exchange_id::text) AS since, e.started_at "
            "FROM exchanges e WHERE e.project_id = %s AND e.state = 'waiting'",
            (project_id,),
        )
    ).fetchall()
    for review in waiting:
        shown = await review_evidence(connection, review["exchange_id"])
        if shown is None:
            continue  # taken up by a worker between the two reads: not waiting (S4-S3B-3.9)
        found.append(
            Item(
                str(review["exchange_id"]),
                COUNTERPART_NEEDED,
                f"the roadmap of {shown['feature']} needs a counterpart's review, and none "
                "can be had",
                shown["feature"],
                shown,
                ACTIONS[COUNTERPART_NEEDED],
                review_basis(review["exchange_id"], shown),
                (review["since"] or review["started_at"]).isoformat(timespec="seconds"),
            )
        )
    used_up = await (
        await connection.execute(
            "SELECT b.*, o.opened_at, (SELECT s.feature_id FROM stories s WHERE "
            "s.project_id = b.project_id AND s.story_id = b.scope_id) AS story_of, "
            "(SELECT count(*) FROM budget_draws d WHERE d.budget_id = b.budget_id "
            "AND NOT d.settled) AS unresolved "
            "FROM budgets b JOIN budget_occasions o ON o.occasion_id = b.occasion_id "
            "WHERE b.project_id = %s",
            (project_id,),
        )
    ).fetchall()
    for budget in used_up:
        shown = budget_evidence(budget)
        found.append(
            Item(
                str(budget["occasion_id"]),
                BUDGET_USED_UP,
                f"the budget of {shown['of']} is used up ({', '.join(shown['reached'])}): "
                "its work is stopped until it is raised",
                budget["scope_id"]
                if budget["scope"] == "feature"
                else budget["story_of"]
                if budget["scope"] == "story"
                else None,
                shown,
                ACTIONS[BUDGET_USED_UP],
                # This occasion, of this budget as it now stands: a change of its limits
                # is another thing to have seen.
                f"budget:{budget['occasion_id']}:{budget['revision']}",
                budget["opened_at"].isoformat(timespec="seconds"),
            )
        )
    return [
        dataclasses.replace(each, handle=_handle(each.item_id, found))
        for each in sorted(found, key=lambda each: (each.waiting_since, each.item_id))
    ]


def budget_evidence(budget: Any) -> dict[str, Any]:
    """What a person is shown of a budget that is used up, and what they may do about it
    for a scope of its kind (S6-1.5). The figures are use as Relay measures it, at API
    prices: on a subscription, not a bill (D-20, D-22)."""
    scope, scope_id = budget["scope"], budget["scope_id"]
    of = "the project" if scope == "project" else f"{scope} {scope_id}"
    reached = [
        name
        for name, used, limit in (
            ("calls", budget["calls_used"], budget["calls_limit"]),
            ("cost", budget["cost_used_usd"], budget["cost_limit_usd"]),
            ("tokens", budget["tokens_used"], budget["tokens_limit"]),
        )
        if limit is not None and used >= limit
    ]
    return {
        "of": of,
        "scope": scope if scope == "project" else f"{scope}:{scope_id}",
        "reached": reached,
        "revision": budget["revision"],
        "limits": {
            "calls": budget["calls_limit"],
            "cost_usd": None if budget["cost_limit_usd"] is None else str(budget["cost_limit_usd"]),
            "tokens": budget["tokens_limit"],
        },
        "used": {
            "calls": budget["calls_used"],
            "cost_usd_known": str(budget["cost_used_usd"]),
            "calls_of_unknown_cost": budget["calls_of_unknown_cost"],
            "tokens_known": budget["tokens_used"],
            "calls_with_incomplete_tokens": budget["calls_with_incomplete_tokens"],
            "other_counters": dict(budget["provider_counters"] or {}),
            # Admitted and not yet known to have ended: counted as calls, with nothing
            # yet of what they will have used.
            "calls_unresolved": budget["unresolved"],
        },
        "what_the_figures_are": (
            "use as Relay measures it, in US dollars at API prices: on a subscription it "
            "counts against the plan's limits and is not a bill"
        ),
        "what_can_be_done": [
            (
                "raise it: `relay budget raise <this item> --calls N` (and --cost, --tokens): "
                "the limits you do not name stay as they are, and what was used stays used"
            ),
            *(
                []
                if scope == "project"
                else ['stop for good: `relay cancel <feature> --reason "..."`']
            ),
            "leave it: "
            + (
                "every feature of the project waits"
                if scope == "project"
                else "the feature waits here"
            ),
        ],
    }
