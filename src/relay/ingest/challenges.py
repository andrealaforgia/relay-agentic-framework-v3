"""The Product Owner's challenges of claims (I-9, C-6). A challenge names the exact claim,
checked counterevidence, what is to be investigated and what would settle it: the four
things the brief asks of every challenge. It is the Product Owner's, recorded with the
passphrase. Its investigation, by a counterpart, is made after it is recorded and fails
apart from it. Its resolution is theirs too, and bound to the challenge as it was shown.

A challenge belongs to the claim's lineage, the first claim of its `carried_from` chain,
so that every carried copy of the claim has it, whenever it was made."""

from __future__ import annotations

import re
import uuid
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool

OPEN, UPHELD, DISMISSED, ACKNOWLEDGED = "open", "upheld", "dismissed", "acknowledged"
RESOLUTIONS = {"uphold": UPHELD, "dismiss": DISMISSED, "acknowledge": ACKNOWLEDGED}
CHALLENGED = "challenged by the Product Owner"
REJECTED = "rejected by the Product Owner"
NOT_EVIDENCE = (
    "A challenge is not evidence of what the code does. Upholding one rejects the claim; "
    "nothing accepts a claim into evidence but the lines it cites (D-40)."
)
CITE = re.compile(r"^(?P<path>.+):(?P<first>[0-9]+)-(?P<last>[0-9]+)$")


async def _rows(connection: Connection, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(each) for each in await (await connection.execute(sql, args)).fetchall()]


async def lineage_of(connection: Connection, claim: uuid.UUID) -> uuid.UUID:
    """The first claim of a claim's `carried_from` chain."""
    rows = await _rows(
        connection,
        "WITH RECURSIVE up(id, parent) AS (SELECT claim_id, carried_from FROM ingest_claims "
        "WHERE claim_id = %s UNION ALL SELECT c.claim_id, c.carried_from FROM ingest_claims c "
        "JOIN up ON c.claim_id = up.parent) SELECT id FROM up WHERE parent IS NULL",
        claim,
    )
    return rows[0]["id"] if rows else claim


async def of_run(connection: Connection, run: uuid.UUID) -> list[dict[str, Any]]:
    """Every challenge of the lineage of a claim of the run, with the claim of this run
    it applies to (`applies_to`), whichever occurrence it was made on."""
    return await _rows(
        connection,
        "WITH RECURSIVE up(claim, id, parent) AS (SELECT claim_id, claim_id, carried_from "
        "FROM ingest_claims WHERE run_id = %s UNION ALL SELECT up.claim, c.claim_id, "
        "c.carried_from FROM ingest_claims c JOIN up ON c.claim_id = up.parent), "
        "lineages AS (SELECT claim, id AS lineage FROM up WHERE parent IS NULL) "
        "SELECT x.*, l.claim AS applies_to FROM ingest_challenges x JOIN lineages l "
        "USING (lineage) ORDER BY x.made_at, x.challenge_id",
        run,
    )


def standing(found: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Each claim's standing from the Product Owner's challenges of its lineage, shown
    beside its review standing: challenged while any is open, rejected while any is
    upheld. Several compose independently: resolving one resolves no other."""
    said: dict[str, list[dict[str, Any]]] = {}
    for each in found.get("challenges", []):
        if each["state"] not in (OPEN, UPHELD):
            continue
        said.setdefault(str(each["applies_to"]), []).append({
            "review": None, "challenge": str(each["challenge_id"]),
            "standing": CHALLENGED if each["state"] == OPEN else REJECTED,
            "by": "the Product Owner", "items": [],
        })  # fmt: skip
    return said


def history(found: dict[str, Any]) -> list[dict[str, Any]]:
    """Every challenge of the run's claims' lineages, whatever became of it, as a
    publication keeps it for its claim pages: its identity, the claim it applies to, its
    resolution and the counterevidence as it was checked. A resolved one leaves the
    claim's standing, and stays here (I-9-B2.11)."""
    return [
        {"challenge": str(each["challenge_id"]), "applies_to": str(each["applies_to"]),
         "of_claim": str(each["claim_id"]), "run": str(each["run_id"]), "version": each["version"],
         "state": each["state"], "revision": each["revision"], "made_at": each["made_at"].isoformat(),
         "because": each["reason"], "resolution": each["resolution"],
         "counterevidence": [{name: cited.get(name) for name in ("path", "lines", "version", "content")}
                             for cited in each["counterevidence"]]}
        for each in found.get("challenges", [])
    ]  # fmt: skip


async def since_publication(connection: Connection, theory: dict[str, Any]) -> list[dict[str, Any]]:
    """The Product Owner's challenges made or resolved since a publication was built, of
    claims its components' gates rest on, with what each would do to the assessment
    the publication keeps, which it does not change (I-9-B2.12)."""
    made_at = theory["made_at"]
    components = ((theory.get("content") or {}).get("readiness") or {}).get("components", [])
    said = []
    for each in await of_run(connection, theory["run_id"]):
        if each["revised_at"] <= made_at:
            continue
        claim = str(each["applies_to"])
        resting = [
            one["component"] for one in components if claim in one.get("rests_on_claims", [])
        ]
        kept = all("rests_on_claims" in one for one in components)
        consequence = (
            f"while it is open, `verified` would not hold for {', '.join(resting)}: the gate "
            "\"no claim it rests on is in dispute\" would fail"
            if each["state"] == OPEN and resting
            else f"the claim is rejected now: what {', '.join(resting)} rests on of it would earn nothing"
            if each["state"] == UPHELD and resting
            else f"resolved as {each['state']}: a publication now would assess {', '.join(resting)} again"
            if resting
            else "no gate of this version rests on the claim" if kept
            else "which gates rest on the claim is not recorded in this version"
        )  # fmt: skip
        said.append({
            "challenge": str(each["challenge_id"]), "claim": claim, "state": each["state"],
            "revised_at": each["revised_at"].isoformat(), "components": resting,
            "consequence": consequence,
            "note": "the published assessment is kept as it was: `relay ingest publish` assesses again",
        })  # fmt: skip
    return said


def rejected(found: dict[str, Any]) -> set[str]:
    return {
        str(each["applies_to"]) for each in found.get("challenges", []) if each["state"] == UPHELD
    }


def as_identity(found: dict[str, Any]) -> list[list[Any]]:
    """What of the challenges a publication is built from: each, its revision and state.
    One opened or resolved while a candidate was built makes it another version."""
    return sorted(
        [str(each["challenge_id"]), each["revision"], each["state"]]
        for each in found.get("challenges", [])
    )


async def open_of(connection: Connection, project: str) -> list[dict[str, Any]]:
    return await _rows(
        connection,
        "SELECT challenge_id, claim_id, state FROM ingest_challenges WHERE project_id = %s "
        "AND state = 'open' ORDER BY made_at",
        project,
    )


async def cited(
    connection: Connection, run: dict[str, Any], written: list[str]
) -> list[dict[str, Any]]:
    """Counterevidence as `PATH:FIRST-LAST`, checked against the run's snapshot: the
    path is listed and read, and the lines are there, in the version the run has."""
    from relay.ingest import claims

    if not written:
        raise Refused("a challenge cites counterevidence: at least one --cite PATH:FIRST-LAST")
    said = []
    for each in written:
        matched = CITE.match(each)
        if matched is None:
            raise Refused(f"{each!r} is not PATH:FIRST-LAST")
        path, first, last = matched["path"], int(matched["first"]), int(matched["last"])
        rows = await _rows(
            connection,
            "SELECT * FROM ingest_inventory WHERE run_id = %s AND path = %s",
            run["run_id"],
            path,
        )
        if not rows or rows[0]["state"] != "classified":
            raise Refused(f"run {run['run_id']} cannot show {claims.quoted(path)}")
        content = await claims._content(connection, run, rows[0])
        if isinstance(content, str) or not 1 <= first <= last <= claims.lines_of(content):
            raise Refused(f"lines {first}-{last} of {claims.quoted(path)} are not in the run")
        said.append({"path": path, "lines": [first, last], "version": rows[0]["version"],
                     "content": rows[0]["content"]})  # fmt: skip
    return said


async def occurrence(
    connection: Connection, project: str, claim: str, run: str | None,
    version: int | None = None, derive: bool = True,
) -> dict[str, Any]:  # fmt: skip
    """The claim challenged: of `run`, of the publication `version` (as a page selected
    it), or of the accepted theory's run, with the version selected where there is one.
    A version names its own run, and must show the claim (I-9-B1.13)."""
    accepted = await _rows(
        connection,
        "SELECT t.run_id, t.version, t.content FROM ingest_accepted_theory a JOIN "
        "ingest_theories t USING (theory_id) WHERE a.project_id = %s",
        project,
    )
    selected = None
    if version is not None:
        published = await _rows(
            connection,
            "SELECT run_id, version, content FROM ingest_theories WHERE project_id = %s "
            "AND version = %s AND state = 'accepted'",
            project,
            version,
        )
        if not published:
            raise Refused(f"{project} has no theory version {version}")
        selected = published[0]
        if run is not None and run.lower() != str(selected["run_id"]):
            raise Refused(f"theory version {version} is of run {selected['run_id']}, not {run}")
        if claim.lower() not in {each["claim"] for each in selected["content"]["claims"]}:
            raise Refused(f"theory version {version} has no claim {claim}")
    if run is None and selected is None and not accepted:
        raise Refused(f"no theory of {project} is accepted: name the run with --run")
    of_run = (
        str(selected["run_id"]) if selected is not None
        else run.lower() if run is not None else str(accepted[0]["run_id"])
    )  # fmt: skip
    rows = await _rows(
        connection,
        "SELECT c.claim_id, c.run_id, c.lifecycle, c.impact, c.statement, r.project_id "
        "FROM ingest_claims c JOIN ingestion_runs r USING (run_id) "
        "WHERE c.claim_id::text = %s AND c.run_id::text = %s",
        claim.lower(),
        of_run,
    )
    if not rows or rows[0]["project_id"] != project:
        raise Refused(f"run {of_run} of {project} has no claim {claim}")
    # A refresh records supersession as stale, of impact `superseded` (I-9-B1.13).
    if (rows[0]["impact"] or {}).get("state") == "superseded":
        raise Refused(f"claim {claim} is superseded: challenge the claim that superseded it")
    if selected is None and derive:
        # The accepted version is named only where it shows this claim: a claim added to
        # its run since is of the run alone (I-9-B2.8).
        version = (
            accepted[0]["version"]
            if accepted and str(accepted[0]["run_id"]) == of_run
            and claim.lower() in {each["claim"] for each in accepted[0]["content"]["claims"]}
            else None
        )  # fmt: skip
    return {**rows[0], "version": version}


async def make(
    connection: Connection, project: str, said: dict[str, Any], by: str, request_id: str
) -> dict[str, Any]:
    """Record a challenge, as it was shown. The caller holds the project's ingest lock."""
    from relay.ingest import runs

    # The occurrence as the preview showed it: its version was worked out there, and is
    # not worked out again (I-9-B2.8).
    found = await occurrence(
        connection, project, said["claim"], said["run"], said.get("version"), derive=False
    )
    run = await runs.read_in(connection, str(found["run_id"]))
    assert run is not None
    counterevidence = await cited(connection, run, said["cites"])
    challenge = uuid.uuid7()
    lineage = await lineage_of(connection, found["claim_id"])
    investigation = (
        {"state": "owed", "why": "not asked yet"}
        if said["provider"]
        else {"state": "none", "why": "no counterpart was named"}
    )
    receipt = {
        "challenge": str(challenge), "claim": str(found["claim_id"]), "lineage": str(lineage),
        "run": str(found["run_id"]), "version": found["version"], "state": OPEN, "revision": 1,
        "investigation": investigation,
    }  # fmt: skip
    await connection.execute(
        "INSERT INTO ingest_challenges (challenge_id, project_id, lineage, claim_id, run_id, "
        "version, reason, counterevidence, investigate, settled_by, provider, investigation, "
        "made_by, request_id, receipt) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
        "%s, %s, %s)",
        (challenge, project, lineage, found["claim_id"], found["run_id"], found["version"],
         said["because"], Jsonb(counterevidence), said["investigate"], said["settled_by"],
         said["provider"] or None, Jsonb(investigation), by, request_id, Jsonb(receipt)),
    )  # fmt: skip
    return receipt


async def row_of(connection: Connection, project: str, challenge: str) -> dict[str, Any]:
    rows = await _rows(
        connection,
        "SELECT * FROM ingest_challenges WHERE project_id = %s AND challenge_id::text = %s",
        project,
        challenge.lower(),
    )
    if not rows:
        raise Refused(f"{project} has no challenge {challenge}: `relay challenges` lists them")
    return rows[0]


def as_shown(row: dict[str, Any]) -> str:
    return f"{row['challenge_id']}:{row['revision']}:{row['state']}"


async def resolve(
    connection: Connection, project: str, challenge: str, kind: str, text: str | None,
    shown: str, by: str,
) -> dict[str, Any] | None:  # fmt: skip
    """Resolve an open challenge as it was shown: None where it changed since."""
    row = await row_of(connection, project, challenge)
    if as_shown(row) != shown or row["state"] != OPEN:
        return None
    resolution = {"kind": RESOLUTIONS[kind], "text": text, "by": by}
    done = await _rows(
        connection,
        "UPDATE ingest_challenges SET state = %s, resolution = %s, revision = revision + 1, "
        "revised_at = clock_timestamp() WHERE challenge_id = %s AND revision = %s AND state = 'open' "
        "RETURNING challenge_id, state, revision",
        RESOLUTIONS[kind],
        Jsonb(resolution),
        row["challenge_id"],
        row["revision"],
    )
    return done[0] if done else None


async def investigation_of(connection: Connection, row: dict[str, Any]) -> dict[str, Any]:
    """Where a challenge's investigation stands, from the review bound to it: owed (with
    why), bound, answered (a taken verdict of the claim in an attempt that put this
    challenge to the reviewer), or not reviewed."""
    if row["review_id"] is None:
        return dict(row["investigation"])
    review = (
        await _rows(
            connection, "SELECT * FROM ingest_reviews WHERE review_id = %s", row["review_id"]
        )
    )[0]
    attempts = await _rows(
        connection,
        "SELECT a.attempt_id, a.manifest, c.state AS call_state, c.call_id FROM "
        "ingest_review_attempts a LEFT JOIN ingest_calls c USING (call_id) "
        "WHERE a.review_id = %s ORDER BY a.round, a.attempt",
        row["review_id"],
    )
    putting = [
        each["attempt_id"] for each in attempts
        if ((each["manifest"] or {}).get("decision") or {}).get("challenge") == str(row["challenge_id"])
    ]  # fmt: skip
    verdicts = await _rows(
        connection,
        "SELECT verdict, statement, outcome FROM ingest_review_verdicts WHERE attempt_id = ANY(%s) "
        "AND claim_id = %s AND outcome = 'taken' ORDER BY attempt_id",
        putting,
        row["claim_id"],
    )
    said: dict[str, Any] = {"review": str(row["review_id"])}
    if verdicts:
        return {**said, "state": "answered", "verdict": verdicts[-1]["verdict"],
                "statement": verdicts[-1]["statement"]}  # fmt: skip
    if review["state"] == "ended":
        return {**said, "state": "not reviewed", "why": review["ended_as"]}
    unknown = [each for each in attempts if each["call_state"] in ("intended", "uncertain")]
    return {
        **said, "state": "bound",
        "why": "its call's end is not known: `relay ingest discover --finish` settles it"
        if unknown else "the review has no taken verdict of the claim yet",
    }  # fmt: skip


def decision_of(row: dict[str, Any]) -> dict[str, Any]:
    """The challenge as a review puts it to a reviewer."""
    return {
        "challenge": str(row["challenge_id"]), "claim": str(row["claim_id"]),
        "revision": row["revision"], "text": row["reason"], "investigate": row["investigate"],
        "settled_by": row["settled_by"], "cites": row["counterevidence"],
    }  # fmt: skip


async def _owe(pool: Pool, challenge: uuid.UUID, why: str) -> dict[str, Any]:
    owed = {"state": "owed", "why": why}
    async with pool.connection() as connection:
        await connection.execute(
            "UPDATE ingest_challenges SET investigation = %s WHERE challenge_id = %s "
            "AND review_id IS NULL",
            (Jsonb(owed), challenge),
        )
    return owed


async def investigate(
    pool: Pool, reviewers: dict[str, Any], *, project: str, challenge: str,
    provider: str | None = None, installation_requires: bool = False, by: str = "operator",
) -> dict[str, Any]:  # fmt: skip
    """Put a challenge to a counterpart: a review of its claim, bound to it, made only if
    it can be; or another attempt of the review already bound. Where it cannot be had, the
    investigation is owed, with why, and nothing is made."""
    from relay.ingest import approvals, calls, reviews, runs

    async with pool.connection() as connection:
        row = await row_of(connection, project, challenge)
        now = await investigation_of(connection, row)
    if row["state"] != OPEN:
        raise Refused(f"challenge {challenge} is {row['state']}: there is nothing to investigate")
    if now["state"] == "answered":
        raise Refused(f"challenge {challenge} has been answered by the review bound to it")
    # Whom the Product Owner's words go to is the Product Owner's to say, with the
    # passphrase, when they challenge: not anyone's who runs this (I-9-B1.5).
    wanted = row["provider"]
    if wanted is None:
        raise Refused(
            f"challenge {challenge} names no counterpart: the Product Owner names one when "
            "they challenge, with --provider"
        )
    if provider is not None and provider != wanted:
        raise Refused(
            f"challenge {challenge} is to be put to {wanted}, as the Product Owner said: "
            f"not to {provider}"
        )
    if row["review_id"] is not None:
        if now["state"] == "not reviewed":
            raise Refused(f"the review bound to challenge {challenge} ended: {now['why']}")
        try:
            again = await reviews.again(
                pool, reviewers, project=project, review=str(row["review_id"]), retry=True,
                with_=wanted, installation_requires=installation_requires, by=by,
            )  # fmt: skip
        except Refused as refused:
            return {"challenge": challenge, "investigation": {**now, "why": str(refused)}}
        async with pool.connection() as connection:
            return {"challenge": challenge, "review": again,
                    "investigation": await investigation_of(connection, row)}  # fmt: skip
    run = await runs.read(pool, str(row["run_id"]))
    assert run is not None
    codex = reviewers.get("codex", "no means of a Codex review were given")
    try:
        reviews.routed(
            run["configuration"]["collaboration"], installation_requires, wanted,
            codex if isinstance(codex, str) else None,
        )  # fmt: skip
    except reviews.Blocked as blocked:
        return {
            "challenge": challenge,
            "investigation": await _owe(pool, row["challenge_id"], str(blocked)),
        }
    async with pool.connection() as connection:
        approval = await approvals.latest(connection, project, wanted)
    if approval is None or not approval["in_force"]:
        why = f"it needs `relay ingest allow {wanted}`, the Product Owner's to give"
        return {"challenge": challenge, "investigation": await _owe(pool, row["challenge_id"], why)}
    if (
        any(each["version"] == "working" for each in row["counterevidence"])
        and not approval["with_uncommitted"]
    ):
        why = f"it cites uncommitted source: it needs `relay ingest allow {wanted} --with-uncommitted`"
        return {"challenge": challenge, "investigation": await _owe(pool, row["challenge_id"], why)}

    async def bind(connection: Connection, review: uuid.UUID) -> None:
        bound = await _rows(
            connection,
            # Still open, at the revision this was prepared from: a resolution made
            # meanwhile ends it here, before anything is sent (I-9-B1.5).
            "UPDATE ingest_challenges SET review_id = %s, investigation = %s WHERE "
            "challenge_id = %s AND review_id IS NULL AND state = 'open' AND revision = %s "
            "RETURNING challenge_id",
            review,
            Jsonb({"state": "bound"}),
            row["challenge_id"],
            row["revision"],
        )
        if not bound:
            raise Refused(
                f"challenge {challenge} was resolved or put to a review meanwhile: nothing was sent"
            )

    try:
        made = await reviews.start(
            pool, reviewers, project=project, run=str(row["run_id"]), named=[str(row["claim_id"])],
            with_=wanted, installation_requires=installation_requires, by=by, created=bind,
            challenge=decision_of(row),
        )  # fmt: skip
    except calls.NeedsDecision as needed:
        return {
            "challenge": challenge,
            "investigation": await _owe(pool, row["challenge_id"], str(needed)),
        }
    except Refused as refused:
        return {
            "challenge": challenge,
            "investigation": await _owe(pool, row["challenge_id"], str(refused)),
        }
    async with pool.connection() as connection:
        fresh = await row_of(connection, project, challenge)
        return {"challenge": challenge, "review": made,
                "investigation": await investigation_of(connection, fresh)}  # fmt: skip


async def listed(pool: Pool, project: str, open_only: bool = False) -> list[dict[str, Any]]:
    async with pool.connection() as connection, connection.transaction():
        await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = await _rows(
            connection,
            "SELECT * FROM ingest_challenges WHERE project_id = %s AND (NOT %s OR state = 'open') "
            "ORDER BY made_at",
            project,
            open_only,
        )
        return [
            {
                "challenge": str(each["challenge_id"]), "claim": str(each["claim_id"]),
                "lineage": str(each["lineage"]), "run": str(each["run_id"]),
                "version": each["version"], "state": each["state"], "revision": each["revision"],
                "because": each["reason"], "counterevidence": each["counterevidence"],
                "investigate": each["investigate"], "settled_by": each["settled_by"],
                "provider": each["provider"], "resolution": each["resolution"],
                "investigation": await investigation_of(connection, each),
                "made_at": each["made_at"].isoformat(),
            }
            for each in rows
        ]  # fmt: skip
