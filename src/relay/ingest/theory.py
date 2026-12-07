"""A published theory (slice I-7): an immutable record of what Relay holds of a project
at one moment, from one ingestion run, with readiness as it was assessed.

A candidate is built from one consistent read of everything it rests on, and validated
with no model. It becomes the project's accepted theory only where its run is of the
trunk, nothing of what it was built from has changed, the accepted version is still the
one it was built against, and the remote's trunk is at its commit. Anything else is
kept as what it was, and the accepted theory is unchanged. A theory is published even
when partial: what is missing is in it."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.application.redaction import Unclassifiable, redact_text
from relay.ingest import (
    behaviours,
    challenges,
    claims,
    projections,
    questions,
    readiness,
    reviews,
    runs,
    verify,
)
from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event

# 4: each claim's challenges, whatever became of them, and what each component's gates
# rest on (I-9-B2.11, I-9-B2.12). Part of what a version is of: the same facts published
# by this Relay make another version than an earlier Relay made (I-9-B3.9).
SCHEMA = "relay.theory/4"
# How the two files are made from a version: what changes them makes another (I-7-B2.5).
RENDERING = "relay.theory-files/2"
THEORY, OVERVIEW = "theory.json", "overview.md"
Hold = Callable[[str], Awaitable[None]]


async def observe_trunk(project: dict[str, Any], root: str) -> dict[str, Any]:
    """Where the remote has the project's trunk, read now. `commit` is None where it
    could not be read: nothing is then said of the trunk (I-7-R3.2)."""
    from relay.git.checkout import resolve_ref  # the lookup the workflow itself makes

    ref = f"refs/heads/{project['trunk']}"
    del root
    try:
        head = await resolve_ref(str(project["repository"]), ref, timeout=20.0)
    except Exception as unreachable:  # noqa: BLE001 - whatever it is, nothing is known of the trunk
        return {"repository": project["repository"], "ref": ref, "commit": None,
                "why": str(unreachable)[:200]}  # fmt: skip
    return {"repository": project["repository"], "ref": ref, "commit": head,
            "why": None if head else "the remote has no such ref"}  # fmt: skip


def settled(commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a theory shows of the project's commands: only what is settled. An execution
    that has not ended, whether one is owed cleanup, and how many uses a grant has had
    change under no lock a publication holds, and are not part of it (I-7-B2.7)."""
    return [
        {**each,
         "grant": None if each["grant"] is None
         else {name: value for name, value in each["grant"].items() if name != "used"},
         "executions": [
             {name: value for name, value in execution.items() if name != "cleanup_owed"}
             for execution in each["executions"] if execution["state"] == "ended"
         ]}
        for each in commands
    ]  # fmt: skip


async def _inputs(connection: Connection, run: uuid.UUID) -> dict[str, Any]:
    """Everything a candidate rests on, read in this transaction: times in UTC, whatever
    the session's (I-7-B2.10)."""
    await connection.execute("SET LOCAL TIME ZONE 'UTC'")
    found = await claims._read(connection, run)
    record = await (
        await connection.execute("SELECT * FROM ingestion_runs WHERE run_id = %s", (run,))
    ).fetchone()
    assert record is not None
    rows = await (
        await connection.execute(
            "SELECT path, version, state, kind, content FROM ingest_inventory WHERE run_id = %s "
            "ORDER BY path",
            (run,),
        )
    ).fetchall()
    gaps = await (
        await connection.execute(
            "SELECT directory, reason FROM ingest_gaps WHERE run_id = %s ORDER BY position", (run,)
        )
    ).fetchall()
    listed = await verify.listing(connection, run)
    exports = {
        each["identity"]: each["manifest"]
        for each in await (
            await connection.execute(
                "SELECT identity, manifest FROM ingest_verify_exports WHERE run_id = %s", (run,)
            )
        ).fetchall()
    }
    handoff = await (
        await connection.execute(
            "SELECT * FROM ingest_handoff_checks WHERE run_id = %s ORDER BY checked_at DESC LIMIT 1",
            (run,),
        )
    ).fetchone()
    acknowledged = await (
        await connection.execute(
            "SELECT event_id, payload FROM events WHERE project_id = %s "
            "AND event_type = 'behaviour.integrated' AND payload->>'push_acknowledged' = 'true' "
            "ORDER BY sequence DESC LIMIT 1",
            (record["project_id"],),
        )
    ).fetchone()
    # A refresh is built with the theory it refreshes, which is immutable (I-8).
    baseline = None
    if record["refreshes"] is not None:
        if record["refresh_state"] != "carried":
            raise Refused(
                "this refresh run's carry has not finished: `relay ingest refresh --resume "
                f"{record['run_id']}` finishes it"
            )
        row = await (
            await connection.execute(
                "SELECT theory_id, version, run_id, content FROM ingest_theories WHERE theory_id = %s",
                (record["refreshes"],),
            )
        ).fetchone()
        assert row is not None
        baseline = dict(row)
    return {
        "baseline": baseline,
        "found": found,
        "run": {**dict(record), "rows": [dict(each) for each in rows], "gaps": [dict(each) for each in gaps]},
        "commands": settled(listed["commands"]),
        "exports": exports,
        "handoff": None if handoff is None else {
            "check": str(handoff["check_id"]), "commit": handoff["commit_hash"],
            "findings": handoff["findings"], "remote_commit": handoff["remote_commit"],
            "configuration_digest": handoff["configuration_digest"],
            "checked_at": handoff["checked_at"].isoformat(),
            "valid_until": handoff["valid_until"].isoformat(),
            "in_time": None,
        },
        "acknowledged": None if acknowledged is None else {
            "event": str(acknowledged["event_id"]), "revision": acknowledged["payload"].get("revision"),
            "trunk": acknowledged["payload"].get("trunk"),
        },
    }  # fmt: skip


def identity_of(inputs: dict[str, Any]) -> str:
    """A digest of everything a candidate was built from: the run and its claims
    revision, every verification of it, its handoff check, what its integration rests
    on, and the version of the rules. The same inputs are the same version (I-7.1)."""
    found, run = inputs["found"], inputs["run"]
    said = {
        "rules": readiness.RULES,
        "schema": SCHEMA,
        "rendering": RENDERING,
        "run": str(run["run_id"]),
        "forgotten": run["forgotten_at"] is not None,
        "claims_revision": found["claims_revision"],
        "claims_digest": found["revisions"][-1]["digest"] if found["revisions"] else None,
        # The Product Owner's challenges, each with its revision (I-9, C-6).
        "challenges": challenges.as_identity(found),
        # Every fact a theory shows of a command and its executions: whatever of them
        # changes makes another version (I-7-B1.6).
        "commands": inputs["commands"],
        "exports": sorted(inputs["exports"]),
        "handoff": None if inputs["handoff"] is None else inputs["handoff"]["check"],
        "acknowledged": inputs["acknowledged"],
        "refreshes": None if inputs["run"]["refreshes"] is None
        else [str(inputs["run"]["refreshes"]), inputs["run"]["refreshes_identity"]],
    }  # fmt: skip
    return hashlib.sha256(json.dumps(said, sort_keys=True, default=str).encode()).hexdigest()


def built(inputs: dict[str, Any], at: Any) -> dict[str, Any]:
    """The content of a candidate, from what was read. Nothing else is asked."""
    found, run = inputs["found"], inputs["run"]
    everything = claims.shown(found)
    shown_behaviours = behaviours.shown(found, everything)
    asked = questions.shown(found)
    standing = reviews.standing(found)
    baseline = inputs.get("baseline")
    verified_before: dict[str, dict[str, Any]] = {}
    if baseline is not None:
        before = baseline["content"]
        # A carried claim's review standing is history: of what that review was given,
        # at the baseline. It is shown, and its disputes count; it reviews nothing here
        # (I-8-R1.3).
        old_standing = before.get("review_standing", {})
        for claim in everything:
            if claim["carried_from"] and claim["lifecycle"] == "current":
                for each in old_standing.get(claim["carried_from"], []):
                    if each.get("challenge"):
                        continue  # a challenge is of the lineage, and read as it is now
                    # Of the snapshot it was given at: a standing already history keeps
                    # its own, through every refresh (I-8-B1.12).
                    standing.setdefault(claim["claim"], []).append(
                        {
                            **each,
                            "historical": each.get("historical")
                            or f"of the baseline, at {before['snapshot']['commit']}",
                        }
                    )
        # Where each component was last verified: shown, earning nothing here (D-37).
        for each in before["readiness"]["components"]:
            if each["verified"]["holds"] and each.get("baseline"):
                verified_before[each["component"]] = {
                    "snapshot": {"run": before["run"], "commit": before["snapshot"]["commit"]},
                    "executions": each["baseline"]["executions"],
                    "earns": "nothing at this snapshot: verification is of the commit it ran against",
                }
            elif each.get("verified_at"):
                # Verified before the baseline, and only reported there: still where it
                # was last verified (I-8-B1.12).
                verified_before[each["component"]] = each["verified_at"]
    handoff = inputs["handoff"]
    if handoff is not None:
        handoff = {**handoff, "in_time": datetime.fromisoformat(handoff["valid_until"]) >= at
                   # The check saw the remote's trunk at this run's commit (I-7-B1.12).
                   and handoff["remote_commit"] == run["commit_hash"]
                   and handoff["commit"] == run["commit_hash"]}  # fmt: skip
    assessed = readiness.assess(
        run=run, claims_shown=everything, shown_behaviours=shown_behaviours,
        questions_shown=asked, standing=standing, commands=inputs["commands"],
        exports=inputs["exports"],
        handoff=handoff if handoff and handoff["in_time"] else None,
        acknowledged_integration=inputs["acknowledged"],
        verified_before=verified_before,
    )  # fmt: skip
    nothing_inferred = [
        each["behaviour"] for each in shown_behaviours
        if not any(part["kind"] == "outcome" and part["state"] == behaviours.INFERRED for part in each["parts"])
    ]  # fmt: skip
    return {
        "schema": SCHEMA,
        "project": run["project_id"],
        "run": str(run["run_id"]),
        "snapshot": {"commit": run["commit_hash"], "branch": run["branch"],
                     "of_the_projects_trunk": run["on_trunk"],
                     "with_uncommitted_source": run["include_dirty"],
                     "scopes": run["configuration"]["scopes"] or ["the whole checkout"]},
        "claims_revision": found["claims_revision"],
        "generated_at": at.isoformat(),
        # What it refreshes, and what changed since (I-8).
        "refreshed_from": None if baseline is None else {
            "theory": str(baseline["theory_id"]), "version": baseline["version"],
            "run": str(baseline["run_id"]), "commit": baseline["content"]["snapshot"]["commit"],
            "changed": run["refresh"]["summary"]["changed"],
            "affected_components": run["refresh"]["summary"]["affected_components"],
            "wide": run["refresh"]["summary"]["wide"],
        },
        "claims": everything,
        "behaviours": shown_behaviours,
        "questions": asked,
        "review_standing": standing,
        "reviews": reviews.shown(found),
        # Every round as it went, and every response revision (I-9, C-3).
        "review_history": reviews.history(found),
        # Every challenge of the Product Owner's, open or resolved (I-9-B2.11).
        "challenge_history": challenges.history(found),
        "verification": inputs["commands"],
        "readiness": {**assessed, "assessed_at": at.isoformat(), "handoff_check": handoff,
                      "integration": inputs["acknowledged"]},
        "not_known": {
            "not_listed_by_the_run": [f"{each['directory']}: {each['reason']}" for each in run["gaps"]],
            "questions_with_no_decision": [each["question"] for each in asked if each["decision"] is None],
            "claims_not_reviewed": sorted(
                each["claim"] for each in everything
                # A historical acceptance reviewed what it was given at its own snapshot,
                # not this one (I-8-B1.12).
                if not any(about["standing"] == "accepted by a reviewer" and not about.get("historical")
                           for about in standing.get(each["claim"], []))
            ),
            "behaviours_with_no_inferred_outcome": nothing_inferred,
            # A part with nothing under it is a gap, and is said as one (I-7-R2.3).
            "parts_with_nothing_under_them": [
                f"{each['behaviour']} {part['kind']} {part['position']}"
                for each in shown_behaviours for part in each["parts"]
                if part["state"] == behaviours.NOTHING
            ],
            "observed": "nothing: no execution is related to a behaviour",
            **({} if baseline is None else {
                "stale": sorted(c["claim"] for c in everything if c["lifecycle"] == "stale"),
                "impact_unknown": sorted(c["claim"] for c in everything if c.get("impact") and c["lifecycle"] != "stale"),
                "neighbours": "downstream impact beyond recorded relations is not known",
                "generated_interfaces": "not recognised: a generated file is whatever kind it is classified as",
            }),
        },
    }  # fmt: skip


async def validated(
    connection: Connection,
    inputs: dict[str, Any],
    content: dict[str, Any],
    secrets: tuple[str, ...],
) -> list[tuple[str, str]]:
    """Why a candidate cannot be a theory, with no model asked: each as a code, which is
    kept, and what the operator is told, which is not, since it may name a path or a
    claim (I-7-B2.6). None of these is that it is partial (I-7 section 1)."""
    run, found = inputs["run"], inputs["found"]
    why: list[tuple[str, str]] = []
    if run["state"] != "published":
        why.append(("the run is not published", f"the run is {run['state']}, and not published"))
    if run["forgotten_at"] is not None and run["include_dirty"]:
        why.append(("the run was forgotten",
                    "the run was forgotten: what it kept of uncommitted source is gone"))  # fmt: skip
    known = {each["claim"] for each in content["claims"]}
    rows = {each["path"]: each for each in run["rows"]}
    for claim in content["claims"]:
        for cited in claim["citations"]:
            if cited.get("stale"):
                continue  # history, of the snapshot where it was checked (I-8-R1.2)
            row = rows.get(cited["path"])
            if row is None or row["content"] != cited["content"]:
                why.append(("a citation is not of what the run has",
                            f"claim {claim['claim']} cites {cited['path']} as the run does not have it"))  # fmt: skip
                continue
            data = await claims._content(connection, run, {**row, "version": cited["version"]})
            if isinstance(data, str):
                why.append(("a cited file could not be read",
                            f"claim {claim['claim']}: {cited['path']}: {data}"))  # fmt: skip
            elif cited["lines"] and cited["lines"][1] > claims.lines_of(data):
                why.append(("cited lines are not there",
                            f"claim {claim['claim']} cites lines of {cited['path']} that are not there"))  # fmt: skip
    for relation in found["relations"]:
        if (
            relation["type"] == "contradicts"
            and not {str(relation["source_claim"]), str(relation["target_claim"])} <= known
        ):
            why.append(("a contradiction has an end that is not in it",
                        "a recorded contradiction has an end that is not in the theory"))  # fmt: skip
    for behaviour in content["behaviours"]:
        for part in behaviour["parts"]:
            if any(each["claim"] not in known for each in part["claims"]):
                why.append(("a behaviour rests on a claim that is not in it",
                            f"behaviour {behaviour['behaviour']} rests on a claim that is not in the theory"))  # fmt: skip
    whole = json.dumps(content, sort_keys=True, default=str)
    try:
        if redact_text(whole, secrets) != whole:
            why.append(("it holds a value that is known to be secret",
                        "it holds a value that is known to be secret"))  # fmt: skip
    except Unclassifiable:
        why.append(("redaction could not classify something in it",
                    "redaction could not classify something in it"))  # fmt: skip
    return why


def overview(content: dict[str, Any], version: int | None) -> bytes:
    """The theory for a person: made from the stored version alone."""
    said = [
        f"# Project theory of {content['project']}",
        "",
        (
            f"Version {version if version is not None else 'not accepted'}, schema `{content['schema']}`, "
            f"from run `{content['run']}` at commit `{content['snapshot']['commit']}`, generated at "
            f"{content['generated_at']}."
        ),
        "",
        (
            "This is what Relay holds, with what it rests on. Nothing in it was observed by "
            "running a behaviour. A reviewer's acceptance verifies nothing. Readiness is by "
            "component, and is not a grade of the repository."
        ),
        "",
        (
            f"{len(content['claims'])} claim(s), {len(content['behaviours'])} behaviour(s), "
            f"{len(content['questions'])} question(s)."
        ),
        "",
        "## Readiness, by component",
        "",
    ]
    for each in content["readiness"]["components"]:
        levels = ", ".join(
            name.replace("_", " ") for name in ("discovered", "verified", "maintenance_ready")
            if each[name]["holds"]
        ) or "none"  # fmt: skip
        said.append(f"- `{claims._plain(each['component'])}`: {levels}")
        for name in ("discovered", "verified", "maintenance_ready"):
            for gate in each[name]["gates"]:
                if not gate["holds"]:
                    said.append(f"  - not {name.replace('_', ' ')}: {claims._plain(gate['gate'])}. "
                                f"{claims._plain(gate['why_not'] or '')}")  # fmt: skip
                    break
    said += ["", "## For investigation", ""]
    marked = [
        (behaviour, part) for behaviour in content["behaviours"] for part in behaviour["parts"]
        if part["differs_from_a_confirmed_rule"]
    ]  # fmt: skip
    for behaviour, part in marked:
        said.append(
            f"- `{claims._plain(behaviour['component'])}`, {part['kind']} {part['position']}: the "
            "implementation differs from a rule the Product Owner confirmed (decision "
            f"`{part['intent']['decision']}`, claim `{part['intent']['claim']}`). Both claims "
            "are kept, each with its own evidence."
        )
        stated = {each["claim"]: each["statement"] for each in content["claims"]}
        for otherwise in part["a_document_says_otherwise"]:
            for side in ("inferred", "document"):
                # What each says, so that a reader can tell the two rules apart (I-7-B1.14).
                confirmed = (
                    " (the rule confirmed)"
                    if otherwise[side]["claim"] == part["intent"]["claim"]
                    else ""
                )
                said.append(
                    f"  - {side}{confirmed}: claim `{otherwise[side]['claim']}` says "
                    f'"{claims._plain(stated.get(otherwise[side]["claim"], ""))}", citing '
                    + ", ".join(f"`{cited}`" for cited in otherwise[side]["citations"])
                )
    if not marked:
        said.append("Nothing is marked for investigation.")
    said += ["", "## Not known", ""]
    for name, value in content["not_known"].items():
        count = len(value) if isinstance(value, list) else value
        said.append(f"- {name.replace('_', ' ')}: {count}")
    return ("\n".join(said) + "\n").encode()


def files_of(content: dict[str, Any], version: int | None) -> dict[str, bytes]:
    whole = {**content, "version": version}
    return {
        THEORY: (json.dumps(whole, indent=2, sort_keys=True, default=str) + "\n").encode(),
        OVERVIEW: overview(content, version),
    }


async def accepted_of(connection: Connection, project: str) -> dict[str, Any] | None:
    row = await (
        await connection.execute(
            "SELECT t.* FROM ingest_accepted_theory a JOIN ingest_theories t USING (theory_id) "
            "WHERE a.project_id = %s",
            (project,),
        )
    ).fetchone()
    return dict(row) if row else None


async def publish(
    pool: Pool, project: str, run: str, *, secrets: tuple[str, ...] = (), hold: Hold | None = None,
    observe: Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]] = observe_trunk,
) -> dict[str, Any]:  # fmt: skip
    """Publish a run's theory: build a candidate, validate it, and accept it where it
    may be accepted. What came of it, and the theory the project has accepted now."""

    async def at(point: str) -> None:
        if hold is not None:
            await hold(point)

    try:
        identity = uuid.UUID(run)
    except ValueError:
        raise Refused(f"there is no ingestion run {run}") from None
    # A failing baseline's question is derived first, in a transaction of its own: so
    # that publication does not change what it is about to read (I-7-R3.5).
    async with pool.connection() as connection, connection.transaction():
        await runs._lock(connection, project)
        # The run is this project's before anything of it is read (I-7-B2.11).
        whose = await (
            await connection.execute(
                "SELECT project_id FROM ingestion_runs WHERE run_id = %s", (identity,)
            )
        ).fetchone()
        if whose is None or whose["project_id"] != project:
            raise Refused(f"{project} has no ingestion run {run}")
        before = await _inputs(connection, identity)
        if await derive_baselines(connection, before):
            now = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
            assert now is not None
            await claims._revise(
                connection,
                identity,
                before["found"]["claims_revision"] + 1,
                "decision",
                None,
                now["at"],
            )
    async with pool.connection() as connection:
        await connection.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            inputs = await _inputs(connection, identity)
            based_on = await accepted_of(connection, project)
            now = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
            assert now is not None
            content = built(inputs, now["at"])
            reasons = await validated(connection, inputs, content, secrets)
            the_project = await (
                await connection.execute("SELECT * FROM projects WHERE project_id = %s", (project,))
            ).fetchone()
            assert the_project is not None
        finally:
            await connection.execute("ROLLBACK")
    input_identity = identity_of(inputs)
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()
    await at("built")
    codes = [code for code, _ in reasons]
    async with pool.connection() as connection, connection.transaction():
        # Under the lock every writer of a candidate's inputs takes (I-7-R3.3); and the
        # remote is read under it, so that what it said is of this moment (I-7-B2.7).
        await runs._lock(connection, project)
        observed = await observe(dict(the_project), str(inputs["run"]["root"]))
        answered = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
        assert answered is not None
        observed = {**observed, "answered_at": answered["at"].isoformat()}
        same = await (
            await connection.execute(
                "SELECT * FROM ingest_theories WHERE project_id = %s AND input_identity = %s "
                "AND state = 'accepted'",
                (project, input_identity),
            )
        ).fetchone()
        if same is not None and not codes:
            made = dict(same)  # the same inputs are the same version
        else:
            again = identity_of(await _inputs(connection, identity))
            current = await accepted_of(connection, project)
            run_now = inputs["run"]
            # What is kept of a refusal is its codes: the operator is told the rest.
            state, why = "accepted", list(codes)
            abandoned = await (
                await connection.execute(
                    "SELECT abandoned_at FROM ingestion_runs WHERE run_id = %s", (identity,)
                )
            ).fetchone()
            if codes:
                state = "failed"
            elif abandoned is not None and abandoned["abandoned_at"] is not None:
                # Abandoned while it was built: nothing of the run is accepted (C-9).
                state, why = "superseded", ["its run was abandoned"]
            elif again != input_identity:
                state, why = "superseded", ["what it was built from changed before it was accepted"]
            elif (None if current is None else current["theory_id"]) != (
                None if based_on is None else based_on["theory_id"]
            ):
                state, why = "superseded", ["another theory was accepted while this was built"]
            elif run_now["refreshes"] is not None and not run_now["refresh"]["baseline"].get(
                "was_accepted"
            ):
                # From a version that was not the accepted one: a theory of comparison,
                # never the project's (I-8-R2.1).
                state, why = (
                    "not_from_the_accepted_version",
                    ["it refreshes a version that was not the accepted one when it began"],
                )
            elif (
                run_now["refreshes"] is not None
                and (None if current is None else current["theory_id"]) != run_now["refreshes"]
            ):
                # The version it refreshes is no longer the accepted one: what displaced it
                # may hold the owner's later word, which this does not (I-8-R2.1).
                state, why = (
                    "baseline_displaced",
                    [
                        (
                            "the version it refreshes is no longer the accepted one: reconcile it "
                            f"with `relay ingest refresh --resume {run} --reconcile`"
                        )
                    ],
                )
            elif not run_now["on_trunk"]:
                state, why = (
                    "not_of_the_trunk",
                    [
                        (
                            "its run is not of the project's trunk: it is a theory of its own "
                            "snapshot, and is not the project's accepted one"
                        )
                    ],
                )
            elif observed["commit"] != run_now["commit_hash"]:
                state, why = "trunk_not_established", [
                    "the remote's trunk could not be read" if observed["commit"] is None
                    else f"the remote's trunk is at {observed['commit']}, and not at this run's commit"
                ]  # fmt: skip
            elif (
                current is not None
                and current["content"]["snapshot"]["commit"] == run_now["commit_hash"]
            ):
                # Two runs of one commit: the later pin is the later observation.
                earlier = await (
                    await connection.execute(
                        "SELECT (SELECT recorded_at FROM ingestion_runs WHERE run_id = %s) < "
                        "(SELECT recorded_at FROM ingestion_runs WHERE run_id = %s) AS older",
                        (identity, current["run_id"]),
                    )
                ).fetchone()
                if earlier is not None and earlier["older"]:
                    state, why = "superseded", ["a later run of this commit is already accepted"]
            version = None
            if state == "accepted":
                row = await (
                    await connection.execute(
                        "SELECT coalesce(max(version), 0) + 1 AS next FROM ingest_theories "
                        "WHERE project_id = %s",
                        (project,),
                    )
                ).fetchone()
                assert row is not None
                version = row["next"]
            files = files_of(content, version) if state == "accepted" else {}
            if state == "failed":
                # What validation refused is not kept: only that it was, and why (I-7-B1.5).
                content = {name: content[name] for name in ("schema", "project", "run")} | {
                    "withheld": "this candidate failed validation, and its content is not kept"
                }
            inserted = await (
                await connection.execute(
                    "INSERT INTO ingest_theories (theory_id, project_id, run_id, version, state, "
                    "input_identity, based_on, content, digest, reasons, trunk_observation, files) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                    (uuid.uuid7(), project, identity, version, state, input_identity,
                     None if based_on is None else based_on["theory_id"],
                     Jsonb(json.loads(json.dumps(content, default=str))), digest, Jsonb(why),
                     Jsonb(observed),
                     Jsonb({name: projections.digest(data) for name, data in files.items()})),
                )
            ).fetchone()  # fmt: skip
            assert inserted is not None
            made = dict(inserted)
            if state == "accepted":
                await connection.execute(
                    "INSERT INTO ingest_accepted_theory (project_id, theory_id) VALUES (%s, %s) "
                    "ON CONFLICT (project_id) DO UPDATE SET theory_id = EXCLUDED.theory_id",
                    (project, made["theory_id"]),
                )
            await append_event(
                connection, project,
                "ingest.theory.published" if state == "accepted" else "ingest.theory.not_accepted",
                subject_id=str(made["theory_id"]),
                payload={"theory": str(made["theory_id"]), "run": run, "version": version,
                         "state": state, "reasons": why, "digest": digest,
                         "input_identity": input_identity},
            )  # fmt: skip
            if state == "accepted":
                # Section 9's assessment, by reference: the theory and the digest of the
                # assessment it keeps, never the assessment itself (C-9).
                await append_event(
                    connection, project, "ingest.readiness.assessed",
                    subject_id=str(made["theory_id"]),
                    payload={"theory": str(made["theory_id"]), "version": version,
                             "assessment": hashlib.sha256(json.dumps(
                                 content["readiness"], sort_keys=True, default=str).encode()).hexdigest()},
                )  # fmt: skip
    await at("accepted")
    # Which version these inputs made, and which is accepted now: two facts, which a
    # replay of an older publication shows to differ (I-7-B3.8).
    async with pool.connection() as connection:
        now_accepted = await accepted_of(connection, project)
    return {
        "accepted_now": None if now_accepted is None else {
            "version": now_accepted["version"], "theory": str(now_accepted["theory_id"]),
            "run": str(now_accepted["run_id"]),
        },
        "theory": str(made["theory_id"]), "state": made["state"], "version": made["version"],
        "reasons": made["reasons"], "digest": made["digest"], "run": run,
        "trunk": made["trunk_observation"],
        # For the operator, now: what each refusal was about. Not kept.
        "details": [detail for _, detail in reasons],
    }  # fmt: skip


async def derive_baselines(connection: Connection, inputs: dict[str, Any]) -> bool:
    """Make the question of each reproducible failing baseline that has none: of that
    command, that export, that runtime and that result. Whether any was made."""
    made = False
    for command in inputs["commands"]:
        about = readiness.history_of(command)
        if about["history"] != "reproducible" or not about["failing"]:
            continue
        if (command.get("grant") or {}).get("standing") == "withdrawn":
            continue  # it holds nothing up, and is not asked about (I-7-B3.7)
        counts = (about["report"] or {}).get("counts")
        _, new = await questions._make(
            connection, inputs["found"], kind="baseline", key=about["key"],
            subject={"key": about["key"], "command": command["command"], "export": about["export"],
                     "timeout_seconds": about["timeout_seconds"], "image": about["image"],
                     "argv": command["argv"], "directory": command["directory"],
                     "report": about["report"], "executions": about["qualifying"]},
            prompt=f"The baseline of {json.dumps(command['argv'])} in {command['directory']} fails "
                   f"the same way each time ({json.dumps(counts)}). Is that a known limitation "
                   "that maintenance work can go on with?",
            reason="its executions agree, and they fail: only the Product Owner can say "
                   "whether work may proceed on that baseline",
            consequence="the component is not verified while this is not accepted",
            scopes=[command["directory"]], priority=questions.CONFLICT, by="relay",
        )  # fmt: skip
        made = made or new
    return made


async def project_files(
    pool: Pool, project: str, secrets: tuple[str, ...] = (), hold: Hold | None = None
) -> dict[str, Any]:
    """Write the accepted theory's two files, from the pointer and nothing else: the
    version that is accepted now, whoever asks and whenever (I-7-R2.3). They are written
    in the checkout the accepted run is of, wherever the command was run, and only if
    that is still that project's checkout (I-7-B1.3). The publication lock is held from
    the read of the pointer until both files are written: a slower writer cannot put an
    older version over a newer (I-7-B1.4). Each file is written over nothing or over
    something Relay wrote; a person's edit is kept, and said. A version that holds what
    is now known to be secret is not written (I-7-B1.5)."""
    async with pool.connection() as connection:
        before = await accepted_of(connection, project)
    if before is None:
        return {"version": None, "files": {}}
    found = await runs.read(pool, str(before["run_id"]))
    assert found is not None
    try:
        source = await runs.source_of(pool, runs.Asked(Path(found["root"]), project=project))
    except Refused as refused:
        return {"version": before["version"], "files": {}, "note": f"not written: {refused}"}
    if str(source.root) != found["root"]:
        return {"version": before["version"], "files": {},
                "note": f"not written: the run is of the checkout at {found['root']}, and what "
                        f"is there now is inside the checkout at {source.root}"}  # fmt: skip
    if hold is not None:
        await hold("before the files")
    async with pool.connection() as connection, connection.transaction():
        await runs._lock(connection, project)
        accepted = await accepted_of(connection, project)
        assert accepted is not None
        if accepted["run_id"] != before["run_id"]:
            # Another run's version was accepted meanwhile: its checkout is the one it is
            # written in, by whoever accepted it (I-7-B2.4).
            return {"version": accepted["version"], "files": {},
                    "note": "not written here: a version of another run was accepted meanwhile"}  # fmt: skip
        ours = await (
            await connection.execute(
                "SELECT files FROM ingest_theories WHERE project_id = %s AND files IS NOT NULL",
                (project,),
            )
        ).fetchall()
        files = files_of(accepted["content"], accepted["version"])
        said: dict[str, str] = {}
        for data in files.values():
            try:
                clean = redact_text(data.decode(), secrets) == data.decode()
            except Unclassifiable:
                clean = False
            if not clean:
                return {"version": accepted["version"], "files": {},
                        "note": "not written: the accepted version holds a value that is now "
                                "known to be secret. Publish a run that does not"}  # fmt: skip
        try:
            place = projections.Place(source.root, source.identity)
        except projections.Boundary as refused:
            raise runs.BoundaryRefused(str(refused)) from None
        with place:
            held = place.knowledge()
            for name, data in files.items():
                # Every form Relay has written of this file, however it was rendered.
                written = {
                    digest for each in ours for key, digest in each["files"].items()
                    if key == name or key.startswith(name + "#")
                }  # fmt: skip
                made = projections.digest(data)
                if made not in written:
                    # Rendered anew for this version: recorded as Relay's, and committed,
                    # before the file is replaced. A crash between the two leaves a file
                    # Relay knows to be its own (I-7-B2.5, I-7-B3.6).
                    async with pool.connection() as recording:
                        await recording.execute(
                            "UPDATE ingest_theories SET files = files || "
                            "jsonb_build_object(%s::text, %s::text) WHERE theory_id = %s",
                            (f"{name}#{made[:16]}", made, accepted["theory_id"]),
                        )
                left = projections.advance(held, name, data, written | {made})
                said[name] = "at this version" if left is None else left
    return {"version": accepted["version"], "theory": str(accepted["theory_id"]), "files": said,
            "in": str(source.root)}  # fmt: skip


# The handoff check, and whether an assessment still applies.

VALID_FOR_HOURS = 24
ROLES_OF_THE_PATH = ("analyst", "verifier", "builder")
GATE_ROLES = ("qa", "sentinel")


def established_by(findings: list[Any], project: str) -> dict[str, dict[str, Any]]:
    """What `relay doctor` found, as the prerequisites of maintenance work, one at a
    time: each established, or not, with what was seen. A pass with no eligible worker
    is a prerequisite met and a route not established (I-7.6, I-7-R2.1)."""

    def of(*named: str, roles: tuple[str, ...] = ()) -> dict[str, Any]:
        mine = [
            each for each in findings
            if each.what in named
            or any(each.what in (f"a worker for the {role}", f"the bounds of a {role}",
                                 f"the {role}'s definition") for role in roles)
        ]  # fmt: skip
        wanted = len(named) + 3 * len(roles)
        failing = [f"{each.what}: {each.saw}" for each in mine if not each.ok]
        missing = wanted - len(mine)
        return {
            "established": not failing and missing <= 0,
            "saw": [f"{each.what}: {each.saw}" for each in mine],
            "why_not": "; ".join(failing)
            or (f"{missing} of what it needs was not looked at" if missing > 0 else None),
        }

    return {
        "workspace": of("the installation's settings", "Git", "Docker", "the oracle's image"),
        "worker_route": of("the Claude CLI", roles=ROLES_OF_THE_PATH),
        "gates": of(roles=GATE_ROLES),
        "trunk_can_be_read": of(f"the repository of {project}"),
    }


async def handoff_check(
    pool: Pool, project: str, run: str, findings: list[Any], configuration: dict[str, Any],
    observe: Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]] = observe_trunk,
) -> dict[str, Any]:  # fmt: skip
    """Record the non-mutating check before maintenance work: what was established, on
    what configuration, where the remote has the trunk, and until when it is good. It
    makes no commit, pushes nothing and starts no worker. It does not establish that
    this installation may integrate: only an acknowledged push does (I-7-R3.1)."""
    found = await runs.read(pool, run)
    if found is None or found["project_id"] != project:
        raise Refused(f"{project} has no ingestion run {run}")
    async with pool.connection() as connection:
        the_project = await (
            await connection.execute("SELECT * FROM projects WHERE project_id = %s", (project,))
        ).fetchone()
    assert the_project is not None
    observed = await observe(dict(the_project), str(found["root"]))
    established = established_by(findings, project)
    if observed["commit"] is None:
        established["trunk_can_be_read"] = {
            "established": False, "saw": [], "why_not": f"the remote's trunk could not be read: {observed['why']}",
        }  # fmt: skip
    digest = hashlib.sha256(
        json.dumps(configuration, sort_keys=True, default=str).encode()
    ).hexdigest()
    async with pool.connection() as connection, connection.transaction():
        await runs._lock(connection, project)
        row = await (
            await connection.execute(
                "INSERT INTO ingest_handoff_checks (check_id, run_id, project_id, commit_hash, "
                "findings, configuration_digest, remote_commit, valid_until) VALUES "
                "(%s, %s, %s, %s, %s, %s, %s, clock_timestamp() + make_interval(hours => %s)) "
                "RETURNING *",
                (uuid.uuid7(), found["run_id"], project, found["commit_hash"], Jsonb(established),
                 digest, observed["commit"], VALID_FOR_HOURS),
            )
        ).fetchone()  # fmt: skip
        assert row is not None
        await append_event(
            connection, project, "ingest.handoff.checked", subject_id=str(row["check_id"]),
            payload={"check": str(row["check_id"]), "run": run,
                     "established": {name: each["established"] for name, each in established.items()},
                     "remote_commit": observed["commit"]},
        )  # fmt: skip
    return {
        "check": str(row["check_id"]), "run": run, "commit": found["commit_hash"],
        "remote_commit": observed["commit"], "established": established,
        "integration": "not established by this check: only an acknowledged push to the trunk is",
        "checked_at": row["checked_at"].isoformat(), "valid_until": row["valid_until"].isoformat(),
    }  # fmt: skip


async def applies_now(
    pool: Pool, accepted: dict[str, Any], *, observed: dict[str, Any],
    configuration: dict[str, Any] | None, worker_route_now: bool | None, at: Any = None,
) -> dict[str, Any]:  # fmt: skip
    """Whether an accepted theory's assessment still applies, read now and written
    nowhere: its handoff check is within its time and is still the run's latest; the
    remote's trunk is at its commit; the configuration is what that check read; and the
    worker route is still there (I-7-R2.2, I-7-R3.2). Each is yes, no or not known."""
    content = accepted["content"]
    check = content["readiness"]["handoff_check"]
    async with pool.connection() as connection:
        now = await (
            await connection.execute(
                "SELECT clock_timestamp() AS at, (SELECT check_id FROM ingest_handoff_checks "
                "WHERE run_id = %s ORDER BY checked_at DESC LIMIT 1) AS latest, "
                "(SELECT configuration_digest FROM ingest_handoff_checks WHERE check_id::text = %s) "
                "AS digest",
                (accepted["run_id"], (check or {}).get("check", "")),
            )
        ).fetchone()
    assert now is not None

    def said(holds: bool | None) -> str:
        return "not known" if holds is None else "yes" if holds else "no"

    digest_now = (
        None if configuration is None
        else hashlib.sha256(json.dumps(configuration, sort_keys=True, default=str).encode()).hexdigest()
    )  # fmt: skip
    facts = {
        "the_trunk_is_at_its_commit": said(
            None
            if observed["commit"] is None
            else observed["commit"] == content["snapshot"]["commit"]
        ),
        "its_handoff_check_is_in_time": said(
            # By the time the assessment itself says it is good until: nothing is written
            # when that time passes, and nothing needs to be. `at` is for tests.
            # Instants, compared as instants, in whatever zone each is written (I-7-B2.10).
            None
            if check is None
            else datetime.fromisoformat(check["valid_until"]) >= (at or now["at"])
        ),
        "its_handoff_check_is_the_latest": said(
            None if check is None else str(now["latest"]) == check["check"]
        ),
        "the_configuration_is_unchanged": said(
            None if check is None or digest_now is None else digest_now == now["digest"]
        ),
        "the_worker_route_is_there": said(worker_route_now),
    }
    return {
        "applies": "yes" if all(each == "yes" for each in facts.values())
        else "no" if "no" in facts.values() else "not known",
        **facts,
        "remote_trunk": observed,
    }  # fmt: skip


async def history(pool: Pool, project: str, limit: int = 20) -> list[dict[str, Any]]:
    """The project's theory versions and the candidates that were not accepted, newest
    first: each with its state, run, commit, when, what it refreshed, and how much of it
    was stale or reanalysed (I-8.7)."""
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT t.theory_id, t.version, t.state, t.run_id, t.made_at, t.reasons, t.content, "
                "(SELECT a.theory_id FROM ingest_accepted_theory a WHERE a.project_id = t.project_id) "
                "AS accepted_now FROM ingest_theories t WHERE t.project_id = %s "
                "ORDER BY t.made_at DESC LIMIT %s",
                (project, limit),
            )
        ).fetchall()
    said = []
    for row in rows:
        content = row["content"]
        not_known = content.get("not_known") or {}
        said.append({
            "theory": str(row["theory_id"]), "version": row["version"], "state": row["state"],
            "accepted_now": row["accepted_now"] == row["theory_id"],
            "run": str(row["run_id"]), "commit": (content.get("snapshot") or {}).get("commit"),
            "made_at": row["made_at"].isoformat(), "reasons": row["reasons"],
            "refreshed_from": None if not content.get("refreshed_from") else {
                "version": content["refreshed_from"]["version"], "commit": content["refreshed_from"]["commit"],
                "changed": len(content["refreshed_from"]["changed"]),
            },
            "stale": len(not_known.get("stale", [])), "impact_unknown": len(not_known.get("impact_unknown", [])),
        })  # fmt: skip
    return said
