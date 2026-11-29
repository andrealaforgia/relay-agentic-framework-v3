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

from relay.domain.story import ActionRefused
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

PHASE = "roadmap"
DISPOSITIONS = ("ACCEPT", "ACCEPT_WITH_RESERVATIONS", "CHALLENGE", "REQUEST_INFORMATION")
DEFAULT_ROUNDS = 4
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
    return Policy(
        policy=policy,
        provider=str(said.get("provider", "codex")),
        model=str(said.get("model", "")),
        calls=calls if isinstance(calls, int) and not isinstance(calls, bool) and calls > 0 else 0,
        rounds=rounds
        if isinstance(rounds, int) and not isinstance(rounds, bool) and rounds > 0
        else DEFAULT_ROUNDS,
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
    """The unsettled exchange of another commission whose findings or requests are still
    open: what a new exchange of this feature carries on (S4-3.4)."""
    return await (
        await connection.execute(
            "SELECT * FROM exchanges e WHERE e.project_id = %s AND e.feature_id = %s "
            "AND e.state = ANY(%s) AND e.commission IS DISTINCT FROM %s AND (EXISTS "
            "(SELECT 1 FROM exchange_findings f WHERE f.exchange_id = e.exchange_id "
            "AND f.state = 'outstanding') OR EXISTS (SELECT 1 FROM exchange_requests q "
            "WHERE q.exchange_id = e.exchange_id AND q.state IN ('unanswered', 'answered'))) "
            "ORDER BY e.started_at DESC LIMIT 1 FOR UPDATE",
            (project_id, feature_id, list(_UNSETTLED), commission),
        )
    ).fetchone()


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
        "policy, provider, model, cap, allowance) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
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
        ),
    )
    # Every other unsettled exchange of the feature is over: its proposal was replaced
    # or sent back. What it left open is carried into this one, from the latest of them.
    others = await (
        await connection.execute(
            "UPDATE exchanges SET state = 'superseded' WHERE project_id = %s AND feature_id = %s "
            "AND state = ANY(%s) AND exchange_id <> %s RETURNING exchange_id",
            (project_id, feature_id, list(_UNSETTLED), exchange_id),
        )
    ).fetchall()
    if predecessor is not None:
        await _carry_on(connection, predecessor["exchange_id"], exchange_id)
    for each in others:
        await append_event(
            connection,
            project_id,
            "exchange.superseded",
            subject_id=feature_id,
            payload={"exchange_id": str(each["exchange_id"]), "by": str(exchange_id)},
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
        "asked, state, answer) SELECT gen_random_uuid(), %s, %s, coalesce(inherited_of, "
        "request_id), asked, state, answer FROM exchange_requests WHERE exchange_id = %s "
        "AND state IN ('unanswered', 'answered')",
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
    exchange = await exchange_of(connection, project_id, feature_id, commission)
    if exchange is None:
        policy = await policy_in(connection)
        predecessor = await _predecessor(connection, project_id, feature_id, commission)
        if policy.disabled and predecessor is None:
            return None
        exchange = await _start(connection, project_id, feature_id, commission, policy, predecessor)
    return await _next(connection, dict(exchange), revision, material)


async def _next(
    connection: Connection, exchange: dict[str, Any], revision: int, material: Mapping[str, Any]
) -> dict[str, Any]:
    """The next thing for an exchange whose proposal is now this material."""
    digest = digest_of(material)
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
    if exchange["policy"] != "disabled" and len(issued) < exchange["cap"]:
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
        return {"held": round_id}
    # No round left, or none to have: the gate opens, as what it is.
    return {"gate": await _review(connection, exchange, digest)}


async def _review(
    connection: Connection, exchange: Mapping[str, Any], digest: str, *, agreed: bool = False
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
            "SELECT request_id, asked, state, answer FROM exchange_requests WHERE exchange_id = %s "
            "AND state IN ('unanswered', 'answered') ORDER BY request_id",
            (exchange["exchange_id"],),
        )
    ).fetchall()]  # fmt: skip
    replied = await _ever_replied(connection, exchange)
    last = await (
        await connection.execute(
            "SELECT digest, disposition FROM exchange_rounds WHERE exchange_id = %s "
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
        "reviewer": {"provider": exchange["provider"], "model_asked_for": exchange["model"]},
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
            }
            for each in findings
            if each["state"] == "outstanding"
        ],
        "reservations": [
            {"finding": str(each["finding_id"]), "claim": each["claim"]}
            for each in findings
            if each["state"] == "reservation"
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
            }
            for each in requests
        ],
    }
    if (
        last is not None
        and last["disposition"] in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS")
        and (last["digest"] != digest)
    ):
        review["accepted_other_material"] = (
            "the counterpart's last acceptance was of other material than is shown here"
        )
    return review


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


def _reply_problem(reply: Mapping[str, Any], digest: str, outstanding: Sequence[str]) -> str | None:
    """Why a counterpart's reply cannot be read one way, or None (D-13)."""
    if reply.get("reviewed") != digest:
        return "the reply is of other material than the round it was asked for"
    disposition = reply.get("disposition")
    if disposition not in DISPOSITIONS:
        return f"the disposition is one of {', '.join(DISPOSITIONS)}"
    findings = reply.get("findings") or []
    asks = reply.get("asks") or []
    verdicts = reply.get("verdicts") or []
    if not all(
        isinstance(each, Mapping)
        and all(isinstance(each.get(key), str) and each[key].strip()
                for key in ("claim", "evidence", "resolution"))
        and isinstance(each.get("blocking"), bool)
        for each in findings
    ):  # fmt: skip
        return "each finding has a claim, evidence, a proposed resolution and whether it blocks"
    blocking = [each for each in findings if each["blocking"]]
    if disposition == "CHALLENGE" and not blocking:
        return "a challenge has a blocking finding"
    if disposition == "ACCEPT" and findings:
        return "an acceptance with findings is an acceptance with reservations"
    if disposition == "ACCEPT_WITH_RESERVATIONS" and (blocking or not findings):
        return "an acceptance with reservations has findings, and none of them blocks"
    if disposition == "REQUEST_INFORMATION" and (findings or not asks):
        return "a request for information asks something, and gives no verdict of its own"
    if not all(isinstance(each, str) and each.strip() for each in asks):
        return "what is asked is said"
    given = [str(each.get("finding")) for each in verdicts if isinstance(each, Mapping)]
    if sorted(given) != sorted(outstanding) or len(set(given)) != len(given):
        return "the reply gives exactly one verdict on each finding that was outstanding"
    if not all(each.get("verdict") in ("resolved", "stands") for each in verdicts):
        return "a verdict on a finding is resolved or stands"
    if disposition in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS") and any(
        each["verdict"] == "stands" for each in verdicts
    ):
        return "an acceptance cannot leave a blocking finding standing"
    return None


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
    problem = _reply_problem(reply, turn["digest"], outstanding)
    if problem is not None:
        raise ReplyRefused(problem)
    for each in reply.get("verdicts") or []:
        if each["verdict"] == "resolved":
            await connection.execute(
                "UPDATE exchange_findings SET state = 'resolved', resolved_in = %s "
                "WHERE finding_id = %s",
                (round_id, uuid.UUID(each["finding"])),
            )
    for each in reply.get("findings") or []:
        await connection.execute(
            "INSERT INTO exchange_findings (finding_id, exchange_id, raised_in, claim, evidence, "
            "resolution, blocking, state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (uuid.uuid7(), exchange["exchange_id"], round_id, each["claim"], each["evidence"],
             each["resolution"], each["blocking"],
             "outstanding" if each["blocking"] else "reservation"),
        )  # fmt: skip
    # Any later reply closes what it was answered and does not ask again.
    await connection.execute(
        "UPDATE exchange_requests SET state = 'closed' WHERE exchange_id = %s AND state = 'answered'",
        (exchange["exchange_id"],),
    )
    for asked in reply.get("asks") or []:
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
    return {"applied": True, "next": "gate"}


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
            "EXISTS (SELECT 1 FROM questions WHERE project_id = %s AND feature_id = %s "
            "AND state = 'open') AS questioned",
            (
                exchange["exchange_id"],
                exchange["exchange_id"],
                exchange["project_id"],
                exchange["feature_id"],
            ),
        )
    ).fetchone()
    assert row is not None
    return not (row["blocked"] or row["asked"] or row["questioned"])


def _response_problem(
    response: Mapping[str, Any], outstanding: Sequence[str], unanswered: Sequence[str]
) -> str | None:
    answers = response.get("findings") or []
    given = [str(each.get("finding")) for each in answers if isinstance(each, Mapping)]
    if sorted(given) != sorted(outstanding) or len(set(given)) != len(given):
        return "the response answers each outstanding finding once, by its identity"
    for each in answers:
        if each.get("verdict") not in ("accepted", "rebutted"):
            return "a finding is accepted or rebutted"
        if not isinstance(each.get("why"), str) or not each["why"].strip():
            return "an answer to a finding says why"
    replies = response.get("requests") or []
    answered = [str(each.get("request")) for each in replies if isinstance(each, Mapping)]
    if sorted(answered) != sorted(unanswered) or len(set(answered)) != len(answered):
        return "the response answers each request that is unanswered, once"
    if not all(isinstance(each.get("answer"), str) and each["answer"].strip() for each in replies):
        return "an answer to a request says something"
    return None


async def record_response(
    connection: Connection, round_id: uuid.UUID, response: Mapping[str, Any]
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
    problem = _response_problem(response, outstanding, unanswered)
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


async def unavailable(connection: Connection, exchange_id: uuid.UUID) -> dict[str, Any]:
    """The counterpart cannot be had for this exchange. Required: it waits, with an item
    of its own (step 3). Best effort: its gate opens, as not agreed if anything is
    outstanding or anything was ever said, and as not reviewed if nothing was (S4-1.1)."""
    exchange = await (
        await connection.execute(
            "SELECT * FROM exchanges WHERE exchange_id = %s FOR UPDATE", (exchange_id,)
        )
    ).fetchone()
    assert exchange is not None
    if exchange["state"] != "open":
        return {"next": "nothing"}
    await connection.execute(
        "UPDATE exchange_rounds SET state = 'abandoned' WHERE exchange_id = %s AND state = 'owed'",
        (exchange_id,),
    )
    if exchange["policy"] == "required":
        await connection.execute(
            "UPDATE exchanges SET state = 'waiting' WHERE exchange_id = %s", (exchange_id,)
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
