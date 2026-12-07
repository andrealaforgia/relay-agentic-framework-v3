"""Reanalysis that resolves (slice I-8, step 3): what a reply on a refresh run says should
become of what the refresh could not show still stands.

A claim is replaced by a new claim that `addresses` it. A part of a behaviour is
confirmed, revised or retired by a behaviour reply that was given it as a target. Nothing
is moved by itself: a part rests on a replacement only once a reply says what became of
that part. Every resolution is staged when its reply is applied, and takes effect when
its stage has ended; two replies about one record contest it, and the Product Owner
chooses between them (I-8-R2.4, I-8-R3.1, I-8-R3.4)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest import behaviours, claims, questions, understanding
from relay.persistence.database import Connection

MOST_TARGETS = 40
# The bytes of a briefing each kind of target may take: a quarter of what one may be.
BUDGET = 16 * 1024
ACTIONS = ("confirm", "revise", "retire")


def target_key(behaviour: str, kind: str, position: int) -> str:
    return f"{behaviour}:{kind}:{position}"


def _inside(scope: str, scopes: tuple[str, ...], run: dict[str, Any] | None = None) -> bool:
    """Whether a scope is within a call's: a call given the root's files has the root's
    scope `.` too (I-8-B3.11)."""
    roots = {each["path"] for each in (run or {}).get("rows", []) if "/" not in each["path"]}
    return (
        not scopes
        or any(scope == s or scope.startswith(s + "/") or s == "." for s in scopes)
        or (scope == "." and any(s in roots for s in scopes))
    )


# Where a text's origin cannot be established: no file may be given for it, so whatever
# rests on it is withheld (I-8-B3.1).
UNESTABLISHED = "unestablished"


def given_key(target: dict[str, Any]) -> str:
    """A target's key; a claim given by a call recorded before keys were (I-8-B3.1)."""
    return str(target.get("target") or f"claim:{target['claim']}")


async def _origins_of(connection: Connection, calls: set[str]) -> list[str]:
    """Calls whose supplied files a text rests on, with the calls their targets rested
    on, through every refresh (I-8-R3.2)."""
    seen: set[str] = set()
    todo = {each for each in calls if each}
    while todo:
        seen |= todo
        rows = await (
            await connection.execute(
                "SELECT targets FROM ingest_calls WHERE call_id::text = ANY(%s) AND targets IS NOT NULL",
                (sorted(todo - {UNESTABLISHED}),),
            )
        ).fetchall()
        # Through the parts given, and the earlier claims whose words were given to be
        # addressed (I-8-B2.1).
        entries = [
            target for row in rows
            for target in [*row["targets"].get("given", []), *row["targets"].get("claims", [])]
        ]  # fmt: skip
        found = {origin for target in entries for origin in target.get("origins", [])}
        # A claim given by a call recorded before origins were: its author, found through
        # its identity; where none can be, it is unestablished (I-8-B3.1).
        bare = [str(t["claim"]) for t in entries if "origins" not in t and t.get("claim")]
        if bare:
            authors = {
                str(each["claim_id"]): each["origin_call"]
                for each in await (
                    await connection.execute(
                        "SELECT c.claim_id, coalesce(c.origin_call, p.origin_call) AS origin_call "
                        "FROM ingest_claims c LEFT JOIN ingest_proposals p USING (proposal_id) "
                        "WHERE c.claim_id::text = ANY(%s)",
                        (bare,),
                    )
                ).fetchall()
            }
            for claim in bare:
                if claim not in authors:
                    found.add(UNESTABLISHED)
                elif authors[claim] is not None:
                    found.add(str(authors[claim]))
        todo = found - seen
    return sorted(seen)


def _supported(claim: dict[str, Any] | None) -> bool:
    """A claim with checked evidence at this snapshot: a citation that supports it and is
    not stale history (I-8-B1.10)."""
    return claim is not None and any(
        each["relationship"] == "supports" and not each["stale"] for each in claim["citations"]
    )


async def targets_for(
    connection: Connection, run: dict[str, Any], scopes: tuple[str, ...], provider: str,
    secrets: tuple[str, ...], stage: str = "behaviour",
) -> dict[str, Any]:  # fmt: skip
    """What a call on a refresh run is given to resolve. The claims in its scope that are
    stale, of unknown impact or rejected by the Product Owner, and not superseded or addressed, with their words as
    they may be given, which a reply may `address` (I-8-B1.10). And, to a behaviour call,
    the parts in its scope resting on such a claim, not yet resolved and not given to a
    call of this run that was applied; each with its words, redacted, only where
    everything they rest on may be given to this provider; at most `MOST_TARGETS`, the
    rest deferred (I-8-R2.4, I-8-R3.1, I-8-B1.6, I-8-B1.9)."""
    found = await claims._read(connection, run["run_id"])
    shown = claims.shown(found)
    # And a claim the Product Owner rejected, to be replaced (I-9, C-6).
    doubtful = {
        each["claim"] for each in shown
        if each["lifecycle"] == "stale" or each["impact"] or each.get("rejected")
    }  # fmt: skip
    addressed = {
        each["subject_key"]
        for each in await (
            await connection.execute(
                "SELECT subject_key FROM ingest_resolutions WHERE run_id = %s AND kind = 'claim' "
                "AND state IN ('applied', 'staged', 'contested')",
                (run["run_id"],),
            )
        ).fetchall()
    }
    given_before = {
        given_key(target)
        for row in await (
            await connection.execute(
                "SELECT targets FROM ingest_calls WHERE run_id = %s AND state = 'applied' "
                "AND targets IS NOT NULL",
                (run["run_id"],),
            )
        ).fetchall()
        for target in [*(row["targets"].get("given") or []), *(row["targets"].get("claims") or [])]
    }  # fmt: skip
    resolved = {
        each["subject_key"]
        for each in await (
            await connection.execute(
                "SELECT subject_key FROM ingest_resolutions WHERE run_id = %s AND kind = 'part' "
                "AND state IN ('applied', 'staged')",
                (run["run_id"],),
            )
        ).fetchall()
    }
    rule = await understanding.rule_of(connection, run, secrets, provider)
    origins = {each["claim"]: each for each in shown}
    addressable, claims_withheld = [], 0
    for each in shown:
        if (
            each["claim"] not in doubtful
            or (each["impact"] or {}).get("state") == "superseded"
            or f"claim:{each['claim']}" in addressed
            or not _inside(each["scope"], scopes, run)
        ):
            continue
        if f"claim:{each['claim']}" in given_before:
            continue  # given to an applied call of this run already (I-8-B1.9)
        given, _ = rule.claim(each)
        if "withheld" in given:
            claims_withheld += 1
            continue
        authored = {
            str(row["origin_call"]) for row in found["claims"]
            if str(row["claim_id"]) == each["claim"] and row.get("origin_call")
        }  # fmt: skip
        addressable.append({"target": f"claim:{each['claim']}", "claim": each["claim"], "kind": each["kind"],
                            "scope": each["scope"], "statement": given["statement"],
                            "state": "stale" if each["lifecycle"] == "stale"
                            else "rejected by the Product Owner" if each.get("rejected")
                            else "of unknown impact",
                            # Where its words came from, through every refresh (I-8-B2.1).
                            "origins": await _origins_of(connection, authored)})  # fmt: skip
    candidates: list[dict[str, Any]] = []
    withheld = 0
    for behaviour in behaviours.shown(found, shown) if stage == "behaviour" else []:
        if not _inside(behaviour["component"], scopes, run):
            continue
        for part in behaviour["parts"]:
            under = [each["claim"] for each in part["claims"]]
            key = target_key(behaviour["behaviour"], part["kind"], part["position"])
            if (
                key in resolved
                or key in given_before
                or not any(each in doubtful for each in under)
            ):
                continue
            # Its words go only where the call that wrote them, and every claim under the
            # part, may be given to this provider now.
            files = rule.drawn_on(
                None if behaviour["call"] is None else uuid.UUID(behaviour["call"]), []
            )
            given_claims = [rule.claim(origins[each])[0] for each in under if each in origins]
            # Its words as they may be given now: what is known to be secret is masked,
            # and words that cannot be classified are not given (I-8-B1.6).
            words = rule.text(part["text"])
            if (
                isinstance(files, str)
                or words is None
                or any("withheld" in each for each in given_claims)
            ):
                withheld += 1
                continue
            calls = {behaviour["call"]} | {
                str(each["origin_call"]) for each in found["claims"]
                if str(each["claim_id"]) in under and each.get("origin_call")
            }  # fmt: skip
            candidates.append({
                "target": key, "behaviour": behaviour["behaviour"], "kind": part["kind"],
                "position": part["position"], "words": words,
                "digest": hashlib.sha256(words.encode()).hexdigest(),
                "claims": under, "origins": await _origins_of(connection, {c for c in calls if c}),
            })  # fmt: skip
    # Whole targets, as many as fit: at most `MOST_TARGETS` of each, in at most a quarter
    # of what a briefing may be for each. The rest are deferred to another call of the
    # stage (I-8-B2.13).
    # One that cannot fit even alone is never given, and is counted: deferring it would
    # make call after call that gives it nothing.
    too_large = [each for each in [*addressable, *candidates]
                 if len((claims_section if "claim" in each and "behaviour" not in each else briefing_section)([each]).encode()) > BUDGET]  # fmt: skip
    addressable = [each for each in addressable if each not in too_large]
    candidates = [each for each in candidates if each not in too_large]
    claims_given = _fitting(addressable, claims_section)
    parts_given = _fitting(candidates, briefing_section)
    return {
        "too_large": len(too_large),
        "given": parts_given,
        "deferred": [
            each["target"]
            for each in [*candidates[len(parts_given) :], *addressable[len(claims_given) :]]
        ],
        "withheld": withheld,
        "claims": claims_given,
        "claims_withheld": claims_withheld,
    }


def _fitting(targets: list[dict[str, Any]], section: Any) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    for each in targets[:MOST_TARGETS]:
        if len(section([*chosen, each]).encode()) > BUDGET:
            break
        chosen.append(each)
    return chosen


def claims_section(addressable: list[dict[str, Any]]) -> str:
    """What a call on a refresh run is told of the claims it may replace (I-8-B1.10)."""
    if not addressable:
        return ""
    lines = [
        "",
        (
            "Relay holds these claims from an earlier analysis of this project, and can no "
            "longer show that they still hold. Where your files show what holds now, record a "
            "claim that says it, with evidence, and name the earlier claim's identity in its "
            "`addresses`. Say nothing of one you cannot tell from the files."
        ),
    ]
    for each in addressable:
        lines.append(
            f"- claim `{each['claim']}` ({each['kind']}, {each['scope']}, {each['state']}): "
            f"{json.dumps(each['statement'])}"
        )
    return "\n".join(lines)


def briefing_section(targets: list[dict[str, Any]]) -> str:
    """What a behaviour call is told of the parts it is asked to resolve."""
    if not targets:
        return ""
    lines = [
        "",
        (
            "Relay holds these parts of behaviours, from an earlier analysis of this project, "
            "and can no longer show that they still hold. For each, say in `resolutions` "
            "whether it is confirmed (it holds as written), revised (say what holds now, in "
            "`text`), or retired (the behaviour no longer has it), and name in `rests_on` the "
            "keys of your claims that show it. Say nothing of one you cannot tell from the "
            "files: it stays unresolved."
        ),
    ]
    for each in targets:
        lines.append(f"- target `{each['target']}` ({each['kind']}): {json.dumps(each['words'])}")
    return "\n".join(lines)


async def record(
    connection: Connection, run: dict[str, Any], call: dict[str, Any], reply: dict[str, Any],
    recorded: dict[str, str],
) -> dict[str, int]:  # fmt: skip
    """Stage what a reply says should become of stale or doubtful records, in the
    transaction that applies the reply. A claim it `addresses` must be one of this run
    that is stale or of unknown impact, in the call's scope; a part, one of the call's
    targets; and what either rests on, claims of this reply that were recorded. What does
    not hold is recorded as rejected, with why."""
    shown = {
        each["claim"]: each for each in claims.shown(await claims._read(connection, run["run_id"]))
    }
    scopes = tuple(call["scopes"] or ())
    targets = {each["target"]: each for each in ((call.get("targets") or {}).get("given") or [])}
    staged = rejected = 0

    async def stage(kind: str, subject: dict[str, Any], key: str, action: str, text: str | None,
                    resting: list[str], why: str | None) -> None:  # fmt: skip
        nonlocal staged, rejected
        made = await connection.execute(
            "INSERT INTO ingest_resolutions (resolution_id, run_id, call_id, stage, kind, subject, "
            "subject_key, action, text, claims, state, reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s) ON CONFLICT (call_id, subject_key) DO NOTHING",
            (uuid.uuid7(), run["run_id"], call["call_id"], call["stage"], kind, Jsonb(subject), key,
             action, text, Jsonb(resting), "rejected" if why else "staged", why),
        )  # fmt: skip
        if made.rowcount and not why:
            staged += 1
        elif made.rowcount:
            rejected += 1

    addressing = Counter(
        each.get("addresses") for each in reply.get("claims", []) if each.get("addresses")
    )
    resolving = Counter(each.get("target", "") for each in reply.get("resolutions", []))
    for claim in reply.get("claims", []):
        old = claim.get("addresses")
        if not old:
            continue
        new = recorded.get(claim.get("key", ""))
        target = shown.get(old)
        why = (
            # Two replacements of one claim in one reply: neither is chosen by the order
            # the reply gave them in (I-8-B3.10).
            "more than one claim of this reply addresses it" if addressing[old] > 1
            else "the claim it addresses is not one of this run" if target is None
            else "the claim it addresses is current: there is nothing to resolve"
            # A claim the Product Owner rejected is given to be replaced (I-9-B1.9).
            if target["lifecycle"] != "stale" and not target["impact"] and not target.get("rejected")
            else "the claim it addresses was already superseded"
            if (target["impact"] or {}).get("state") == "superseded"
            else "the claim it addresses is outside the call's scope" if not _inside(target["scope"], scopes, run)
            else "it was not recorded" if new is None
            else "it cites no evidence that supports it at this snapshot" if not _supported(shown.get(new))
            else None
        )  # fmt: skip
        await stage(
            "claim", {"claim": old}, f"claim:{old}", "replace", None, [new] if new else [], why
        )
    for resolution in reply.get("resolutions", []):
        key = resolution.get("target", "")
        target = targets.get(key)
        resting = [recorded[k] for k in resolution.get("rests_on", []) if k in recorded]
        # Only a claim with checked evidence at this snapshot can confirm, revise or
        # retire a part: an `unknown` claim with nothing cited cannot (I-8-B1.10).
        evidenced = [each for each in resting if _supported(shown.get(each))]
        action = resolution.get("action")
        why = (
            "more than one resolution of this reply is of it" if resolving[key] > 1
            else "it is not one of the parts this call was given" if target is None
            else f"its action is one of {', '.join(ACTIONS)}" if action not in ACTIONS
            else "a revision says what holds now, in `text`" if action == "revise" and not resolution.get("text")
            else "it rests on no claim of this reply that was recorded" if not resting
            else "no claim it rests on cites evidence that supports it at this snapshot" if not evidenced
            else None
        )  # fmt: skip
        resting = evidenced or resting
        subject = {} if target is None else {
            "behaviour": target["behaviour"], "kind": target["kind"], "position": target["position"],
        }  # fmt: skip
        await stage("part", subject, key, action or "", resolution.get("text"), resting, why)
    return {"staged": staged, "rejected": rejected}


async def _apply_one(
    connection: Connection, run: dict[str, Any], resolution: dict[str, Any]
) -> None:
    subject = resolution["subject"]
    if resolution["kind"] == "claim":
        old, new = uuid.UUID(subject["claim"]), uuid.UUID(resolution["claims"][0])
        before = await (
            await connection.execute(
                "SELECT lifecycle, impact FROM ingest_claims WHERE claim_id = %s", (old,)
            )
        ).fetchone()
        await connection.execute(
            "UPDATE ingest_claims SET lifecycle = 'stale', impact = %s WHERE claim_id = %s",
            (
                Jsonb(
                    {"state": "superseded", "by": str(new), "causes": ["replaced by reanalysis"]}
                ),
                old,
            ),
        )
        await connection.execute(
            "INSERT INTO ingest_claim_relations (source_claim, target_claim, type) VALUES (%s, %s, "
            "'supersedes') ON CONFLICT DO NOTHING",
            (new, old),
        )
        recorded_before = None if before is None else dict(before)
    else:
        behaviour = uuid.UUID(subject["behaviour"])
        # A target is named as parts are shown, from one; they are stored from nought.
        kind, position = subject["kind"], subject["position"] - 1
        part = await (
            await connection.execute(
                "SELECT text FROM ingest_behaviour_parts WHERE behaviour_id = %s AND kind = %s AND position = %s",
                (behaviour, kind, position),
            )
        ).fetchone()
        under = await (
            await connection.execute(
                "SELECT claim_id FROM ingest_behaviour_part_claims WHERE behaviour_id = %s AND kind = %s "
                "AND position = %s",
                (behaviour, kind, position),
            )
        ).fetchall()
        recorded_before = {"text": None if part is None else part["text"],
                           "claims": [str(each["claim_id"]) for each in under]}  # fmt: skip
        await connection.execute(
            "DELETE FROM ingest_behaviour_part_claims WHERE behaviour_id = %s AND kind = %s AND position = %s",
            (behaviour, kind, position),
        )
        if resolution["action"] == "retire":
            await connection.execute(
                "DELETE FROM ingest_behaviour_parts WHERE behaviour_id = %s AND kind = %s AND position = %s",
                (behaviour, kind, position),
            )
        else:
            if resolution["action"] == "revise":
                await connection.execute(
                    "UPDATE ingest_behaviour_parts SET text = %s WHERE behaviour_id = %s AND kind = %s "
                    "AND position = %s",
                    (resolution["text"], behaviour, kind, position),
                )
            for claim in resolution["claims"]:
                await connection.execute(
                    "INSERT INTO ingest_behaviour_part_claims (behaviour_id, kind, position, claim_id) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (behaviour, kind, position, uuid.UUID(claim)),
                )
        if resolution["action"] in ("revise", "retire"):
            # The owner's decision stays on its rule; the question is open again (I-8-R2.4).
            # Bound to the decision in force now: only an answer after it closes it again
            # (I-8-B3.9).
            await connection.execute(
                "UPDATE ingest_questions q SET reopened = %s || jsonb_build_object('after', ("
                "SELECT d.decision_id::text FROM ingest_decisions d WHERE d.question_id = q.question_id "
                "ORDER BY d.revision DESC LIMIT 1)) WHERE run_id = %s AND subject_kind = 'part' "
                "AND subject_key = %s",
                (Jsonb({"why": f"the part was {resolution['action']}d by reanalysis",
                        "resolution": str(resolution["resolution_id"])}),
                 run["run_id"], questions.part_key(subject["behaviour"], kind, subject["position"])),
            )  # fmt: skip
    await connection.execute(
        "UPDATE ingest_resolutions SET state = 'applied', before = %s WHERE resolution_id = %s",
        (Jsonb(json.loads(json.dumps(recorded_before, default=str))), resolution["resolution_id"]),
    )


async def end_stage(connection: Connection, run: dict[str, Any], stage: str) -> dict[str, int]:
    """Apply what a stage staged, once the stage has ended: each record one reply spoke
    of is resolved; a record two replies spoke of is contested, and becomes a question
    (I-8-R3.4). In the caller's transaction."""
    rows = [
        dict(each)
        for each in await (
            await connection.execute(
                "SELECT * FROM ingest_resolutions WHERE run_id = %s AND stage = %s AND state = 'staged' "
                "ORDER BY recorded_at",
                (run["run_id"], stage),
            )
        ).fetchall()
    ]
    by_subject: dict[str, list[dict[str, Any]]] = {}
    for each in rows:
        by_subject.setdefault(each["subject_key"], []).append(each)
    applied = contested = 0
    found = await claims._read(connection, run["run_id"])
    for key, these in by_subject.items():
        if len(these) == 1:
            await _apply_one(connection, run, these[0])
            applied += 1
            continue
        for each in these:
            await connection.execute(
                "UPDATE ingest_resolutions SET state = 'contested' WHERE resolution_id = %s",
                (each["resolution_id"],),
            )
        between = sorted({claim for each in these for claim in each["claims"]})
        await questions._make(
            connection, found, kind="contest", key=f"contest:{key}",
            subject={"record": key, "resolutions": [str(each["resolution_id"]) for each in these],
                     "claims": between},
            prompt=f"Two replies of a refresh disagree about {key}. Which is right?",
            reason="each reply rests on its own claims, and Relay cannot choose between them",
            consequence="the record stays unresolved until one is chosen",
            scopes=sorted({json.dumps(each["subject"]) for each in these}), priority=questions.CONFLICT,
            by="relay",
        )  # fmt: skip
        contested += 1
    if rows:
        await claims._revise(connection, run["run_id"], found["claims_revision"] + 1, "refresh", None,
                             (await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone())["at"])  # type: ignore[index]  # fmt: skip
    return {"applied": applied, "contested": contested}


async def settle_contests(connection: Connection, run: dict[str, Any]) -> int:
    """Apply what the Product Owner chose of a contest: the resolution resting on the
    claim named, the others rejected; `--not-applicable` or `--unknown` rejects them all;
    a deferral leaves it. How many were settled."""
    found = await claims._read(connection, run["run_id"])
    settled = 0
    for question in questions.shown(found):
        if question["about"] != "contest" or question["decision"] is None:
            continue
        decision = question["decision"]
        if decision["kind"] == "deferred":
            continue
        rows = [
            dict(each)
            for each in await (
                await connection.execute(
                    "SELECT * FROM ingest_resolutions WHERE resolution_id::text = ANY(%s) AND state = 'contested'",
                    (question["subject"]["resolutions"],),
                )
            ).fetchall()
        ]
        if not rows:
            continue
        chosen = decision.get("intended_claim")
        for each in rows:
            if decision["kind"] == "answered" and chosen in each["claims"]:
                await _apply_one(connection, run, each)
            else:
                await connection.execute(
                    "UPDATE ingest_resolutions SET state = 'rejected', reason = %s WHERE resolution_id = %s",
                    ("the Product Owner did not choose it", each["resolution_id"]),
                )
        settled += 1
    return settled
