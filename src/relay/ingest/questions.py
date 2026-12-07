"""Questions for the Product Owner, and their decisions (slice I-6).

A question is asked only of something recorded that is unresolved: a part of a behaviour
where a document says otherwise than what is inferred; a claim that is disputed, or
asserted unknown; or a reviewer's challenge or request that was escalated. One question
a subject.

A decision is the Product Owner's answer: text, or that it is deferred, unknown or not
applicable. It is kept apart from claims and their evidence, cites nothing, and changes
no claim: a statement of intent is not evidence of what the code does. For a part of a
behaviour it may name which of the claims in conflict states the intended rule."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest.runs import Refused
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

KINDS = ("answered", "deferred", "unknown", "not_applicable")
LONGEST = 4000
# By rule: an escalation first, then a conflict under a behaviour, a disputed claim, and
# a claim asserted unknown.
ESCALATED, CONFLICT, DISPUTED, UNKNOWN = 1, 2, 3, 4
NOT_EVIDENCE = (
    "This is not evidence of what the code does. It changes no claim, cites nothing, and "
    "is kept apart from claims and their evidence."
)


def part_key(behaviour: Any, kind: str, position: int) -> str:
    return f"part:{behaviour}:{kind}:{position}"


async def read(connection: Connection, run: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    """A run's questions and every decision of them, in this transaction."""

    async def rows(query: str) -> list[dict[str, Any]]:
        return [dict(each) for each in await (await connection.execute(query, (run,))).fetchall()]

    return {
        "questions": await rows(
            "SELECT * FROM ingest_questions WHERE run_id = %s ORDER BY priority, asked_at, question_id"
        ),
        "decisions": await rows(
            "SELECT d.* FROM ingest_decisions d JOIN ingest_questions q USING (question_id) "
            "WHERE q.run_id = %s ORDER BY d.question_id, d.revision"
        ),
    }


def in_force(found: dict[str, Any], question: Any) -> dict[str, Any] | None:
    """The decision in force for a question: its latest."""
    mine = [each for each in found["decisions"] if each["question_id"] == question]
    return mine[-1] if mine else None


def as_shown(decision: dict[str, Any] | None) -> str:
    """What an answer is held to: the revision of the decision in force when it was
    shown. Two corrections prepared from one view: the second is stale (I-6.7)."""
    return "no decision" if decision is None else f"decision revision {decision['revision']}"


def shown(found: dict[str, Any]) -> list[dict[str, Any]]:
    """Each question as it is shown, with the decision in force and every earlier one."""
    said = []
    for question in found["questions"]:
        mine = [
            each for each in found["decisions"] if each["question_id"] == question["question_id"]
        ]
        latest = mine[-1] if mine else None
        said.append(
            {
                "question": str(question["question_id"]),
                "about": question["subject_kind"],
                "subject": question["subject"],
                "prompt": question["prompt"],
                "why_it_cannot_be_established": question["reason"],
                "without_an_answer": question["consequence"],
                "holds_up": question["scopes"],
                "priority": question["priority"],
                "asked_by": question["asked_by"],
                # Reopened by a refresh, until it is answered again in this run: the
                # decision it had is kept, and shown, and does not close it (I-8-R3.4).
                "state": "reopened"
                if _still_reopened(question.get("reopened"), latest)
                else "open"
                if latest is None
                else latest["kind"],
                "reopened": question.get("reopened"),
                "decision": None if latest is None else _decision(latest),
                "earlier_decisions": [_decision(each) for each in mine[:-1]],
                "held_to": as_shown(latest),
            }
        )
    return said


def _still_reopened(marker: dict[str, Any] | None, latest: dict[str, Any] | None) -> bool:
    """Reopened until it is answered again: the decision it had is carried, or is the
    one in force when it was reopened. One made after it closes it (I-8-B3.9)."""
    if not marker:
        return False
    if latest is None or latest.get("carried_from"):
        return True
    return "after" in marker and marker["after"] == str(latest["decision_id"])


def _decision(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision": str(row["decision_id"]),
        "revision": row["revision"],
        "kind": row["kind"],
        "text": row["text"],
        "intended_claim": None if row["intended_claim"] is None else str(row["intended_claim"]),
        # The one effect that lets a failing baseline stand: said explicitly, or not at all.
        "accepts_limitation": bool(row.get("accepts_limitation")),
        "by": row["decided_by"],
        "at": row["decided_at"].isoformat(),
    }


async def _make(
    connection: Connection, found: dict[str, Any], *, kind: str, key: str, subject: dict[str, Any],
    prompt: str, reason: str, consequence: str, scopes: list[str], priority: int, by: str,
) -> tuple[dict[str, Any], bool]:  # fmt: skip
    """Make a question, once a subject: the same subject is the same question, whatever
    its prompt says now. The row, and whether it is new."""
    before = await (
        await connection.execute(
            "SELECT * FROM ingest_questions WHERE run_id = %s AND subject_key = %s",
            (found["run_id"], key),
        )
    ).fetchone()
    if before is not None:
        return dict(before), False
    row = await (
        await connection.execute(
            "INSERT INTO ingest_questions (question_id, run_id, project_id, subject_kind, "
            "subject_key, subject, prompt, reason, consequence, scopes, priority, asked_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (uuid.uuid7(), found["run_id"], found["project_id"], kind, key, Jsonb(subject),
             prompt, reason, consequence, Jsonb(scopes), priority, by),
        )
    ).fetchone()  # fmt: skip
    assert row is not None
    await append_event(
        connection, found["project_id"], "ingest.question.asked",
        subject_id=str(row["question_id"]),
        payload={"question": str(row["question_id"]), "run": str(found["run_id"]),
                 "about": kind, "subject": subject, "by": by},
    )  # fmt: skip
    return dict(row), True


async def derive(
    connection: Connection, found: dict[str, Any], behaviours_shown: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], bool]]:
    """Make the questions that follow by rule from what is recorded and do not exist
    yet: one for each part of a behaviour where a document says otherwise than what is
    inferred. One a part, whatever number of claims under it conflict (I-6-R2.7)."""
    made = []
    for behaviour in behaviours_shown:
        for part in behaviour["parts"]:
            if not part["a_document_says_otherwise"]:
                continue
            choices = list(
                dict.fromkeys(
                    claim
                    for each in part["a_document_says_otherwise"]
                    for claim in (each["inferred"]["claim"], each["document"]["claim"])
                )
            )
            where = f"{behaviour['capability']}, {behaviour['component']}"
            made.append(
                await _make(
                    connection, found, kind="part",
                    key=part_key(behaviour["behaviour"], part["kind"], part["position"]),
                    subject={"behaviour": behaviour["behaviour"], "kind": part["kind"],
                             "position": part["position"], "claims": choices},
                    prompt=f"Which rule is intended for {where}: {part['text']}",
                    reason="the code is inferred to do one thing and a document says another, "
                           "and nothing recorded says which is meant",
                    consequence="what is intended for this part stays not said, and the "
                                "difference between the code and the document stays unexplained",
                    scopes=[behaviour["component"]], priority=CONFLICT, by="relay",
                )
            )  # fmt: skip
    return made


async def ask(
    connection: Connection, found: dict[str, Any], claims_shown: list[dict[str, Any]],
    claim: str, text: str, by: str,
) -> tuple[dict[str, Any], bool]:  # fmt: skip
    """An operator's question about a claim. Taken only of a claim that is disputed, or
    asserted unknown: of anything else there is nothing recorded that it would settle."""
    try:
        identity = str(uuid.UUID(claim))
    except ValueError:
        raise Refused(f"there is no claim {claim}") from None
    about = next((each for each in claims_shown if each["claim"] == identity), None)
    if about is None:
        raise Refused(f"this run has no claim {claim}")
    text = " ".join(text.split())
    if not text or len(text) > LONGEST:
        raise Refused(f"a question is text, of at most {LONGEST} characters")
    if not (about["disputed"] or about["asserted_status"] == "unknown"):
        raise Refused(
            f"claim {identity} is neither disputed nor asserted unknown: there is nothing "
            "recorded that a question about it would settle"
        )
    return await _make(
        connection, found, kind="claim", key=f"claim:{identity}",
        subject={"claim": identity}, prompt=text,
        reason="the claim is disputed by something recorded" if about["disputed"]
        else "its author asserted that it is not known",
        consequence="the claim stays as it is: " + ("disputed" if about["disputed"] else "unknown"),
        scopes=[about["scope"]], priority=DISPUTED if about["disputed"] else UNKNOWN, by=by,
    )  # fmt: skip


async def answer(
    connection: Connection, found: dict[str, Any], question: str, *, kind: str,
    text: str | None, intended: str | None, held_to: str, by: str,
    accepts_limitation: bool = False,
) -> dict[str, Any] | None:  # fmt: skip
    """Record a decision, as a new revision, and a claims revision for what readers now
    see. None where the decision in force is not the one the answer was shown against:
    nothing changed. Raises where the answer is not one that can be given."""
    from relay.ingest import claims  # it imports this module

    try:
        identity = uuid.UUID(question)
    except ValueError:
        raise Refused(f"there is no question {question}") from None
    row = await (
        await connection.execute(
            "SELECT * FROM ingest_questions WHERE question_id = %s AND run_id = %s FOR UPDATE",
            (identity, found["run_id"]),
        )
    ).fetchone()
    if row is None:
        raise Refused(f"this run has no question {question}")
    if kind not in KINDS:
        raise Refused(f"an answer is one of: {', '.join(KINDS)}")
    # As it was written: what is known to be secret in it is matched as it is, wherever
    # the text is later sent (I-6-B2.2).
    text = (text or "").strip() or None
    if accepts_limitation and (row["subject_kind"] != "baseline" or kind != "answered"):
        raise Refused(
            "--accept-limitation accepts a failing baseline as a known limitation: it is "
            "for a question about a baseline"
        )
    if kind == "answered" and text is None and intended is None and not accepts_limitation:
        raise Refused("an answer says something: --text, or for a conflict --intended")
    if text is not None and (len(text) > LONGEST or not claims._can_store(text)):
        raise Refused(f"an answer's text is at most {LONGEST} characters that can be stored")
    chosen = None
    if intended is not None:
        if row["subject_kind"] not in ("part", "contest") or kind != "answered":
            raise Refused(
                "--intended names the claim that states the intended rule: it is for an "
                "answer to a question about a part of a behaviour, or that chooses between "
                "two replies of a refresh"
            )
        try:
            chosen = uuid.UUID(intended)
        except ValueError:
            chosen = None
        if chosen is None or str(chosen) not in row["subject"]["claims"]:
            raise Refused(
                f"{intended} is not one of the claims this question is between: "
                + ", ".join(row["subject"]["claims"])
            )
    latest = in_force(found, identity)
    if as_shown(latest) != held_to:
        return None
    made = await (
        await connection.execute(
            "INSERT INTO ingest_decisions (decision_id, question_id, revision, kind, text, "
            "intended_claim, affected, decided_by, accepts_limitation) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (uuid.uuid7(), identity, (latest["revision"] if latest else 0) + 1, kind, text,
             chosen, Jsonb(row["subject"].get("claims") or
                           ([row["subject"]["claim"]] if "claim" in row["subject"] else [])), by,
             accepts_limitation),
        )
    ).fetchone()  # fmt: skip
    assert made is not None
    await append_event(
        connection, found["project_id"], "ingest.question.decided", subject_id=str(identity),
        payload={"question": str(identity), "decision": str(made["decision_id"]),
                 "revision": made["revision"], "kind": kind, "by": by,
                 "intended_claim": None if chosen is None else str(chosen)},
    )  # fmt: skip
    if row["subject_kind"] in ("challenge", "request"):
        # An escalation's item says what the decision in force says: answered, or still
        # escalated where the answer is that it is deferred, unknown or does not apply.
        # It is never a reviewer's acceptance (I-6-R2.6, I-6-B1.10).
        await connection.execute(
            "UPDATE ingest_review_items SET state = %s WHERE question_id = %s "
            "AND state IN ('escalated', 'answered by the Product Owner')",
            ("answered by the Product Owner" if kind == "answered" else "escalated", identity),
        )
    # What readers see has changed: versioned here, in the deciding transaction (I-6.8).
    await claims._revise(
        connection, found["run_id"], found["claims_revision"] + 1, "decision", None,
        made["decided_at"],
    )  # fmt: skip
    return dict(made)


def section(found: dict[str, Any]) -> list[str]:
    """The questions of a run for `claims.md`. Nothing where it has none."""
    from relay.ingest.claims import _plain

    everything = shown(found)
    if not everything:
        return []
    said = [
        "## Questions for the Product Owner",
        "",
        "An answer is the Product Owner's decision. " + NOT_EVIDENCE,
        "",
    ]
    for each in everything:
        said.append(f"- Question `{each['question']}` ({each['state']}): {_plain(each['prompt'])}")
        said.append(f"  - Why it is asked: {_plain(each['why_it_cannot_be_established'])}")
        decision = each["decision"]
        if decision is None:
            said.append(f"  - Without an answer: {_plain(each['without_an_answer'])}")
        else:
            said.append(
                f"  - Decision `{decision['decision']}`, revision {decision['revision']}, by "
                f"{_plain(decision['by'])}: {decision['kind'].replace('_', ' ')}"
                + (f". {_plain(decision['text'])}" if decision["text"] else "")
                + (f" Intended: claim `{decision['intended_claim']}`"
                   if decision["intended_claim"] else "")
            )  # fmt: skip
        for earlier in each["earlier_decisions"]:
            said.append(
                f"  - Earlier, revision {earlier['revision']}: {earlier['kind'].replace('_', ' ')}"
                + (f", intended claim `{earlier['intended_claim']}`"
                   if earlier["intended_claim"] else "")
            )  # fmt: skip
    said.append("")
    return said
