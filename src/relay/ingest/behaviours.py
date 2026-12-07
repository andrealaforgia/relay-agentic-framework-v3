"""Behaviours (slice I-4): something the system does that can be seen from outside it,
written in parts, each resting on claims.

How a part is known is derived, never asserted, and the citation earns it, whatever its
author said. Of the brief's four dimensions this slice gives one, `inferred`: nothing is
run until slice I-5, so nothing is observed; a document saying something does not make
it intended, which waits for the Product Owner's word in slice I-6; and a desired future
is not taken. Wherever a dimension is shown, so is that nothing was run."""

from __future__ import annotations

import posixpath
import uuid
from dataclasses import dataclass, field
from typing import Any

from relay.ingest import inventory, questions
from relay.persistence.database import Connection

SCHEMA = "relay.ingest.proposal/2"
PARTS = (
    ("stimulus", "stimulus"),
    ("preconditions", "precondition"),
    ("outcomes", "outcome"),
    ("failure_modes", "failure_mode"),
)
FIELDS = frozenset({"key", "capability", "component", "stimulus", "preconditions", "outcomes",
                    "failure_modes"})  # fmt: skip
MOST = 200
MOST_PARTS = 20
MOST_REFERENCES = 20
LONGEST = 2000
# What a citation must be into for a part to be inferred, and for a document to say it.
STATIC = ("source", "test")
DOCUMENT = "documentation"

INFERRED, DOCUMENTED, UNQUALIFIED, NOTHING = (
    "inferred",
    "a document says",
    "recorded, with no qualifying source or test citation",
    "nothing recorded under it",
)
NOTHING_RAN = "Nothing was run: nothing here was observed."


class Whole(Exception):
    """The document cannot be judged at all: said before any write."""


@dataclass
class Judged:
    key: str
    position: int
    capability: str = ""
    component: str | None = None
    # Each: (kind, position, text, the claims it rests on).
    parts: list[tuple[str, int, str, list[uuid.UUID]]] = field(default_factory=list)
    refused: tuple[str, str] | None = None
    dropped: list[str] = field(default_factory=list)


def check_shape(said: dict[str, Any], can_store: Any) -> None:
    """What makes a document with behaviours no document at all (I-4-R2.6)."""
    behaviours = said.get("behaviours", [])
    if not isinstance(behaviours, list) or not all(isinstance(each, dict) for each in behaviours):
        raise Whole('"behaviours" is a list of behaviours')
    if len(behaviours) > MOST:
        raise Whole(f"a proposal has at most {MOST} behaviours, and this has {len(behaviours)}")
    keys = [each.get("key") for each in behaviours]
    if not all(isinstance(each, str) and each and len(each) <= 100 for each in keys):
        raise Whole('every behaviour has a "key", a short text')
    if not can_store(keys):
        raise Whole("a behaviour's key holds a character that cannot be stored")
    if len(set(keys)) != len(keys):
        twice = sorted({each for each in keys if keys.count(each) > 1})
        raise Whole(
            f"a behaviour's key is used once in a proposal, and these are not: {', '.join(twice)}"
        )


def judge(
    said: dict[str, Any],
    recorded: dict[str, uuid.UUID],
    of_the_proposal: set[str],
    known: set[str],
    scopes: tuple[str, ...],
    asked: tuple[str, ...],
    can_store: Any,
    already: Any = None,
    gaps: bool = False,
) -> list[Judged]:
    """Each behaviour of a document, judged on its own after its claims: `recorded` is
    the claims of this proposal that were recorded, by key; `of_the_proposal`, every key
    it had; `known`, the identities of the run's recorded claims."""
    judged = []
    for position, given in enumerate(said.get("behaviours", [])):
        behaviour = Judged(given["key"], position)
        judged.append(behaviour)
        # The component it is accounted under is settled first, and by nothing else:
        # whichever refusal is then reported, a path that can be no component is none
        # (I-4-B1.7).
        component = given.get("component")
        usable = (
            isinstance(component, str)
            and bool(component)
            and can_store(component)
            and not component.startswith("/")
            and ".." not in component.split("/")
        )
        if usable:
            component = behaviour.component = posixpath.normpath(component)
        if already and behaviour.key in already:
            # Decided before the proposal was made: one that could not be kept as it
            # was said (I-4-B1.8).
            behaviour.refused = already[behaviour.key]
            continue
        if not can_store(given):
            behaviour.refused = ("text", "it holds a character that cannot be stored")
            continue
        if unknown := sorted(set(given) - FIELDS):
            behaviour.refused = (
                "fields",
                (
                    f"a behaviour has no {', '.join(repr(each) for each in unknown)}: how a "
                    "behaviour is known is Relay's to derive, and is not said in a proposal"
                ),
            )
            continue
        capability = given.get("capability")
        if not isinstance(capability, str) or not capability.strip() or len(capability) > 200:
            behaviour.refused = ("capability", '"capability" is a short text')
            continue
        behaviour.capability = " ".join(capability.split())
        if not usable:
            behaviour.refused = ("component", '"component" is a path of the checkout, or "."')
            continue
        if component == "." and gaps and not scopes:
            # The rule a claim of the whole checkout is held to (I-4-B2.5).
            behaviour.refused = (
                "component",
                (
                    "this run does not cover the whole checkout (the checkout, with parts not "
                    'listed), so no behaviour of component "." is taken from it'
                ),
            )
            continue
        for within, whose in ((scopes, "the run's"), (asked, "what this call was asked")):
            if within and (component == "." or not inventory._selects(within, component)):
                behaviour.refused = (
                    "component",
                    f"the component {component} is outside {whose} ({', '.join(within)})",
                )
                break
        if behaviour.refused is not None:
            continue
        problem = _parts_of(given, behaviour, recorded, of_the_proposal, known)
        if problem is not None:
            behaviour.refused = problem
            continue
        if not any(
            claims for kind, _, _, claims in behaviour.parts if kind in ("outcome", "failure_mode")
        ):
            lost = "; ".join(behaviour.dropped) or "none of them names a claim"
            behaviour.refused = (
                "rests_on",
                f"no outcome or failure mode of it rests on a recorded claim: {lost}",
            )
    return judged


def _parts_of(
    given: dict[str, Any], behaviour: Judged, recorded: dict[str, uuid.UUID],
    of_the_proposal: set[str], known: set[str],
) -> tuple[str, str] | None:  # fmt: skip
    """A behaviour's parts, in the order written, each with the claims it still rests
    on. A reference to a claim that was refused, or is not there, is dropped and the
    part kept, and which part lost which reference is noted (I-4-R2.6)."""
    for name, kind in PARTS:
        written = given.get(name)
        if kind == "stimulus":
            if written is None:
                return "parts", 'a behaviour has a "stimulus"'
            written = [written]
        elif written is None:
            written = []
        if not isinstance(written, list) or len(written) > MOST_PARTS:
            return "parts", f'"{name}" is a list of at most {MOST_PARTS} parts'
        for position, part in enumerate(written):
            if not isinstance(part, dict) or set(part) - {"text", "rests_on"}:
                return "parts", f'a part of "{name}" has "text" and "rests_on", and nothing else'
            text = part.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > LONGEST:
                return "parts", f'a part of "{name}" has "text" of at most {LONGEST} characters'
            references = part.get("rests_on", [])
            if not isinstance(references, list) or len(references) > MOST_REFERENCES:
                return "rests_on", f'"rests_on" is a list of at most {MOST_REFERENCES} references'
            claims: list[uuid.UUID] = []
            for reference in references:
                by_key = reference.get("key") if isinstance(reference, dict) else None
                by_claim = reference.get("claim") if isinstance(reference, dict) else None
                if (
                    not isinstance(reference, dict)
                    # One member, exactly: a second, whatever it holds, is another
                    # thing than what was asked for (I-4-B1.7).
                    or set(reference) not in ({"key"}, {"claim"})
                    or not isinstance(by_key if "key" in reference else by_claim, str)
                ):
                    return (
                        "rests_on",
                        (
                            'a reference is {"key": …}, to a claim of this proposal, or '
                            '{"claim": …}, to a claim of this run: one of them'
                        ),
                    )
                where = f"{kind} {position + 1}"
                if by_key is not None:
                    if by_key in recorded:
                        claims.append(recorded[by_key])
                    elif by_key in of_the_proposal:
                        behaviour.dropped.append(f"{where} lost {by_key}: that claim was refused")
                    else:
                        behaviour.dropped.append(f"{where} lost {by_key}: not in this proposal")
                    continue
                try:
                    identity = uuid.UUID(by_claim)
                except ValueError, TypeError:
                    identity = None
                if identity is not None and str(identity) in known:
                    claims.append(identity)
                else:
                    behaviour.dropped.append(f"{where} lost {by_claim}: no such claim in this run")
            behaviour.parts.append(
                (kind, position, " ".join(text.split()), list(dict.fromkeys(claims)))
            )
    return None


async def record(
    connection: Connection, run: uuid.UUID, proposal: uuid.UUID, judged: list[Judged],
    made: dict[str, uuid.UUID],
) -> None:  # fmt: skip
    """Write down each behaviour that was not refused, under the identity it was given,
    with its parts and what each rests on; and each refusal."""
    for behaviour in judged:
        if behaviour.refused is not None:
            await connection.execute(
                "INSERT INTO ingest_behaviour_refusals (proposal_id, key, position, component, "
                "failed, reason) VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    proposal,
                    behaviour.key,
                    behaviour.position,
                    behaviour.component,
                    *behaviour.refused,
                ),
            )
            continue
        identity = made[behaviour.key]
        await connection.execute(
            "INSERT INTO ingest_behaviours (behaviour_id, run_id, proposal_id, position, key, "
            "capability, component) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (identity, run, proposal, behaviour.position, behaviour.key, behaviour.capability,
             behaviour.component),
        )  # fmt: skip
        for kind, position, text, claims in behaviour.parts:
            await connection.execute(
                "INSERT INTO ingest_behaviour_parts (behaviour_id, kind, position, text) "
                "VALUES (%s, %s, %s, %s)",
                (identity, kind, position, text),
            )
            for claim in claims:
                await connection.execute(
                    "INSERT INTO ingest_behaviour_part_claims (behaviour_id, kind, position, "
                    "claim_id) VALUES (%s, %s, %s, %s)",
                    (identity, kind, position, claim),
                )


def receipt_of(judged: list[Judged], made: dict[str, uuid.UUID]) -> dict[str, Any]:
    return {
        "recorded": [
            {"key": each.key, "behaviour": str(made[each.key]), "dropped_references": each.dropped}
            for each in sorted(judged, key=lambda each: each.key)
            if each.refused is None
        ],
        "refused": [
            {
                "key": each.key,
                "check": each.refused[0],
                "reason": each.refused[1],
                "dropped_references": each.dropped,
            }
            for each in sorted(judged, key=lambda each: each.key)
            if each.refused is not None
        ],
    }


async def read(connection: Connection, run: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    """A run's behaviours as recorded, in this transaction."""

    async def rows(query: str) -> list[dict[str, Any]]:
        return [dict(each) for each in await (await connection.execute(query, (run,))).fetchall()]

    return {
        "behaviours": await rows(
            # A carried behaviour's author is its own origin (I-8-R1.3).
            "SELECT b.*, p.revision AS proposal_revision, p.handed_in_by, "
            "coalesce(b.origin_call, p.origin_call) AS origin_call "
            "FROM ingest_behaviours b JOIN ingest_proposals p USING (proposal_id) "
            "WHERE b.run_id = %s ORDER BY p.revision, b.position"
        ),
        "behaviour_parts": await rows(
            "SELECT t.* FROM ingest_behaviour_parts t JOIN ingest_behaviours b USING (behaviour_id) "
            "WHERE b.run_id = %s ORDER BY t.behaviour_id, array_position(ARRAY['stimulus', "
            "'precondition', 'outcome', 'failure_mode'], t.kind), t.position"
        ),
        "behaviour_claims": await rows(
            "SELECT l.* FROM ingest_behaviour_part_claims l JOIN ingest_behaviours b "
            "USING (behaviour_id) WHERE b.run_id = %s ORDER BY l.behaviour_id, l.kind, "
            "l.position, l.claim_id"
        ),
        "behaviour_refusals": await rows(
            "SELECT f.*, p.revision, p.origin_call FROM ingest_behaviour_refusals f "
            "JOIN ingest_proposals p USING (proposal_id) WHERE p.run_id = %s "
            "ORDER BY p.revision, f.position"
        ),
    }


def _earned(claim: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The citations by which a claim earns `inferred`, and those by which a document
    says it: a checked citation that supports it, into source or a test, or into
    documentation. What its author asserted earns nothing either way (I-4.2). A stale
    claim earns nothing, whatever its own citations say: it went stale through what it
    rests on (I-8-B3.7)."""
    if claim.get("lifecycle") == "stale" or claim.get("rejected"):
        return [], []
    supports = [
        each for each in claim["citations"]
        if each["relationship"] == "supports" and not each.get("stale")
    ]  # fmt: skip
    return (
        [each["citation"] for each in supports if each["file_kind"] in STATIC],
        [each["citation"] for each in supports if each["file_kind"] == DOCUMENT],
    )


def shown(found: dict[str, Any], claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each behaviour as it is shown: its parts, each with what stands under it and what
    earned that; every contradiction that touches a claim it rests on, as the thing that
    was recorded; and that nothing was run. `claims` is the run's claims as shown."""
    by_claim = {each["claim"]: each for each in claims}
    contradicts = [
        (str(each["source_claim"]), str(each["target_claim"]))
        for each in found["relations"]
        if each["type"] == "contradicts"
    ]
    said = []
    for behaviour in found["behaviours"]:
        identity = behaviour["behaviour_id"]
        parts = []
        for part in (each for each in found["behaviour_parts"] if each["behaviour_id"] == identity):
            under = [
                by_claim[str(each["claim_id"])]
                for each in found["behaviour_claims"]
                if (each["behaviour_id"], each["kind"], each["position"])
                == (identity, part["kind"], part["position"])
                and str(each["claim_id"]) in by_claim
            ]
            made = _part(part, under, by_claim, contradicts)
            # Changed by a refresh's reanalysis: a reviewer judged the claims it rests on,
            # never the change to the part (I-8-R3.6).
            key = f"{identity}:{part['kind']}:{made['position']}"
            changed = [
                each for each in found.get("resolutions", [])
                if each["kind"] == "part" and each["subject_key"] == key and each["state"] == "applied"
            ]  # fmt: skip
            if changed:
                made["resolution"] = {
                    "resolution": str(changed[-1]["resolution_id"]),
                    "action": changed[-1]["action"], "call": str(changed[-1]["call_id"]),
                    "before": changed[-1]["before"],
                    "reviewed": "unreviewed: a reviewer judged the claims it rests on, not the change to the part",
                }  # fmt: skip
            elif part.get("resolution"):
                # Made by an earlier refresh, and carried with the snapshot it was made at.
                made["resolution"] = part["resolution"]
            made["intent"] = _intent(found, str(identity), made, by_claim)
            # From the conflicting pair and the owner's choice: the rule that is meant is
            # one a claim inferred from the code contradicts; or it is no claim the part
            # is inferred from at all. A claim that is both a document's and cites a test
            # can be the rule that another inferring claim contradicts (I-6-B1.11).
            chosen = made["intent"]["claim"] if made["intent"] else None
            made["differs_from_a_confirmed_rule"] = bool(
                chosen
                and (
                    any(
                        pair["document"]["claim"] == chosen
                        for pair in made["a_document_says_otherwise"]
                    )
                    or (
                        made["earned_by"]
                        and chosen not in [each["claim"] for each in made["earned_by"]]
                    )
                )
            )
            parts.append(made)
        counts = {state: sum(each["state"] == state for each in parts) for state in
                  (INFERRED, DOCUMENTED, UNQUALIFIED, NOTHING)}  # fmt: skip
        said.append(
            {
                "behaviour": str(identity),
                "key": behaviour["key"],
                "proposal": str(behaviour["proposal_id"]),
                "from": behaviour["handed_in_by"],
                "call": None if behaviour["origin_call"] is None else str(behaviour["origin_call"]),
                "capability": behaviour["capability"],
                "component": behaviour["component"],
                "parts": parts,
                "parts_by_state": counts,
                # The brief's four dimensions, as far as this slice can say any of them.
                "observed": False,
                "inferred": "in full"
                if counts[INFERRED] == len(parts)
                else "in part"
                if counts[INFERRED]
                else "no",
                # Unset until the Product Owner has decided of a part which claim states the
                # rule that is meant (I-6). A document saying something decides nothing.
                "intended": (
                    f"decided for {decided} of {len(parts)} part(s)"
                    if (
                        decided := sum(
                            bool(each["intent"] and each["intent"]["claim"]) for each in parts
                        )
                    )
                    else None
                ),
                "for_investigation": any(each["differs_from_a_confirmed_rule"] for each in parts),
                "desired": None,
                "nothing_was_run": True,
                "disputed": any(each["contradictions"] for each in parts),
                "conflict": any(each["conflict"] for each in parts),
            }
        )
    return said


def _intent(
    found: dict[str, Any], behaviour: str, part: dict[str, Any], by_claim: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """What the Product Owner has decided of a part, if anything: the decision in force
    for the part's one question, and what earlier ones said. Intent is decided of a
    part, once: two decisions cannot give it two rules (I-6-R2.7)."""
    key = questions.part_key(behaviour, part["kind"], part["position"])
    question = next(
        (each for each in found.get("questions", []) if each["subject_key"] == key), None
    )
    if question is None:
        return None
    mine = [each for each in found["decisions"] if each["question_id"] == question["question_id"]]
    if not mine:
        return None
    latest = mine[-1]
    claim = None if latest["intended_claim"] is None else str(latest["intended_claim"])
    return {
        "question": str(question["question_id"]),
        "decision": str(latest["decision_id"]),
        "revision": latest["revision"],
        "kind": latest["kind"],
        "by": latest["decided_by"],
        "text": latest["text"],
        "claim": claim,
        "statement": by_claim[claim]["statement"] if claim in by_claim else None,
        "earlier": [
            {"revision": each["revision"], "kind": each["kind"],
             "claim": None if each["intended_claim"] is None else str(each["intended_claim"])}
            for each in mine[:-1]
        ],
    }  # fmt: skip


def _part(
    part: dict[str, Any], under: list[dict[str, Any]], by_claim: dict[str, dict[str, Any]],
    contradicts: list[tuple[str, str]],
) -> dict[str, Any]:  # fmt: skip
    earned = {each["claim"]: _earned(each) for each in under}
    # Each derived on its own: a claim may cite a test and a document, and is then both
    # (I-4-B1.1). The part is still counted once, by the first state that holds.
    inferring = [each for each in under if earned[each["claim"]][0]]
    documents = [each for each in under if earned[each["claim"]][1]]
    state = (
        INFERRED if inferring else DOCUMENTED if documents else UNQUALIFIED if under else NOTHING
    )
    here = {each["claim"] for each in under}
    contradictions: list[dict[str, Any]] = []
    for source, target in contradicts:
        if source in here or target in here:
            contradictions.append(
                {
                    "form": "a relation between two claims, as its proposer reported it",
                    "claims": [
                        _brief(by_claim[each]) for each in (source, target) if each in by_claim
                    ],
                    "within_this_part": source in here and target in here,
                }
            )
    for claim in under:
        for cited in claim["citations"]:
            if cited["relationship"] == "contradicts":
                contradictions.append(
                    {
                        "form": "a citation that contradicts a claim, as its proposer reported it",
                        "claim": _brief(claim),
                        "citation": cited["citation"],
                    }
                )
    # The narrow case: under this one part, what the code is inferred to do against
    # what a document says, each related to the other.
    against = [
        (each, other)
        for each in inferring
        for other in documents
        if each is not other
        and (
            (each["claim"], other["claim"]) in contradicts
            or (other["claim"], each["claim"]) in contradicts
        )
    ]
    return {
        "kind": part["kind"],
        "position": part["position"] + 1,
        "text": part["text"],
        "state": state,
        "earned_by": [
            {"claim": each["claim"], "citations": earned[each["claim"]][0]} for each in inferring
        ],
        # A document's word is shown as agreeing only where nothing recorded disputes it.
        "a_document_says": [
            {
                "claim": each["claim"],
                "statement": each["statement"],
                "citations": earned[each["claim"]][1],
            }
            for each in documents
            if not any(each is other for _, other in against)
        ],
        "a_document_says_otherwise": [
            {
                "inferred": {**_brief(each), "citations": earned[each["claim"]][0]},
                "document": {**_brief(other), "citations": earned[other["claim"]][1]},
            }
            for each, other in against
        ],
        "claims": [
            {
                **_brief(each),
                "asserted_status": each["asserted_status"],
                "basis": each["basis"],
                "asserted_by": each["asserted_by"],
            }
            for each in under
        ],
        "contradictions": contradictions,
        "conflict": bool(against),
    }


def _brief(claim: dict[str, Any]) -> dict[str, Any]:
    return {
        "claim": claim["claim"],
        "statement": claim["statement"],
        "citations": [each["citation"] for each in claim["citations"]],
    }


def _one_line(text: str) -> str:
    return " ".join("".join(each if each.isprintable() else " " for each in text).split())


def _under(part: dict[str, Any], strong: bool = False) -> list[str]:
    """What stands under a part, a line each, for a person: every claim with what its
    author asserted, what earned the part's state, what a document says, and each
    contradiction with both of its ends (I-4-B1.5)."""

    def cites(citations: list[str]) -> str:
        # As the citation formatter wrote them, which already escapes what could affect
        # a terminal: two paths that differ by a space stay two (I-4-B2.3).
        return ", ".join(citations) or "nothing"

    said = []
    for claim in part["claims"]:
        basis = f", basis {claim['basis']}" if claim["basis"] else ""
        said.append(
            f"claim {claim['claim']} (asserted {claim['asserted_status']}{basis}): "
            f"{_one_line(claim['statement'])} Cites {cites(claim['citations'])}"
        )
    for earned in part["earned_by"]:
        said.append(f"inferred by claim {earned['claim']}, for citing {cites(earned['citations'])}")
    for document in part["a_document_says"]:
        said.append(
            f"a document says: {_one_line(document['statement'])} (claim {document['claim']}, "
            f"{cites(document['citations'])})"
        )
    for otherwise in part["a_document_says_otherwise"]:
        said.append(
            # Emphasis is put on the label where the label is made, and nowhere else: a
            # citation that holds these words passes unchanged (I-4-B3.3).
            ("**a document says otherwise.**" if strong else "a document says otherwise.")
            + " Inferred: "
            f"{_one_line(otherwise['inferred']['statement'])} (claim "
            f"{otherwise['inferred']['claim']}, {cites(otherwise['inferred']['citations'])}). "
            f"The document: {_one_line(otherwise['document']['statement'])} (claim "
            f"{otherwise['document']['claim']}, {cites(otherwise['document']['citations'])}). "
            "Reported by their proposer; Relay checked that the cited lines exist"
        )
    intent = part.get("intent")
    if intent is not None:
        whose = f"by decision {intent['revision']} of the Product Owner ({_one_line(intent['by'])})"
        if intent["claim"]:
            said.append(
                f"intended, {whose}: {_one_line(intent['statement'] or '')} (claim "
                f"{intent['claim']}). A decision is not evidence of what the code does"
            )
        else:
            said.append(
                f"intended is {intent['kind'].replace('_', ' ')}, {whose}"
                + (f": {_one_line(intent['text'])}" if intent["text"] else "")
            )
        for earlier in intent["earlier"]:
            said.append(
                f"an earlier decision, revision {earlier['revision']}, was "
                f"{earlier['kind'].replace('_', ' ')}"
                + (f" and named claim {earlier['claim']}" if earlier["claim"] else "")
            )
    if part.get("differs_from_a_confirmed_rule"):
        said.append(
            ("**for investigation.**" if strong else "for investigation.")
            + " The implementation differs from a rule the Product Owner confirmed. Both "
            "claims are kept, each with its own evidence"
        )
    for contradiction in part["contradictions"]:
        if "claims" in contradiction:
            both = " against ".join(
                f"{_one_line(claim['statement'])} (claim {claim['claim']}, "
                f"{cites(claim['citations'])})"
                for claim in contradiction["claims"]
            )
            said.append(f"reported as contradicting: {both}")
        else:
            said.append(
                f"claim {contradiction['claim']['claim']} is reported as contradicted at "
                f"{contradiction['citation']}"
            )
    return said


def section(found: dict[str, Any], claims: list[dict[str, Any]]) -> list[str]:
    """The behaviours of a run for `claims.md`: by capability, then component. Nothing
    where the run has none and none was refused."""
    if not found["behaviours"] and not found["behaviour_refusals"]:
        return []
    said = [
        "## Behaviours",
        "",
        (
            f"{NOTHING_RAN} Each part of a behaviour is shown with what stands under it. "
            "**inferred** means only that a claim under it cites lines that exist in source or "
            "in a test: not that the part follows from them, and not that anything was seen to "
            "happen. What is intended is not said here: a document saying something is shown "
            "as that."
        ),
        "",
    ]
    everything = shown(found, claims)
    for capability in sorted({each["capability"] for each in everything}):
        said += [f"### {_one_line(capability)}", ""]
        of = [each for each in everything if each["capability"] == capability]
        for behaviour in sorted(of, key=lambda each: (each["component"], each["behaviour"])):
            counts = behaviour["parts_by_state"]
            said += [
                f"#### `{_one_line(behaviour['component'])}`: behaviour `{behaviour['behaviour']}`",
                "",
                f"- From: {_one_line(behaviour['from'])}",
                "- Its parts: "
                + "; ".join(f"{count} {state}" for state, count in counts.items() if count),
            ]
            for part in behaviour["parts"]:
                said.append(
                    f"- {part['kind'].replace('_', ' ')} {part['position']}: "
                    f"{_one_line(part['text'])} **{part['state']}**"
                )
                said += [f"  - {each}" for each in _under(part, strong=True)]
            said.append("")
    if found["behaviour_refusals"]:
        said += ["### Behaviours that were handed in and not recorded", ""]
        said += [
            f"- Proposal `{each['proposal_id']}`, key `{_one_line(each['key'])}`: {each['failed']}. "
            f"{_one_line(each['reason'])}"
            for each in found["behaviour_refusals"]
        ]
        said.append("")
    return said


NO_COMPONENT = "refused, with no usable component"
# How a call stands, where that is not an applied reply: never shown as a reply that
# proposed nothing (I-4-R3.1).
STANDING = {
    "intended": "under way",
    "returned": "a reply is recorded and not yet applied",
    "applied": "its reply was applied",
    "unusable": "its reply could not be used",
    "gave_nothing": "it gave no reply",
    "not_started": "it never started",
    "uncertain": "how it ended is not known",
}
# What an entry of the catalogue is. A behaviour declared for `.` is of the whole
# checkout, which is another thing than the files at its top (I-4-B1.4).
DIRECTORY, TOP, WHOLE = (
    "a directory or file",
    "the files at the top of the checkout",
    "the whole checkout",
)


def _within(path: str, component: str, what: str) -> bool:
    if what == WHOLE:
        return True
    if what == TOP:
        return "/" not in path
    return path == component or path.startswith(component + "/")


def catalogue(
    found: dict[str, Any], everything: list[dict[str, Any]], calls: list[dict[str, Any]],
    given: dict[str, list[str]], paths: list[str], gaps: list[dict[str, Any]],
    scopes: list[str],
) -> dict[str, Any]:  # fmt: skip
    """What is recorded of a run's behaviour, by component, and what was looked at for
    it. A component is a path as declared; the catalogue starts from the top-level
    directories of the run, and a declared path below one is its own entry, shown under
    it. What a call received and what it proposed are counted apart (I-4-R3.2): its
    files under the components they are under, its behaviours each once under the
    component each declares. And what the run itself did not list is kept (I-4-B1.4).
    `everything` is the behaviours as shown; `paths`, the run's recorded paths."""
    of_stage = [each for each in calls if each.get("stage") == "behaviour"]
    refusals = found["behaviour_refusals"]
    declared = {each["component"] for each in everything} | {
        each["component"] for each in refusals if each["component"]
    }
    directories = {each.split("/", 1)[0] for each in paths if "/" in each} | (declared - {"."})
    entries = [(each, DIRECTORY) for each in sorted(directories)]
    if any("/" not in each for each in paths):
        entries.insert(0, (".", TOP))
    if "." in declared:
        entries.insert(0, (".", WHOLE))

    # A file at the top: a bare path that nothing is below. A bare path the inventory
    # also has paths below is a directory, whatever else is recorded of the name, as
    # where a file was replaced by a directory and not committed (I-4-B3.2).
    below = {each.split("/", 1)[0] for each in paths if "/" in each}
    at_the_top = {each for each in paths if "/" not in each} - below

    def parent_of(name: str) -> str | None:
        # A file at the top, declared as a component, is of the files at the top.
        if name in at_the_top:
            return "."
        # By the path's own prefixes, longest first: nothing else is looked at.
        parts = name.split("/")
        for most in range(len(parts) - 1, 0, -1):
            if "/".join(parts[:most]) in directories:
                return "/".join(parts[:most])
        return None

    components = []
    for name, what in entries:

        def declares(component: str | None, what: str = what, name: str = name) -> bool:
            return what != TOP and component == name

        listed = []
        for call in of_stage:
            identity = str(call["call_id"])
            files = sum(_within(each, name, what) for each in given.get(identity, []))
            proposed = sum(
                each["call"] == identity and declares(each["component"]) for each in everything
            )
            refused = sum(
                str(each["origin_call"]) == identity and declares(each["component"])
                for each in refusals
            )
            if not (files or proposed or refused):
                continue
            launched = (
                True
                if call.get("launched_at") is not None
                else False
                if call["state"] == "not_started"
                else None
            )
            listed.append(
                {
                    "call": identity,
                    "stands": STANDING[call["state"]],
                    "files_admitted_of_it": files,
                    # Of this component: a call admitted with no file of it supplied
                    # none of it, whatever it was launched with (I-4-B1.2).
                    "supplied": "no"
                    if not files or launched is False
                    else "not known"
                    if launched is None
                    else "yes",
                    "behaviours_recorded_for_it": proposed,
                    "behaviours_refused_for_it": refused,
                }
            )
        mine = [each for each in everything if declares(each["component"])]
        under = parent_of(name) if what == DIRECTORY else None
        components.append(
            {
                "component": name,
                "what": what,
                "under": under,
                # The entries that between them hold each file of a call once: the
                # files at the top, and each entry under nothing. A call's files, added
                # over these, are its total (I-4-B2.4).
                "partitions_the_checkout": what == TOP or (what == DIRECTORY and under is None),
                "behaviours": [each["behaviour"] for each in mine],
                "handed_in_by_a_person": sum(each["call"] is None for each in mine),
                "calls": listed,
                # Said only where no call was admitted with any file of it.
                "no_call_was_admitted_with_any_file_of_it": not any(
                    each["files_admitted_of_it"] for each in listed
                ),
            }
        )
    totals = []
    for call in of_stage:
        identity = str(call["call_id"])
        totals.append(
            {
                "call": identity,
                "stands": STANDING[call["state"]],
                "asked": list(call["scopes"]) or ["the whole checkout"],
                "files_admitted": len(given.get(identity, [])),
                "behaviours_recorded": sum(each["call"] == identity for each in everything),
                "behaviours_refused": sum(
                    str(each["origin_call"]) == identity for each in refusals
                ),
                NO_COMPONENT: sum(
                    str(each["origin_call"]) == identity and not each["component"]
                    for each in refusals
                ),
            }
        )
    return {
        "run": str(found["run_id"]),
        "commit": found["commit_hash"],
        "claims_revision": found["claims_revision"],
        "nothing_was_run": True,
        "note": NOTHING_RAN + " Supplied means a provider was launched with the files: "
        "nothing records that a file was examined.",
        "behaviours": everything,
        "components": components,
        "calls": totals,
        "refused": [
            {"proposal": str(each["proposal_id"]), "key": each["key"],
             "component": each["component"], "check": each["failed"], "reason": each["reason"]}
            for each in refusals
        ],
        "not_covered_by_the_run": {
            "scopes": list(scopes) or ["the whole checkout"],
            "not_listed": [f"{each['directory']}: {each['reason']}" for each in gaps],
        },
    }  # fmt: skip


def catalogue_text(view: dict[str, Any], only: list[dict[str, Any]]) -> str:
    """The catalogue, to be read in a terminal. `only` is the behaviours to list."""
    said = [f"Behaviours of run {view['run']}, at claims revision {view['claims_revision']}.",
            view["note"], ""]  # fmt: skip
    if not only:
        said += ["No behaviour is listed.", ""]
    for capability in sorted({each["capability"] for each in only}):
        said.append(_one_line(capability))
        for each in sorted(
            (each for each in only if each["capability"] == capability),
            key=lambda each: (each["component"], each["behaviour"]),
        ):
            counts = "; ".join(f"{n} {state}" for state, n in each["parts_by_state"].items() if n)
            marks = "".join(
                f" [{mark}]"
                for mark, is_so in (("a document says otherwise", each["conflict"]),
                                    ("disputed", each["disputed"] and not each["conflict"]))
                if is_so
            )  # fmt: skip
            said.append(f"  {_one_line(each['component'])}: {each['behaviour']}{marks}")
            said.append(f"    from: {_one_line(each['from'])}")
            said.append(f"    parts: {counts}")
            for part in each["parts"]:
                said.append(
                    f"    {part['kind'].replace('_', ' ')} {part['position']}: "
                    f"{_one_line(part['text'])} ({part['state']})"
                )
                said += [f"      {line}" for line in _under(part)]
        said.append("")
    said.append("What was looked at, by component:")
    for component in view["components"]:
        label = component["component"]
        if component["what"] != DIRECTORY:
            label = component["what"]
        elif component["under"]:
            above = TOP if component["under"] == "." else component["under"]
            label += f" (under {above})"
        said.append(f"  {_one_line(label)}: {len(component['behaviours'])} behaviour(s) recorded")
        if component["no_call_was_admitted_with_any_file_of_it"]:
            said.append("    no call was admitted with any file of it")
        for call in component["calls"]:
            said.append(
                f"    call {call['call']} ({call['stands']}): admitted with "
                f"{call['files_admitted_of_it']} file(s) of it, supplied: {call['supplied']}; "
                f"{call['behaviours_recorded_for_it']} behaviour(s) recorded for it, "
                f"{call['behaviours_refused_for_it']} refused"
            )
    for call in view["calls"]:
        if call[NO_COMPONENT]:
            said.append(f"  call {call['call']}: {call[NO_COMPONENT]} {NO_COMPONENT}")
    covered = view["not_covered_by_the_run"]
    said += ["", "The run covers: " + ", ".join(_one_line(each) for each in covered["scopes"])]
    for gap in covered["not_listed"]:
        said.append(f"  not listed by the run: {_one_line(gap)}")
    return "\n".join(said)
