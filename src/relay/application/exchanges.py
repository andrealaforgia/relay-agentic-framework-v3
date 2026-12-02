"""A counterpart of another provider reviewing a roadmap proposal (slice 4, step 2).

One exchange follows one proposal, from the Analyst's work that asked for it to the
decision of its gate (S4-2.1, S4-3.1). Its rounds each store the material the counterpart
is shown, which is the gate's manifest as it would be (S4-2.4). A reply takes effect only
for the round that is owed (S4-3.3). Findings and requests have states of their own, and
nothing about a provider's availability changes them (S4-1.1); when one exchange takes
the place of another, they are carried on (S4-2.2, S4-3.4).

A gate opens one of three ways, and says which:

- **agreed**: the counterpart's last reply accepts exactly the material shown, every
  earlier finding is resolved, nothing new blocks, and nothing is asked and unanswered;
- **not agreed**: something is outstanding, or asked, or the acceptance was of other
  material, and the exchange can go no further;
- **not reviewed**: no reply of a counterpart's is on record for it, or for any exchange
  it carries on from.

Reaching the cap is never agreement. A counterpart's acceptance is not evidence that the
roadmap is right: the gate says who reviewed it and what they said.

With the counterpart disabled and nothing carried on, nothing here happens: the gate
opens as it always did.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from relay.application import autonomy
from relay.application.assignments import owe
from relay.application.assignments import retire as retire_work
from relay.domain.story import ActionRefused
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event
from relay.transport.envelope import Envelope, MessageKind

PHASE = "roadmap"
DISPOSITIONS = ("ACCEPT", "ACCEPT_WITH_RESERVATIONS", "CHALLENGE", "REQUEST_INFORMATION")
DEFAULT_ROUNDS = 4
# How long a round waits for a counterpart worker to be running before none is taken to
# be had: a worker being restarted is not a counterpart that cannot be had.
DEFAULT_PATIENCE_SECONDS = 120
# How hard the counterpart is asked to reason (specification 5.2: its highest configured
# reasoning profile). What the Codex CLI takes as `model_reasoning_effort`.
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")
DEFAULT_EFFORT = "xhigh"
# The work of an exchange: the counterpart's review of a round, and the Analyst's response
# to its reply.
COUNTERPART = "counterpart"
RESPOND = "respond"
_SENDER = "relay/control-plane"
# The exchanges a new one can carry on from: not decided, and not carried on already.
_UNSETTLED = ("open", "waiting", "gated", "sent_back")


class ReplyRefused(ValueError):
    """A reply that says two things, or not what it was asked: refused, at the cost of a
    call, as any reply is that cannot be read one way."""


@dataclass(frozen=True)
class Policy:
    policy: str
    provider: str
    model: str
    calls: int
    rounds: int
    patience: int = DEFAULT_PATIENCE_SECONDS
    effort: str = DEFAULT_EFFORT

    @property
    def disabled(self) -> bool:
        return self.policy == "disabled"


def policy_from(settings: Mapping[str, Any]) -> Policy:
    """The installation's policy for the roadmap. Disabled unless it says otherwise. An
    allowance of calls has no default (D-16): with none stated, none is made."""
    said = dict(dict(settings.get("counterpart", {}) or {}).get(PHASE, {}) or {})
    policy = str(said.get("policy", "disabled"))
    if policy not in ("required", "best_effort", "disabled"):
        policy = "disabled"
    calls = said.get("calls")
    rounds = said.get("rounds", DEFAULT_ROUNDS)
    patience = said.get("patience_seconds", DEFAULT_PATIENCE_SECONDS)
    effort = said.get("effort", DEFAULT_EFFORT)
    return Policy(
        effort=effort if effort in EFFORTS else DEFAULT_EFFORT,
        policy=policy,
        provider=str(said.get("provider", "codex")),
        model=str(said.get("model", "")),
        calls=calls if isinstance(calls, int) and not isinstance(calls, bool) and calls > 0 else 0,
        rounds=rounds
        if isinstance(rounds, int) and not isinstance(rounds, bool) and rounds > 0
        else DEFAULT_ROUNDS,
        patience=patience
        if isinstance(patience, int) and not isinstance(patience, bool) and patience >= 0
        else DEFAULT_PATIENCE_SECONDS,
    )


async def policy_in(connection: Connection) -> Policy:
    row = await (await connection.execute("SELECT settings FROM installation")).fetchone()
    return policy_from(dict(row["settings"]) if row else {})


def digest_of(material: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(dict(material), sort_keys=True, default=str).encode()
    ).hexdigest()


async def needs_a_commission(connection: Connection, project_id: str, feature_id: str) -> bool:
    """Whether a roadmap of this feature may be published only for the work that asked
    for it (S4-3.5): when a counterpart reviews roadmaps, or something is to be carried on."""
    if not (await policy_in(connection)).disabled:
        return True
    return await _predecessor(connection, project_id, feature_id, None) is not None


async def exchange_of(
    connection: Connection, project_id: str, feature_id: str, commission: uuid.UUID | None
) -> dict[str, Any] | None:
    """The exchange this commission's proposal belongs to, if one is under way: by the
    work that asked for it, or by the work that owes a response in it."""
    if commission is None:
        return None
    return await (
        await connection.execute(
            "SELECT * FROM exchanges e WHERE e.project_id = %s AND e.feature_id = %s "
            "AND e.state IN ('open', 'waiting', 'gated') AND (e.commission = %s OR EXISTS "
            "(SELECT 1 FROM exchange_rounds r WHERE r.exchange_id = e.exchange_id "
            "AND r.response_by = %s)) FOR UPDATE",
            (project_id, feature_id, commission, commission),
        )
    ).fetchone()


async def _predecessor(
    connection: Connection, project_id: str, feature_id: str, commission: uuid.UUID | None
) -> dict[str, Any] | None:
    """The exchange a new one of this feature descends from (S4-S2-1.6): the latest that
    is not settled, of another commission, whether or not it left anything open. Its
    proposal was replaced or sent back; it was reviewed, and that is part of the new one's
    history even when nothing is carried on."""
    return await (
        await connection.execute(
            "SELECT * FROM exchanges e WHERE e.project_id = %s AND e.feature_id = %s "
            "AND e.state = ANY(%s) AND e.commission IS DISTINCT FROM %s "
            "ORDER BY e.started_at DESC LIMIT 1 FOR UPDATE",
            (project_id, feature_id, list(_UNSETTLED), commission),
        )
    ).fetchone()


async def _supersede_others(
    connection: Connection, project_id: str, feature_id: str, keep: uuid.UUID | None
) -> list[uuid.UUID]:
    """Every other unsettled exchange of the feature is over: another commission's
    proposal took its place. Whatever was owed in them is abandoned (S4-S2-1.3)."""
    rows = await (
        await connection.execute(
            "UPDATE exchanges SET state = 'superseded' WHERE project_id = %s AND feature_id = %s "
            "AND state = ANY(%s) AND exchange_id IS DISTINCT FROM %s RETURNING exchange_id",
            (project_id, feature_id, list(_UNSETTLED), keep),
        )
    ).fetchall()
    gone = [each["exchange_id"] for each in rows]
    if gone:
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'abandoned' WHERE exchange_id = ANY(%s) "
            "AND state IN ('owed', 'replied')",
            (gone,),
        )
    return gone


async def retire(connection: Connection, project_id: str, feature_id: str) -> None:
    """The feature is cancelled: its exchanges are retired with it, and nothing of them is
    owed. A reply that arrives afterwards is evidence and nothing more (S4-S2-1.1)."""
    rows = await (
        await connection.execute(
            "UPDATE exchanges SET state = 'retired' WHERE project_id = %s AND feature_id = %s "
            "AND state IN ('open', 'waiting', 'gated', 'sent_back') RETURNING exchange_id",
            (project_id, feature_id),
        )
    ).fetchall()
    if rows:
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'abandoned' WHERE exchange_id = ANY(%s) "
            "AND state IN ('owed', 'replied')",
            ([each["exchange_id"] for each in rows],),
        )


async def _start(
    connection: Connection,
    project_id: str,
    feature_id: str,
    commission: uuid.UUID | None,
    policy: Policy,
    predecessor: Mapping[str, Any] | None,
) -> dict[str, Any]:
    exchange_id = uuid.uuid7()
    await connection.execute(
        "INSERT INTO exchanges (exchange_id, project_id, feature_id, commission, inherits_from, "
        "policy, provider, model, cap, allowance, effort, patience) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            exchange_id,
            project_id,
            feature_id,
            commission,
            predecessor["exchange_id"] if predecessor else None,
            policy.policy,
            policy.provider,
            policy.model,
            0 if policy.disabled else policy.rounds,
            0 if policy.disabled else policy.calls,
            policy.effort,
            policy.patience,
        ),
    )
    # Every other unsettled exchange of the feature is over: its proposal was replaced
    # or sent back. What it left open is carried into this one, from the latest of them.
    if predecessor is not None:
        await _carry_on(connection, predecessor["exchange_id"], exchange_id)
    for each in await _supersede_others(connection, project_id, feature_id, exchange_id):
        await append_event(
            connection,
            project_id,
            "exchange.superseded",
            subject_id=feature_id,
            payload={"exchange_id": str(each), "by": str(exchange_id)},
        )
    await append_event(
        connection,
        project_id,
        "exchange.started",
        subject_id=feature_id,
        payload={
            "exchange_id": str(exchange_id),
            "policy": policy.policy,
            "provider": policy.provider,
            "model_asked_for": policy.model,
            "effort_asked_for": policy.effort,
            "rounds": 0 if policy.disabled else policy.rounds,
            "calls": 0 if policy.disabled else policy.calls,
            "carries_on": str(predecessor["exchange_id"]) if predecessor else None,
        },
    )
    started = await (
        await connection.execute("SELECT * FROM exchanges WHERE exchange_id = %s", (exchange_id,))
    ).fetchone()
    assert started is not None
    return dict(started)


async def _carry_on(connection: Connection, old: uuid.UUID, new: uuid.UUID) -> None:
    """What the old exchange left open, carried into the new one with a link to where it
    was raised. In the old one it is superseded; in the new one it is as it was."""
    # Round nought of the new exchange, to hang what is carried on from: not a round of
    # the counterpart's, and never owed.
    anchor = uuid.uuid7()
    await connection.execute(
        "INSERT INTO exchange_rounds (round_id, exchange_id, number, roadmap_revision, "
        "material, digest, state) VALUES (%s, %s, 0, 0, '{}'::jsonb, '', 'settled')",
        (anchor, new),
    )
    await connection.execute(
        "INSERT INTO exchange_findings (finding_id, exchange_id, raised_in, inherited_of, "
        "claim, evidence, resolution, blocking, state, answer) SELECT gen_random_uuid(), %s, "
        "%s, coalesce(inherited_of, finding_id), claim, evidence, resolution, blocking, "
        "'outstanding', answer FROM exchange_findings WHERE exchange_id = %s "
        "AND state = 'outstanding'",
        (new, anchor, old),
    )
    await connection.execute(
        "INSERT INTO exchange_requests (request_id, exchange_id, raised_in, inherited_of, "
        "asked, state, answer, history, answered_in) SELECT gen_random_uuid(), %s, %s, "
        # Where it was answered goes with the answer (S4-S4-2.3).
        "coalesce(inherited_of, request_id), asked, state, answer, history, answered_in "
        "FROM exchange_requests WHERE exchange_id = %s AND state IN ('unanswered', 'answered')",
        (new, anchor, old),
    )
    await connection.execute(
        "UPDATE exchange_findings SET state = 'superseded' WHERE exchange_id = %s "
        "AND state = 'outstanding'",
        (old,),
    )
    await connection.execute(
        "UPDATE exchange_requests SET state = 'superseded' WHERE exchange_id = %s "
        "AND state IN ('unanswered', 'answered')",
        (old,),
    )


async def _rounds(connection: Connection, exchange_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        dict(each)
        for each in await (
            await connection.execute(
                "SELECT * FROM exchange_rounds WHERE exchange_id = %s ORDER BY number",
                (exchange_id,),
            )
        ).fetchall()
    ]


def _issued(rounds: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Rounds issued to the counterpart: every round but round nought, whether or not a
    usable reply came (S4-3.3). A round abandoned by new material has been spent."""
    return [each for each in rounds if each["number"] >= 1]


async def present(
    connection: Connection,
    project_id: str,
    feature_id: str,
    revision: int,
    material: Mapping[str, Any],
    commission: uuid.UUID | None,
) -> dict[str, Any] | None:
    """What becomes of a proposal's material, at the one place a roadmap's gate opens.
    None: open the gate as it always opened, with nothing of an exchange. Otherwise what
    to do: `{"held": round_id}`, the counterpart owes a round; or `{"gate": review}`,
    open the gate with this review beside the material."""
    if commission is None:
        # Published for no work, which is allowed only while no counterpart reviews
        # roadmaps and nothing is carried on: it was not reviewed then, and is not taken
        # into a review later by being presented again (S4-S2-2.6). One that an earlier
        # build did take into a review keeps it, with whatever it raised (S4-S2-3.6).
        legacy = await (
            await connection.execute(
                "SELECT * FROM exchanges WHERE project_id = %s AND feature_id = %s "
                "AND commission IS NULL AND state IN ('open', 'waiting', 'gated') "
                "ORDER BY started_at DESC LIMIT 1 FOR UPDATE",
                (project_id, feature_id),
            )
        ).fetchone()
        if legacy is None:
            return None
        return await _next(connection, dict(legacy), revision, material)
    exchange = await exchange_of(connection, project_id, feature_id, commission)
    if exchange is None:
        policy = await policy_in(connection)
        predecessor = await _predecessor(connection, project_id, feature_id, commission)
        if policy.disabled and predecessor is None:
            # No review, and no exchange of the feature it could descend from: an
            # exchange of another proposal, if there is one, is its predecessor, and a
            # new exchange takes over from it below (S4-S2-1.3).
            return None
        exchange = await _start(connection, project_id, feature_id, commission, policy, predecessor)
    return await _next(connection, dict(exchange), revision, material)


async def _next(
    connection: Connection, exchange: dict[str, Any], revision: int, material: Mapping[str, Any]
) -> dict[str, Any]:
    """The next thing for an exchange whose proposal is now this material."""
    digest = digest_of(material)
    if exchange["state"] == "waiting":
        # A required counterpart that cannot be had: the exchange waits for one, or for
        # the Product Owner to go on without, and presenting it again changes neither
        # (S4-S2-1.4). A round offered on other material than this is no longer owed: no
        # reply to it is to settle anything (S4-S3B-3.2).
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'abandoned' WHERE exchange_id = %s "
            "AND state = 'owed' AND digest <> %s",
            (exchange["exchange_id"], digest),
        )
        return {"held": exchange["exchange_id"]}
    rounds = await _rounds(connection, exchange["exchange_id"])
    owed = [each for each in rounds if each["state"] in ("owed", "replied")]
    for each in owed:
        if each["state"] == "owed" and each["digest"] == digest:
            return {"held": each["round_id"]}  # already owed, of exactly this
        # Owed of other material: overtaken. It has been spent.
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'abandoned' WHERE round_id = %s",
            (each["round_id"],),
        )
    issued = _issued(rounds)
    if (
        exchange["policy"] != "disabled"
        and len(issued) < exchange["cap"]
        and not exchange.get("no_more_rounds")
    ):
        return {"held": await issue_round(connection, exchange, rounds, revision, material)}
    if (
        exchange["policy"] != "disabled"
        and len(issued) >= exchange["cap"]
        # A person's set-aside, and not the rounds being spent, ended a review that has
        # no more rounds (S5-S2B-1.10).
        and not exchange.get("no_more_rounds")
    ):
        # The rounds being spent is why this goes on to its gate, or waits.
        await _cap_reached(connection, exchange, len(issued))
    # No round left, or none to have: the gate opens, as what it is. Except that a
    # required review never reaches a gate unreviewed: with no reply on record, it waits
    # for a counterpart or for the Product Owner to go on without (S4-S2-2.4).
    if exchange["policy"] == "required" and not await _ever_replied(connection, exchange):
        await connection.execute(
            "UPDATE exchanges SET state = 'waiting', waiting_for = 'counterpart', "
            "waiting_since = clock_timestamp() WHERE exchange_id = %s",
            (exchange["exchange_id"],),
        )
        return {"held": exchange["exchange_id"]}
    return {"gate": await _review(connection, exchange, digest, material=material)}


async def _review(
    connection: Connection,
    exchange: Mapping[str, Any],
    digest: str,
    *,
    agreed: bool = False,
    material: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What the gate shows of the exchange beside the material, and how it opened."""
    findings = [dict(each) for each in await (
        await connection.execute(
            "SELECT finding_id, claim, evidence, resolution, blocking, state, answer, "
            "inherited_of FROM exchange_findings WHERE exchange_id = %s "
            "AND state IN ('outstanding', 'reservation') ORDER BY finding_id",
            (exchange["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    requests = [dict(each) for each in await (
        await connection.execute(
            "SELECT request_id, asked, state, answer, history FROM exchange_requests "
            "WHERE exchange_id = %s AND state IN ('unanswered', 'answered') ORDER BY request_id",
            (exchange["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    # What was said and settled: each finding raised and resolved, and each request answered
    # and closed, with the rounds they were raised and settled in. Shown so that the person
    # sees what the review was, and not only how it ended (step 4: a real review's
    # challenge was resolved, and the gate showed only that it had been one).
    settled = await _settled_findings(connection, exchange)
    closed = [dict(each) for each in await (
        await connection.execute(
            "SELECT q.request_id, q.asked, q.answer, q.history, a.number AS answered_in, "
            "a.exchange_id AS answered_in_review, c.number AS closed_in, "
            "c.exchange_id AS closed_in_review FROM exchange_requests q "
            # Carried by the build before without where it was answered: where the request
            # it was carried from was answered (S4-S4-3.5).
            "LEFT JOIN exchange_requests o ON o.request_id = q.inherited_of "
            "LEFT JOIN exchange_rounds a ON a.round_id = coalesce(q.answered_in, o.answered_in) "
            "LEFT JOIN exchange_rounds c ON c.round_id = q.closed_in "
            "WHERE q.exchange_id = %s AND q.state = 'closed' ORDER BY q.request_id",
            (exchange["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    replied = await _ever_replied(connection, exchange)
    last = await (
        await connection.execute(
            "SELECT digest, disposition, material FROM exchange_rounds WHERE exchange_id = %s "
            "AND disposition IS NOT NULL ORDER BY number DESC LIMIT 1",
            (exchange["exchange_id"],),
        )
    ).fetchone()
    outcome = "agreed" if agreed else "not_agreed" if replied else "not_reviewed"
    review: dict[str, Any] = {
        "exchange_id": str(exchange["exchange_id"]),
        "outcome": outcome,
        "said": {
            "agreed": "reviewed by a counterpart, who accepted exactly what is shown here",
            "not_agreed": "reviewed by a counterpart, and NOT agreed: what is outstanding is "
            "below, and deciding past it is yours",
            "not_reviewed": "a counterpart was wanted, and no review by one is on record",
        }[outcome],
        "policy": exchange["policy"],
        # Who was asked to review this proposal, which is not who reviewed anything: a
        # review on record is shown with who gave it and of which revision (S4-S2-3.8).
        "requested": {
            "provider": exchange["provider"],
            "model_asked_for": exchange["model"],
            "effort_asked_for": exchange.get("effort"),
        },
        "reviewed_by": await _reviews(connection, exchange),
        "rounds": len(_issued(await _rounds(connection, exchange["exchange_id"]))),
        "outstanding": [
            {
                "finding": str(each["finding_id"]),
                "claim": each["claim"],
                "evidence": each["evidence"],
                "proposed": each["resolution"],
                "blocking": each["blocking"],
                "carried_on": each["inherited_of"] is not None,
                "the_analyst_answered": each["answer"]
                or "nothing: there was no round left in which to answer",
                # Why it still stands, as the counterpart said it, beside the Analyst's
                # answer (S4-S4-2.1).
                "what_was_said": await _what_was_said(connection, exchange, each),
            }
            for each in findings
            if each["state"] == "outstanding"
        ],
        # Why each reservation was raised and what change it suggests (S4-S4-3.4).
        "reservations": [
            {
                "finding": str(each["finding_id"]),
                "claim": each["claim"],
                "evidence": each["evidence"],
                "proposed": each["resolution"],
            }
            for each in findings
            if each["state"] == "reservation"
        ],
        "resolved": settled,
        # Each request answered and closed: what was answered before and asked again, the
        # final answer, and the rounds it was answered in and closed by (S4-S4-1.4).
        "answered_and_closed": [
            {
                "request": str(each["request_id"]),
                "asked": each["asked"],
                "answered_before_and_asked_again": list(each["history"] or []),
                "answer": each["answer"],
                "answered_in": (
                    {"review": str(each["answered_in_review"]), "round": each["answered_in"]}
                    if each["answered_in"] is not None
                    else None
                ),
                "closed_by_the_reply_of": (
                    {"review": str(each["closed_in_review"]), "round": each["closed_in"]}
                    if each["closed_in"] is not None
                    else None
                ),
            }
            for each in closed
        ],
        "asked": [
            {
                "request": str(each["request_id"]),
                "asked": each["asked"],
                "answer": each["answer"],
                **(
                    {"note": "the counterpart has not seen this answer"}
                    if each["state"] == "answered"
                    else {"note": "unanswered"}
                ),
                # Answered before, seen by the counterpart, and asked again.
                **(
                    {"answered_before_and_asked_again": list(each["history"])}
                    if each["history"]
                    else {}
                ),
            }
            for each in requests
        ],
    }
    if (
        last is not None
        and last["disposition"] in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS")
        and (last["digest"] != digest)
    ):
        review["accepted_other_material"] = {
            "said": "the counterpart's last acceptance was of other material than is shown here",
            "what_differs": _difference(last["material"], material or {}),
        }
    return review


def _difference(accepted: Mapping[str, Any], shown: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What differs between what was accepted and what is shown, part by part (S4-3.2)."""
    return [
        {"part": key, "accepted": accepted.get(key), "shown": shown.get(key)}
        for key in sorted(set(accepted) | set(shown))
        if accepted.get(key) != shown.get(key)
    ]


async def _reviews(connection: Connection, exchange: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every reply on record for this exchange and those it descends from: who gave it,
    asked for which model, of which revision, and what it said."""
    rows = await (
        await connection.execute(
            "WITH RECURSIVE chain AS (SELECT exchange_id, inherits_from FROM exchanges "
            "WHERE exchange_id = %s UNION ALL SELECT e.exchange_id, e.inherits_from "
            "FROM exchanges e JOIN chain c ON e.exchange_id = c.inherits_from) "
            "SELECT e.provider, e.model, r.roadmap_revision, r.number, r.disposition, "
            "e.exchange_id = %s AS this_proposal, "
            # The agent that gave the reply that took effect, as its call recorded it
            # (S4-S4-1.5).
            "(SELECT jsonb_build_object('name', v.agent_name, 'sha256', v.agent_sha256) "
            # Applied, or being applied: the gate can be opened by that very reply.
            "FROM invocations v WHERE v.assignment_id = r.review_by "
            "AND v.state IN ('returned', 'applied') "
            "ORDER BY v.started_at DESC LIMIT 1) AS agent "
            "FROM exchange_rounds r JOIN chain c "
            "USING (exchange_id) JOIN exchanges e USING (exchange_id) "
            "WHERE r.disposition IS NOT NULL ORDER BY r.issued_at",
            (exchange["exchange_id"], exchange["exchange_id"]),
        )
    ).fetchall()
    return [
        {
            "provider": each["provider"],
            "model_asked_for": each["model"],
            "roadmap_revision": each["roadmap_revision"],
            "round": each["number"],
            "said": each["disposition"],
            "of_this_proposal": each["this_proposal"],
            "agent": each["agent"],
        }
        for each in rows
    ]


async def _ever_replied(connection: Connection, exchange: Mapping[str, Any]) -> bool:
    """A reply of a counterpart's on record for this exchange, or any it carries on from."""
    row = await (
        await connection.execute(
            "WITH RECURSIVE chain AS (SELECT exchange_id, inherits_from FROM exchanges "
            "WHERE exchange_id = %s UNION ALL SELECT e.exchange_id, e.inherits_from "
            "FROM exchanges e JOIN chain c ON e.exchange_id = c.inherits_from) "
            "SELECT EXISTS (SELECT 1 FROM exchange_rounds r JOIN chain c USING (exchange_id) "
            "WHERE r.disposition IS NOT NULL) AS replied",
            (exchange["exchange_id"],),
        )
    ).fetchone()
    return bool(row and row["replied"])


async def gated(
    connection: Connection, exchange_id: uuid.UUID, gate_id: uuid.UUID, outcome: str, digest: str
) -> None:
    """Record that the exchange's gate is open: the counterpart's work for it is ended
    (S4-3.1), and an approval is held to this material (S4-3.2)."""
    await connection.execute(
        "UPDATE exchanges SET state = 'gated', outcome = %s, gate_id = %s, gate_material = %s "
        "WHERE exchange_id = %s",
        (outcome, gate_id, digest, exchange_id),
    )


def _reply_problem(
    reply: Mapping[str, Any],
    digest: str,
    outstanding: Sequence[str],
    answered: Sequence[str] = (),
) -> str | None:
    """Why a counterpart's reply cannot be read one way, or None (D-13). Its shape is
    checked before anything in it is read for meaning."""
    if reply.get("reviewed") != digest:
        return "the reply is of other material than the round it was asked for"
    disposition = reply.get("disposition")
    if disposition not in DISPOSITIONS:
        return f"the disposition is one of {', '.join(DISPOSITIONS)}"
    findings, asks = reply.get("findings", []), reply.get("asks", [])
    verdicts, repeats = reply.get("verdicts", []), reply.get("repeats", [])
    for name, value in (
        ("findings", findings),
        ("asks", asks),
        ("verdicts", verdicts),
        ("repeats", repeats),
    ):
        if not isinstance(value, list):
            return f"{name} is a list"
    if not all(
        isinstance(each, Mapping)
        and all(
            isinstance(each.get(key), str) and each[key].strip()
            for key in ("claim", "evidence", "resolution")
        )
        and isinstance(each.get("blocking"), bool)
        for each in findings
    ):
        return "each finding has a claim, evidence, a proposed resolution and whether it blocks"
    if not all(isinstance(each, str) and each.strip() for each in asks):
        return "what is asked is said"
    if not all(isinstance(each, Mapping) for each in verdicts):
        return "each verdict names a finding and says resolved or stands"
    given = [str(each.get("finding")) for each in verdicts]
    if sorted(given) != sorted(outstanding) or len(set(given)) != len(given):
        return "the reply gives exactly one verdict on each finding that was outstanding"
    if not all(each.get("verdict") in ("resolved", "stands") for each in verdicts):
        return "a verdict on a finding is resolved or stands"
    if (
        not all(isinstance(each, str) for each in repeats)
        or not set(repeats) <= set(answered)
        or len(set(repeats)) != len(repeats)
    ):
        return "what is asked again is a request that was answered, named by its identity"
    stands = any(each["verdict"] == "stands" for each in verdicts)
    blocking = [each for each in findings if each["blocking"]]
    # A finding that stands is an objection maintained: a challenge of its own (S4-S2-1.7).
    if disposition == "CHALLENGE" and not (blocking or stands):
        return "a challenge has a blocking finding, new or standing"
    if disposition == "ACCEPT" and findings:
        return "an acceptance with findings is an acceptance with reservations"
    if disposition == "ACCEPT_WITH_RESERVATIONS" and (blocking or not findings):
        return "an acceptance with reservations has findings, and none of them blocks"
    if disposition in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS") and (asks or repeats or stands):
        return "an acceptance asks nothing and leaves no blocking finding standing"
    if disposition == "REQUEST_INFORMATION" and (findings or not (asks or repeats)):
        return "a request for information asks something, and gives no verdict of its own"
    return None


async def keep_as_evidence(
    connection: Connection, round_id: uuid.UUID, reply: Mapping[str, Any]
) -> None:
    """A reply about material that is no longer what would be shown: what the counterpart
    said is kept on its round, with the digest it is of, and none of its verdicts disposes
    of anything (S4-S2-2.2). The round has been spent."""
    turn = await (
        await connection.execute(
            "SELECT state, digest, exchange_id FROM exchange_rounds WHERE round_id = %s FOR UPDATE",
            (round_id,),
        )
    ).fetchone()
    if turn is None:
        raise ActionRefused(f"there is no round {round_id}")
    # A disposition of the material it was asked about is on record as what the
    # counterpart said of that material, and the exchange as reviewed, only if the reply
    # passes every rule a reply applied would have to (S4-S2-3.1). Nothing of it is applied.
    outstanding = [str(each["finding_id"]) for each in await (
        await connection.execute(
            "SELECT finding_id FROM exchange_findings WHERE exchange_id = %s "
            "AND state = 'outstanding'",
            (turn["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    answered = [str(each["request_id"]) for each in await (
        await connection.execute(
            "SELECT request_id FROM exchange_requests WHERE exchange_id = %s "
            "AND state = 'answered'",
            (turn["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    said = reply.get("disposition")
    of_it = (
        turn["state"] == "owed"
        and _reply_problem(reply, turn["digest"], outstanding, answered) is None
    )
    await connection.execute(
        "UPDATE exchange_rounds SET late_reply = coalesce(late_reply, %s), "
        "reply = CASE WHEN %s THEN %s ELSE reply END, "
        "disposition = CASE WHEN %s THEN %s ELSE disposition END, "
        "state = CASE WHEN state = 'owed' THEN 'abandoned' ELSE state END WHERE round_id = %s",
        (Jsonb(dict(reply)), of_it, Jsonb(dict(reply)), of_it, said if of_it else None, round_id),
    )


async def record_reply(
    connection: Connection, round_id: uuid.UUID, reply: Mapping[str, Any]
) -> dict[str, Any]:
    """A counterpart's reply to a round. It takes effect only if that round is the one
    owed (S4-3.3); otherwise it is kept as evidence and does nothing. What it does is done
    in this transaction: its verdicts, its findings and requests, and what is owed next."""
    located = await (
        await connection.execute(
            "SELECT r.*, e.project_id, e.feature_id FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    if located is None:
        raise ActionRefused(f"there is no round {round_id}")
    exchange = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE exchange_id = %s FOR UPDATE", (located["exchange_id"],)
        )
    ).fetchone()
    assert exchange is not None
    exchange = dict(exchange)
    turn = await (
        await connection.execute(
            "SELECT * FROM exchange_rounds WHERE round_id = %s FOR UPDATE", (round_id,)
        )
    ).fetchone()
    assert turn is not None
    if turn["state"] != "owed" or exchange["state"] != "open":
        await connection.execute(
            "UPDATE exchange_rounds SET late_reply = coalesce(late_reply, %s) WHERE round_id = %s",
            (Jsonb(dict(reply)), round_id),
        )
        return {"applied": False, "why": "the round is not the one owed: kept as evidence"}
    outstanding = [
        str(each["finding_id"])
        for each in await (
            await connection.execute(
                "SELECT finding_id FROM exchange_findings WHERE exchange_id = %s "
                "AND state = 'outstanding'",
                (exchange["exchange_id"],),
            )
        ).fetchall()
    ]
    answered = [
        str(each["request_id"])
        for each in await (
            await connection.execute(
                "SELECT request_id FROM exchange_requests WHERE exchange_id = %s "
                "AND state = 'answered'",
                (exchange["exchange_id"],),
            )
        ).fetchall()
    ]
    problem = _reply_problem(reply, turn["digest"], outstanding, answered)
    if problem is not None:
        raise ReplyRefused(problem)
    for each in reply.get("verdicts", []):
        if each["verdict"] == "resolved":
            await connection.execute(
                "UPDATE exchange_findings SET state = 'resolved', resolved_in = %s "
                "WHERE finding_id = %s",
                (round_id, uuid.UUID(each["finding"])),
            )
    if reply.get("findings"):
        await autonomy.lock_project(connection, exchange["project_id"])
    for each in reply.get("findings", []):
        finding_id = uuid.uuid7()
        await connection.execute(
            "INSERT INTO exchange_findings (finding_id, exchange_id, raised_in, claim, evidence, "
            "resolution, blocking, state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (finding_id, exchange["exchange_id"], round_id, each["claim"], each["evidence"],
             each["resolution"], each["blocking"],
             "outstanding" if each["blocking"] else "reservation"),
        )  # fmt: skip
        # Each as it is raised: the one that reaches a policy's limit is named (S6-S2-1.8).
        await autonomy.check_limits(
            connection, exchange["project_id"], exchange["feature_id"], "findings",
            reached_by=str(finding_id),
        )  # fmt: skip
    # What it asks again keeps its answer as history, seen in this round, and is open
    # again (S4-S2-1.8). Anything else it was answered and does not ask again is closed.
    for repeated in reply.get("repeats", []):
        await connection.execute(
            "UPDATE exchange_requests SET history = history || jsonb_build_array("
            "jsonb_build_object('answer', answer, 'seen_in_round', %s::int, "
            # Round numbers start again in each review: named with it (S4-S4-2.3).
            "'seen_in_review', %s::text)), answer = NULL, "
            "state = 'unanswered' WHERE request_id = %s",
            (turn["number"], str(turn["exchange_id"]), uuid.UUID(repeated)),
        )
    await connection.execute(
        "UPDATE exchange_requests SET state = 'closed', closed_in = %s WHERE exchange_id = %s "
        "AND state = 'answered'",
        (round_id, exchange["exchange_id"]),
    )
    for asked in reply.get("asks", []):
        await connection.execute(
            "INSERT INTO exchange_requests (request_id, exchange_id, raised_in, asked, state) "
            "VALUES (%s, %s, %s, %s, 'unanswered')",
            (uuid.uuid7(), exchange["exchange_id"], round_id, asked),
        )
    await connection.execute(
        "UPDATE exchange_rounds SET state = 'replied', reply = %s, disposition = %s "
        "WHERE round_id = %s",
        (Jsonb(dict(reply)), reply["disposition"], round_id),
    )
    await append_event(
        connection,
        exchange["project_id"],
        "exchange.replied",
        subject_id=exchange["feature_id"],
        payload={
            "exchange_id": str(exchange["exchange_id"]),
            "round_id": str(round_id),
            "disposition": reply["disposition"],
        },
    )
    rounds = await _rounds(connection, exchange["exchange_id"])
    if await _agreed(connection, exchange, reply):
        # Agreed on what the counterpart was shown. The gate opens on it only if it is
        # still what would be shown (S4-2.4): the caller assembles it and compares.
        await connection.execute(
            "UPDATE exchange_rounds SET state = 'settled' WHERE round_id = %s", (round_id,)
        )
        return {"applied": True, "next": "compare", "accepted": turn["digest"]}
    if len(_issued(rounds)) < exchange["cap"]:
        return {"applied": True, "next": "analyst", "round_id": round_id}
    await connection.execute(
        "UPDATE exchange_rounds SET state = 'settled' WHERE round_id = %s", (round_id,)
    )
    # Not agreed, and no round left: the gate is opened by `present`, which says the cap
    # was why.
    return {"applied": True, "next": "gate"}


async def _cap_reached(connection: Connection, exchange: Mapping[str, Any], issued: int) -> None:
    """Said once per review, when its rounds being spent is why it opens its gate not
    agreed, or waits: never when the last allowed round agrees, and not again when the
    same review is reconfirmed (S5-1.8)."""
    first = await (
        await connection.execute(
            "UPDATE exchanges SET cap_reached_at = clock_timestamp() "
            "WHERE exchange_id = %s AND cap_reached_at IS NULL RETURNING project_id",
            (exchange["exchange_id"],),
        )
    ).fetchone()
    if first is None:
        return
    await append_event(
        connection,
        first["project_id"],
        "exchange.cap_reached",
        subject_id=str(exchange["exchange_id"]),
        payload={
            "exchange_id": str(exchange["exchange_id"]),
            "rounds": issued,
            "cap": exchange["cap"],
        },
    )


async def _agreed(
    connection: Connection, exchange: Mapping[str, Any], reply: Mapping[str, Any]
) -> bool:
    if reply["disposition"] not in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS"):
        return False
    row = await (
        await connection.execute(
            "SELECT EXISTS (SELECT 1 FROM exchange_findings WHERE exchange_id = %s "
            "AND state = 'outstanding') AS blocked, EXISTS (SELECT 1 FROM exchange_requests "
            "WHERE exchange_id = %s AND state IN ('unanswered', 'answered')) AS asked, "
            # Only a question that is the exchange's own (S4-S2-2.8): one asked for the
            # work that commissioned the proposal or that owes a response in its review.
            "EXISTS (SELECT 1 FROM questions q WHERE q.state = 'open' AND (q.asked_for = %s "
            "OR q.asked_for IN (SELECT response_by FROM exchange_rounds "
            "WHERE exchange_id = %s AND response_by IS NOT NULL))) AS questioned",
            (
                exchange["exchange_id"],
                exchange["exchange_id"],
                exchange["commission"],
                exchange["exchange_id"],
            ),
        )
    ).fetchone()
    assert row is not None
    return not (row["blocked"] or row["asked"] or row["questioned"])


def _response_problem(
    response: Mapping[str, Any],
    outstanding: Sequence[str],
    unanswered: Sequence[str],
    restate: bool = False,
) -> str | None:
    answers, replies = response.get("findings", []), response.get("requests", [])
    if not isinstance(answers, list) or not all(isinstance(each, Mapping) for each in answers):
        return "the answers to findings are a list, each naming a finding"
    if not isinstance(replies, list) or not all(isinstance(each, Mapping) for each in replies):
        return "the answers to requests are a list, each naming a request"
    given = [str(each.get("finding")) for each in answers]
    if sorted(given) != sorted(outstanding) or len(set(given)) != len(given):
        return "the response answers each outstanding finding once, by its identity"
    for each in answers:
        if each.get("verdict") not in ("accepted", "rebutted"):
            return "a finding is accepted or rebutted"
        if not isinstance(each.get("why"), str) or not each["why"].strip():
            return "an answer to a finding says why"
    answered = [str(each.get("request")) for each in replies]
    if sorted(answered) != sorted(unanswered) or len(set(answered)) != len(answered):
        return "the response answers each request that is unanswered, once"
    if not all(isinstance(each.get("answer"), str) and each["answer"].strip() for each in replies):
        return "an answer to a request says something"
    if restate and any(each["verdict"] == "accepted" for each in answers):
        return "a finding accepted is answered by a revision, and this restates the proposal"
    return None


async def record_response(
    connection: Connection,
    round_id: uuid.UUID,
    response: Mapping[str, Any],
    *,
    restate: bool = False,
) -> dict[str, Any]:
    """The Analyst's response to a round's reply: each outstanding finding accepted or
    rebutted with why, each request answered. Only for the round owed (S4-3.3). What
    comes next is the next round, of the proposal as it then is: a revision the Analyst
    publishes, or the same one presented again."""
    turn = await (
        await connection.execute(
            "SELECT r.*, e.state AS exchange_state FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE r.round_id = %s FOR UPDATE OF r",
            (round_id,),
        )
    ).fetchone()
    if turn is None:
        raise ActionRefused(f"there is no round {round_id}")
    if turn["state"] != "replied" or turn["exchange_state"] != "open":
        raise ActionRefused("no response is owed in this round: it is stale")
    outstanding = [str(each["finding_id"]) for each in await (
        await connection.execute(
            "SELECT finding_id FROM exchange_findings WHERE exchange_id = %s "
            "AND state = 'outstanding'",
            (turn["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    unanswered = [str(each["request_id"]) for each in await (
        await connection.execute(
            "SELECT request_id FROM exchange_requests WHERE exchange_id = %s "
            "AND state = 'unanswered'",
            (turn["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    problem = _response_problem(response, outstanding, unanswered, restate)
    if problem is not None:
        raise ReplyRefused(problem)
    for each in response.get("findings") or []:
        await connection.execute(
            "UPDATE exchange_findings SET answer = %s WHERE finding_id = %s",
            (Jsonb({"verdict": each["verdict"], "why": each["why"]}), uuid.UUID(each["finding"])),
        )
    for each in response.get("requests") or []:
        await connection.execute(
            "UPDATE exchange_requests SET state = 'answered', answer = %s, answered_in = %s "
            "WHERE request_id = %s",
            (each["answer"], round_id, uuid.UUID(each["request"])),
        )
    await connection.execute(
        "UPDATE exchange_rounds SET state = 'responded', response = %s WHERE round_id = %s",
        (Jsonb(dict(response)), round_id),
    )
    return {"exchange_id": turn["exchange_id"]}


async def unavailable(
    connection: Connection, round_id: uuid.UUID, because: str = "counterpart"
) -> dict[str, Any]:
    """The counterpart could not be had for the work owed in this round. Required: the
    exchange waits, with an item of its own (step 3). Best effort: its gate opens, as not
    agreed if anything was ever said in it or in one it descends from, and as not
    reviewed if nothing was (S4-1.1). About this round's work and nothing else: once that
    has been replied to, or the exchange has moved on, it says nothing (S4-S2-1.4)."""
    turn = await (
        await connection.execute(
            "SELECT * FROM exchange_rounds WHERE round_id = %s FOR UPDATE", (round_id,)
        )
    ).fetchone()
    if turn is None:
        raise ActionRefused(f"there is no round {round_id}")
    exchange_id = turn["exchange_id"]
    exchange = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE exchange_id = %s FOR UPDATE", (exchange_id,)
        )
    ).fetchone()
    assert exchange is not None
    if exchange["state"] != "open" or turn["state"] != "owed":
        return {"next": "nothing"}
    await connection.execute(
        "UPDATE exchange_rounds SET state = 'abandoned' WHERE exchange_id = %s AND state = 'owed'",
        (exchange_id,),
    )
    if because == "set_aside" and exchange["policy"] == "best_effort":
        # The Product Owner went on without this counterpart's call: a best-effort review
        # buys no further round, whatever reconfirmation follows (S4-S3B-2.1). Its cap is
        # as it was: a required review waits for the person, and keeps every round it
        # was given (S4-S3B-3.3).
        await connection.execute(
            "UPDATE exchanges SET no_more_rounds = true WHERE exchange_id = %s", (exchange_id,)
        )
    if exchange["policy"] == "required":
        await connection.execute(
            # Why, and since when: what a decision about it is held to (S4-S3B-1.6).
            "UPDATE exchanges SET state = 'waiting', waiting_for = %s, "
            "waiting_since = clock_timestamp() WHERE exchange_id = %s",
            (because, exchange_id),
        )
        return {"next": "waiting"}
    return {"next": "gate"}


async def reserve_slot(
    connection: Connection, exchange_id: uuid.UUID, invocation_id: uuid.UUID
) -> bool:
    """A slot of the exchange's allowance for a call about to be admitted, in the
    admitting transaction (S4-3.6). False if none is left: nothing is admitted."""
    taken = await (
        await connection.execute(
            "UPDATE exchanges SET used = used + 1 WHERE exchange_id = %s AND used < allowance "
            "RETURNING exchange_id",
            (exchange_id,),
        )
    ).fetchone()
    if taken is None:
        return False
    await connection.execute(
        "INSERT INTO exchange_slots (invocation_id, exchange_id) VALUES (%s, %s)",
        (invocation_id, exchange_id),
    )
    return True


async def release_slot(connection: Connection, invocation_id: uuid.UUID) -> bool:
    """A call found never to have been launched gives its slot back, once. It authorises
    nothing by doing so."""
    released = await (
        await connection.execute(
            "UPDATE exchange_slots SET released_at = clock_timestamp() WHERE invocation_id = %s "
            "AND released_at IS NULL RETURNING exchange_id",
            (invocation_id,),
        )
    ).fetchone()
    if released is None:
        return False
    await connection.execute(
        "UPDATE exchanges SET used = used - 1 WHERE exchange_id = %s", (released["exchange_id"],)
    )
    return True


async def of_gate(connection: Connection, gate_id: uuid.UUID) -> dict[str, Any] | None:
    row = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE gate_id = %s FOR UPDATE", (gate_id,)
        )
    ).fetchone()
    return dict(row) if row else None


async def decided(connection: Connection, gate_id: uuid.UUID, outcome: str) -> None:
    """The Product Owner decided the exchange's gate. Approved: what was outstanding and
    asked is disposed of by their decision, exactly as shown. Sent back: it stays open,
    to be carried into the exchange of the proposal that answers them (S4-3.4)."""
    exchange = await of_gate(connection, gate_id)
    if exchange is None:
        return
    if outcome == "approved":
        # The audit of it: which material, reviewed how, the Product Owner approved.
        await append_event(
            connection,
            exchange["project_id"],
            "exchange.approved",
            subject_id=exchange["feature_id"],
            payload={
                "exchange_id": str(exchange["exchange_id"]),
                "gate_id": str(gate_id),
                "material_digest": exchange["gate_material"],
                "outcome": exchange["outcome"],
            },
        )
        await connection.execute(
            "UPDATE exchange_findings SET state = 'disposed' WHERE exchange_id = %s "
            "AND state = 'outstanding'",
            (exchange["exchange_id"],),
        )
        await connection.execute(
            "UPDATE exchange_requests SET state = 'disposed' WHERE exchange_id = %s "
            "AND state IN ('unanswered', 'answered')",
            (exchange["exchange_id"],),
        )
        await connection.execute(
            "UPDATE exchanges SET state = 'closed' WHERE exchange_id = %s",
            (exchange["exchange_id"],),
        )
    else:
        await connection.execute(
            "UPDATE exchanges SET state = 'sent_back' WHERE exchange_id = %s",
            (exchange["exchange_id"],),
        )


async def _owe_work(
    connection: Connection, exchange: Mapping[str, Any], round_id: uuid.UUID, kind: str
) -> uuid.UUID:
    """Owe the work a round asks for, as work for a worker: the counterpart's review of
    it, or the Analyst's response to its reply. Named on the round."""
    role, column, event = (
        ("counterpart", "review_by", "exchange.review_requested")
        if kind == COUNTERPART
        else ("analyst", "response_by", "exchange.response_requested")
    )
    assignment_id = await owe(
        connection,
        kind,
        Envelope(
            message_kind=MessageKind.COMMAND,
            event_type=event,
            project_id=exchange["project_id"],
            sender=_SENDER,
            recipient=role,
            # Once per occasion: the same round's work owed again is another command.
            idempotency_key=f"{kind}:{round_id}:{uuid.uuid7()}",
            correlation_id=exchange["exchange_id"],
            payload={"feature_id": exchange["feature_id"], "round_id": str(round_id)},
        ),
        issued_on={"exchange_id": str(exchange["exchange_id"]), "round_id": str(round_id)},
        feature_id=exchange["feature_id"],
    )
    await connection.execute(
        f"UPDATE exchange_rounds SET {column} = %s WHERE round_id = %s",
        (assignment_id, round_id),
    )
    return assignment_id


async def owe_response(connection: Connection, round_id: uuid.UUID) -> uuid.UUID:
    """The counterpart's reply in this round is the Analyst's to answer, as work."""
    exchange = await (
        await connection.execute(
            "SELECT e.* FROM exchanges e JOIN exchange_rounds r USING (exchange_id) "
            "WHERE r.round_id = %s",
            (round_id,),
        )
    ).fetchone()
    assert exchange is not None
    return await _owe_work(connection, exchange, round_id, RESPOND)


# The state a round is in while its work is owed: anything else and the work is over.
_OWED_WHILE = {COUNTERPART: "owed", RESPOND: "replied"}


async def end_work_overtaken(connection: Connection, project_id: str, feature_id: str) -> None:
    """Whatever work of the feature's exchanges is no longer what its round asks for, or
    is of an exchange that is no longer open, is ended: its round moved on, its exchange
    waits, was gated, superseded or retired. Asked wherever an exchange may have moved;
    admission asks the same of the one call it is admitting."""
    rows = await (
        await connection.execute(
            "SELECT a.assignment_id FROM assignments a JOIN exchange_rounds r "
            "ON r.round_id = (a.issued_on->>'round_id')::uuid JOIN exchanges e "
            "USING (exchange_id) WHERE a.project_id = %s AND a.feature_id = %s "
            "AND a.kind = ANY(%s) AND a.state IN ('wanted', 'granted') "
            # A review waiting for a counterpart is still the counterpart's to take: its
            # work, offered again, is not ended by the wait (S4-S3B-2.4).
            "AND (NOT (e.state = 'open' OR (e.state = 'waiting' AND e.waiting_for = "
            "'counterpart' AND a.kind = 'counterpart')) OR r.state <> CASE a.kind "
            "WHEN 'counterpart' THEN 'owed' ELSE 'replied' END)",
            (project_id, feature_id, list(_OWED_WHILE)),
        )
    ).fetchall()
    for each in rows:
        await retire_work(connection, each["assignment_id"])


async def still_owed(connection: Connection, assignment: Mapping[str, Any]) -> str | None:
    """Why this work of an exchange is not the work there is to do now, or None."""
    row = await (
        await connection.execute(
            "SELECT r.state, e.state AS exchange_state, e.waiting_for, "
            "p.current_on IS DISTINCT FROM "
            "feature_basis(e.project_id, e.feature_id) AS awaiting_its_author "
            "FROM exchange_rounds r JOIN exchanges e USING (exchange_id) "
            "LEFT JOIN roadmaps p ON p.project_id = e.project_id AND p.feature_id = e.feature_id "
            "AND p.revision = r.roadmap_revision WHERE r.round_id = %s",
            (uuid.UUID(assignment["issued_on"]["round_id"]),),
        )
    ).fetchone()
    waiting_for_it = (
        row is not None
        and row["exchange_state"] == "waiting"
        and row["waiting_for"] == "counterpart"
        and assignment["kind"] == COUNTERPART
    )
    if row is None or (row["exchange_state"] != "open" and not waiting_for_it):
        return "the review this work is for is no longer open"
    if row["state"] != _OWED_WHILE[assignment["kind"]]:
        return "the round this work is for has moved on"
    if assignment["kind"] == COUNTERPART and row["awaiting_its_author"]:
        # Relay knows already that whatever the counterpart said could not settle it: the
        # proposal waits for its author to reconfirm it (S4-S3A-1.3).
        return "the proposal waits for its author to reconfirm it on the decisions as they now are"
    return None


async def owe_what_was_never_owed(connection: Connection, project_id: str) -> None:
    """A round owed, or replied and waiting for the Analyst, that never had its work owed:
    one left by the build before this step's (S4-S3A-1.12). Its work is owed now, once.
    A round whose work was owed and has since ended is not owed it again by this."""
    rows = await (
        await connection.execute(
            "SELECT e.*, r.round_id, r.state AS round_state FROM exchange_rounds r JOIN exchanges e "
            "USING (exchange_id) WHERE e.project_id = %s AND e.state = 'open' AND "
            "((r.state = 'owed' AND r.review_by IS NULL) OR "
            "(r.state = 'replied' AND r.response_by IS NULL)) ORDER BY r.issued_at",
            (project_id,),
        )
    ).fetchall()
    for each in rows:
        await _owe_work(
            connection,
            each,
            each["round_id"],
            COUNTERPART if each["round_state"] == "owed" else RESPOND,
        )


async def owe_review_again(
    connection: Connection, exchange: Mapping[str, Any], round_id: uuid.UUID
) -> uuid.UUID:
    """The counterpart's review of a round, owed again after the Product Owner wanted it
    again: new work, named on the round."""
    return await _owe_work(connection, exchange, round_id, COUNTERPART)


async def reviews_under_way(connection: Connection, project_id: str) -> list[dict[str, Any]]:
    """Each roadmap review under way in a project, as the board and a session show it: how
    far it has got, what it may still spend, and whose turn it is."""
    rows = await (
        await connection.execute(
            "SELECT e.exchange_id, e.feature_id, e.state, e.policy, e.provider, e.model, "
            "e.effort, e.cap, e.used, e.allowance, (SELECT count(*) FROM exchange_rounds r "
            "WHERE r.exchange_id = e.exchange_id AND r.number >= 1) AS issued, (SELECT r.state "
            "FROM exchange_rounds r WHERE r.exchange_id = e.exchange_id AND r.number >= 1 "
            "ORDER BY r.number DESC LIMIT 1) AS last_round, (SELECT count(*) FROM "
            "exchange_findings f WHERE f.exchange_id = e.exchange_id AND f.state = "
            "'outstanding') AS outstanding, "
            # Stopped on something only the Product Owner can settle: a counterpart's call
            # parked, or a question the Analyst asked instead of responding (S4-S3B-1.14).
            "(SELECT a.kind || CASE WHEN a.state = 'asked' THEN ':asked' ELSE ':parked' END "
            "FROM assignments a WHERE a.issued_on->>'exchange_id' = "
            "e.exchange_id::text AND ((a.state IN ('wanted', 'granted') AND a.parked IS NOT "
            # Parked, with the person still asked about it: set aside, nobody's turn
            # (S4-S3B-3.12).
            "NULL AND EXISTS (SELECT 1 FROM inbox_items i JOIN invocations v USING "
            "(invocation_id) WHERE v.assignment_id = a.assignment_id AND i.state = 'open')) "
            "OR a.state = 'asked') AND NOT EXISTS (SELECT 1 FROM assignments b WHERE "
            "b.succeeds = a.assignment_id) LIMIT 1) AS stopped "
            "FROM exchanges e WHERE e.project_id = %s "
            "AND e.state IN ('open', 'waiting') ORDER BY e.started_at",
            (project_id,),
        )
    ).fetchall()
    turn = {"owed": "the counterpart", "replied": "the Analyst"}
    return [
        {
            "feature": each["feature_id"],
            "state": each["state"],
            "policy": each["policy"],
            "by": f"{each['provider']} {each['model']}",
            "effort": each["effort"],
            "rounds": f"{each['issued']} of {each['cap']}",
            "calls": f"{each['used']} of {each['allowance']}",
            "findings_outstanding": int(each["outstanding"]),
            "whose_turn": (
                "the Product Owner's"
                if each["state"] == "waiting"
                else "the Product Owner's (a counterpart's call is parked)"
                if each["stopped"] == f"{COUNTERPART}:parked"
                else "the Product Owner's (the Analyst's response is parked on its call)"
                if each["stopped"] == f"{RESPOND}:parked"
                # A question the Analyst asked instead of responding (S4-S3B-2.13).
                else "the Product Owner's (the Analyst asked a question)"
                if each["stopped"] == f"{RESPOND}:asked"
                else turn.get(each["last_round"] or "", "nobody's yet")
            ),
        }
        for each in rows
    ]


async def issue_round(
    connection: Connection,
    exchange: Mapping[str, Any],
    rounds: Sequence[Mapping[str, Any]],
    revision: int,
    material: Mapping[str, Any],
) -> uuid.UUID:
    """A round of this material, owed to the counterpart as work. The exchange is open."""
    digest = digest_of(material)
    round_id = uuid.uuid7()
    await connection.execute(
        "INSERT INTO exchange_rounds (round_id, exchange_id, number, roadmap_revision, "
        "material, digest) VALUES (%s, %s, %s, %s, %s, %s)",
        (round_id, exchange["exchange_id"], (rounds[-1]["number"] + 1) if rounds else 1,
         revision, Jsonb(dict(material)), digest),
    )  # fmt: skip
    await connection.execute(
        "UPDATE exchanges SET state = 'open' WHERE exchange_id = %s", (exchange["exchange_id"],)
    )
    await _owe_work(connection, exchange, round_id, COUNTERPART)
    await append_event(
        connection,
        exchange["project_id"],
        "exchange.round_owed",
        subject_id=exchange["feature_id"],
        payload={
            "exchange_id": str(exchange["exchange_id"]),
            "round_id": str(round_id),
            "material_digest": digest,
            "roadmap_revision": revision,
        },
    )
    return round_id


async def _lineage(connection: Connection, finding: Mapping[str, Any]) -> tuple[list[str], str]:
    """Every copy of a finding, across every review it was carried through, and the one
    first raised: copies name that one, however many reviews lie between (S4-S4-2.2)."""
    origin = str(finding.get("inherited_of") or finding["finding_id"])
    copies = {origin}
    while True:
        found = {
            str(each["finding_id"])
            for each in await (
                await connection.execute(
                    "SELECT finding_id FROM exchange_findings WHERE inherited_of = ANY(%s)",
                    ([uuid.UUID(each) for each in copies],),
                )
            ).fetchall()
        }
        if found <= copies:
            return sorted(copies), origin
        copies |= found


async def _what_was_said(
    connection: Connection, exchange: Mapping[str, Any], finding: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """What was said of a finding, round by round, in this review and every one it descends
    from: each verdict of the counterpart's and each answer of the Analyst's, with why. A
    reply kept as evidence, of material that had since moved on, is shown as that: it
    took no effect (S4-S4-2.4)."""
    lineage, _ = await _lineage(connection, finding)
    said = await (
        await connection.execute(
            "WITH RECURSIVE chain AS (SELECT exchange_id, inherits_from FROM exchanges "
            "WHERE exchange_id = %s UNION ALL SELECT e.exchange_id, e.inherits_from "
            "FROM exchanges e JOIN chain c ON e.exchange_id = c.inherits_from) "
            "SELECT r.exchange_id, r.number, r.late_reply, r.reply, r.response FROM exchange_rounds r "
            "JOIN chain USING (exchange_id) WHERE r.number >= 1 ORDER BY r.issued_at",
            (exchange["exchange_id"],),
        )
    ).fetchall()
    history: list[dict[str, Any]] = []
    for turn in said:
        where = {"review": str(turn["exchange_id"]), "round": turn["number"]}
        # Kept as evidence when it arrived, and applied to nothing: a reply that took effect
        # is never kept so, whatever later happened to its round (S4-S4-3.3).
        kept_only = turn["late_reply"] is not None
        for verdict in (turn["reply"] or {}).get("verdicts", []):
            if isinstance(verdict, dict) and str(verdict.get("finding")) in lineage:
                history.append(
                    {
                        **where,
                        "the_counterpart": verdict.get("verdict"),
                        "why": verdict.get("why"),
                        **(
                            {"took_no_effect": "kept as evidence: the material it was of had "
                             "moved on"}
                            if kept_only
                            else {}
                        ),
                    }
                )  # fmt: skip
        for answer in (turn["response"] or {}).get("findings", []):
            if isinstance(answer, dict) and str(answer.get("finding")) in lineage:
                history.append({**where, "the_analyst": answer.get("verdict"),
                                "why": answer.get("why")})  # fmt: skip
    return history


async def _settled_findings(
    connection: Connection, exchange: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Each finding raised and resolved, with what was said of it round by round, where it
    was first raised and where it was resolved (S4-S4-1.2, 1.3, 2.2)."""
    rows = await (
        await connection.execute(
            "SELECT f.finding_id, f.claim, f.evidence, f.resolution, f.inherited_of, "
            "resolved.number AS resolved_in FROM exchange_findings f "
            "LEFT JOIN exchange_rounds resolved ON resolved.round_id = f.resolved_in "
            "WHERE f.exchange_id = %s AND f.state = 'resolved' ORDER BY f.finding_id",
            (exchange["exchange_id"],),
        )
    ).fetchall()
    settled = []
    for each in rows:
        _, origin = await _lineage(connection, each)
        raised = await (
            await connection.execute(
                "SELECT r.number, r.exchange_id FROM exchange_findings f JOIN exchange_rounds r "
                "ON r.round_id = f.raised_in WHERE f.finding_id = %s",
                (uuid.UUID(origin),),
            )
        ).fetchone()
        settled.append(
            {
                "finding": str(each["finding_id"]),
                "claim": each["claim"],
                "evidence": each["evidence"],
                "proposed": each["resolution"],
                "raised_in": (
                    {"review": str(raised["exchange_id"]), "round": raised["number"]}
                    if raised
                    else None
                ),
                "what_was_said": await _what_was_said(connection, exchange, each),
                "resolved_in": {
                    "review": str(exchange["exchange_id"]),
                    "round": each["resolved_in"],
                },
            }
        )
    return settled


async def in_full(
    connection: Connection, project_id: str, exchange_id: uuid.UUID
) -> dict[str, Any] | None:
    """A review of this project's, whole, for display: its rounds with the replies each
    retained, its findings, its requests for information with their history, and how it
    stood when its gate opened. None for any other identity, another project's included.
    Three things are kept apart and never folded into one: the review's outcome, what a
    person decided about it, and what arrived too late to take effect (S7-2.6, S7-3.4,
    S7-3.5)."""
    exchange = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE exchange_id = %s AND project_id = %s",
            (exchange_id, project_id),
        )
    ).fetchone()
    if exchange is None:
        return None
    rounds = await _rounds(connection, exchange_id)
    number_of = {each["round_id"]: each["number"] for each in rounds}
    # A reply that took effect left an event for its round: that, and not a comparison of
    # two columns, is what says it did; and when Relay recorded it (S7-S2-1.6).
    took_effect = {
        each["round_id"]: each["recorded_at"]
        for each in await (
            await connection.execute(
                "SELECT payload->>'round_id' AS round_id, min(recorded_at) AS recorded_at "
                "FROM events WHERE project_id = %s AND event_type = 'exchange.replied' "
                "AND payload->>'exchange_id' = %s GROUP BY 1",
                (project_id, str(exchange_id)),
            )
        ).fetchall()
    }
    findings = await (
        await connection.execute(
            # With where each was first raised: for one carried on, the round of the
            # earlier review, and not the anchor it hangs from here (S7-S2-1.5).
            "WITH RECURSIVE first AS (SELECT finding_id, finding_id AS origin, inherited_of "
            "FROM exchange_findings WHERE exchange_id = %s UNION ALL SELECT f.finding_id, "
            "o.finding_id, o.inherited_of FROM first f JOIN exchange_findings o "
            "ON o.finding_id = f.inherited_of) "
            "SELECT x.*, r.number AS first_raised_in, r.exchange_id AS first_raised_review, "
            "(SELECT v.exchange_id FROM exchange_rounds v WHERE v.round_id = x.resolved_in) "
            "AS resolved_review FROM exchange_findings x "
            "JOIN first f ON f.finding_id = x.finding_id AND f.inherited_of IS NULL "
            "JOIN exchange_findings o ON o.finding_id = f.origin "
            "JOIN exchange_rounds r ON r.round_id = o.raised_in "
            "WHERE x.exchange_id = %s ORDER BY x.raised_at, x.finding_id",
            (exchange_id, exchange_id),
        )
    ).fetchall()
    requests = await (
        await connection.execute(
            "WITH RECURSIVE first AS (SELECT request_id, request_id AS origin, inherited_of "
            "FROM exchange_requests WHERE exchange_id = %s UNION ALL SELECT f.request_id, "
            "o.request_id, o.inherited_of FROM first f JOIN exchange_requests o "
            "ON o.request_id = f.inherited_of) "
            "SELECT x.*, r.number AS first_raised_in, r.exchange_id AS first_raised_review, "
            "a.number AS answered_in_number, a.exchange_id AS answered_review, "
            "c.number AS closed_in_number, c.exchange_id AS closed_review "
            "FROM exchange_requests x "
            "JOIN first f ON f.request_id = x.request_id AND f.inherited_of IS NULL "
            "JOIN exchange_requests o ON o.request_id = f.origin "
            "JOIN exchange_rounds r ON r.round_id = o.raised_in "
            # Where it was answered: by its own record, or, for one carried by a build
            # that did not copy that, by the request it was carried from (S7-S2-3.5).
            "LEFT JOIN exchange_rounds a ON a.round_id = coalesce(x.answered_in, o.answered_in) "
            "LEFT JOIN exchange_rounds c ON c.round_id = x.closed_in "
            "WHERE x.exchange_id = %s ORDER BY x.request_id",
            (exchange_id, exchange_id),
        )
    ).fetchall()
    return {
        "exchange_id": str(exchange_id),
        "feature": exchange["feature_id"],
        "state": exchange["state"],
        # As stored: agreed, not_agreed or not_reviewed; none until its gate opens. A
        # waiver is a person's decision, and is not an outcome.
        "outcome": exchange["outcome"],
        "policy": exchange["policy"],
        "asked_of": {
            "provider": exchange["provider"],
            "model": exchange["model"],
            "effort": exchange.get("effort"),
        },
        "calls": {"used": exchange["used"], "allowed": exchange["allowance"]},
        "gate_id": None if exchange["gate_id"] is None else str(exchange["gate_id"]),
        "started_at": exchange["started_at"],
        "carries_on": (
            None if exchange["inherits_from"] is None else str(exchange["inherits_from"])
        ),
        "rounds": [
            {
                "number": each["number"],
                "roadmap_revision": each["roadmap_revision"],
                "digest": each["digest"],
                "state": each["state"],
                "issued_at": each["issued_at"],
                "material": each["material"],
                "replies": _retained(each, took_effect.get(str(each["round_id"]))),
                "response": each["response"],
            }
            # Round nought is where what was carried on hangs, and is no round of the
            # counterpart's (S7-S2-1.5).
            for each in rounds
            if each["number"] > 0
        ],
        "findings": [
            {
                "finding": str(each["finding_id"]),
                "raised_in_round": each["first_raised_in"],
                # The review that round was of: this one, or an earlier one it was
                # carried on from. A round's number alone does not say (S7-S2-2.4).
                "raised_in_review": str(each["first_raised_review"]),
                "resolved_in_review": _text(each["resolved_review"]),
                "carried_on": each["inherited_of"] is not None,
                "blocking": each["blocking"],
                "state": each["state"],
                "claim": each["claim"],
                "evidence": each["evidence"],
                "proposed": each["resolution"],
                "the_analyst_answered": each["answer"],
                "resolved_in_round": number_of.get(each["resolved_in"]),
            }
            for each in findings
        ],
        "requests": [
            {
                "request": str(each["request_id"]),
                "raised_in_round": each["first_raised_in"],
                "raised_in_review": str(each["first_raised_review"]),
                "answered_in_review": _text(each["answered_review"]),
                "closed_in_round": each["closed_in_number"],
                "closed_in_review": _text(each["closed_review"]),
                "carried_on": each["inherited_of"] is not None,
                "asked": each["asked"],
                # unanswered; answered, and awaiting the counterpart's review; or closed.
                "state": each["state"],
                "answer": each["answer"],
                # The round's own number, in whichever review it was answered.
                "answered_in_round": each["answered_in_number"],
                "history": list(each["history"] or []),
            }
            for each in requests
        ],
    }


def _retained(turn: Mapping[str, Any], recorded_at: Any = None) -> list[dict[str, Any]]:
    """The replies a round retains, as its record has them: the one that took effect, if
    one did, and one kept as late. `recorded_at`: when Relay recorded a reply to the round
    as taking effect, if it did. A reply stored as both columns with no such record is an
    acceptance of material that had moved on: one reply, and it took no effect. The same
    words sent again after the round settled are in both columns too, and the first did
    take effect: the record of that says so (S7-3.5, S7-S2-1.6). A late reply's arrival
    has no record."""
    reply, late = turn["reply"], turn["late_reply"]
    kept: list[dict[str, Any]] = []
    if reply is not None:
        kept.append(
            {
                "took_effect": recorded_at is not None or late is None or reply != late,
                "disposition": turn["disposition"] or _disposition(reply),
                "arrived": (
                    f"recorded by Relay at {recorded_at.isoformat(timespec='seconds')}"
                    if recorded_at is not None
                    else "time not recorded"
                ),
                "said": reply,
            }
        )
    if late is not None and (reply is None or late != reply or recorded_at is not None):
        kept.append(
            {
                "took_effect": False,
                "disposition": _disposition(late),
                "arrived": "time not recorded",
                "said": late,
            }
        )
    return kept


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _disposition(reply: Any) -> str | None:
    said = reply.get("disposition") if isinstance(reply, Mapping) else None
    return said if isinstance(said, str) else None
