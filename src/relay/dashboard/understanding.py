"""The dashboard's Understanding section (I-9, C-1): what Relay holds of the project's
codebase, read from a theory's immutable record, with what happened since kept apart.
It reads, in the caller's read-only transaction, and decides nothing (D-23). What it
returns has been through `mask`: known secrets are masked wherever they appear (D-39)."""

from __future__ import annotations

import os
import shlex
from collections import Counter
from typing import Any

from relay.application.redaction import known_secrets, redact


class Missing(Exception):
    """Something asked for is not there: said with what is."""


SENSITIVE_NAME = "[a path the sensitive-file rules withhold]"


def mask(facts: Any, names: tuple[str, ...] = ()) -> Any:
    """Everything shown, masked of what Relay knows to be secret (D-39), and of the names
    of files the sensitive-file rules withhold, wherever they are written (I-9-B1.8)."""
    masked = redact(facts, known_secrets(os.environ))
    if not names:
        return masked
    longest_first = sorted(set(names), key=len, reverse=True)

    def unnamed(value: Any) -> Any:
        if isinstance(value, str):
            for name in longest_first:
                value = value.replace(name, SENSITIVE_NAME)
            return value
        if isinstance(value, dict):
            return {unnamed(key): unnamed(each) for key, each in value.items()}
        if isinstance(value, (list, tuple)):
            return [unnamed(each) for each in value]
        return value

    return unnamed(masked)


async def sensitive_names(connection: Any, project: str) -> tuple[str, ...]:
    """The paths any run of the project found matching the sensitive-file rules."""
    rows = await _rows(
        connection,
        "SELECT DISTINCT i.path FROM ingest_inventory i JOIN ingestion_runs r USING (run_id) "
        "WHERE r.project_id = %s AND i.reason LIKE '%%sensitive-file rules%%'",
        project,
    )
    return tuple(each["path"] for each in rows)


def component_of(chosen: dict[str, Any], component: str | None) -> None:
    """A component asked for, on any page: one the publication has (I-9-B1.8)."""
    content = (chosen["theory"] or {}).get("content") or {}
    if component is None or "readiness" not in content:
        return
    have = [each["component"] for each in content["readiness"]["components"]]
    if component not in have:
        raise Missing(f"this version has no component {component}; it has: {', '.join(have)}")


def awaiting(question: dict[str, Any]) -> bool:
    """Whether a question is the Product Owner's to answer, by its published state: one
    a refresh reopened keeps its earlier decision, and is open all the same (I-9-B3.11)."""
    if "state" in question:
        return question["state"] in ("open", "reopened")
    return question["decision"] is None


def complete(chosen: dict[str, Any]) -> dict[str, Any] | None:
    """A publication's content where it holds a theory; None for a failed candidate,
    which keeps why and nothing else (I-9-B1.7, I-9-B2.9)."""
    content = (chosen["theory"] or {}).get("content")
    return content if content and "readiness" in content else None


def command(*words: str, project: str) -> str:
    """A command to paste, its project named, each argument quoted by the one rule."""
    return " ".join(shlex.quote(each) for each in (*words, "--project", project))


async def _rows(connection: Any, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(each) for each in await (await connection.execute(sql, args)).fetchall()]


async def selected(
    connection: Any, project: str, version: str | None, publication: str | None
) -> dict[str, Any]:
    """The publication a page is of: `version` (an accepted version), `publication` (any
    attempt, a failed one included), or by default the accepted one. With none of
    those, `theory` is None and `attempts` lists what there is."""
    attempts = await _rows(
        connection,
        "SELECT theory_id::text AS publication, version, state, run_id::text AS run, reasons, "
        "made_at, content->'snapshot'->>'commit' AS commit FROM ingest_theories "
        "WHERE project_id = %s ORDER BY made_at DESC",
        project,
    )
    accepted = await _rows(
        connection,
        "SELECT theory_id::text AS publication FROM ingest_accepted_theory WHERE project_id = %s",
        project,
    )
    wanted: str | None
    if publication is not None:
        wanted = publication
    elif version is not None:
        wanted = next(
            (each["publication"] for each in attempts if str(each["version"]) == version
             and each["version"] is not None), None,
        )  # fmt: skip
        if wanted is None:
            raise Missing(
                f"there is no theory version {version}; there are: "
                + (", ".join(str(e["version"]) for e in attempts if e["version"]) or "none")
            )
    else:
        wanted = accepted[0]["publication"] if accepted else None
    if wanted is None:
        return {"theory": None, "attempts": attempts, "accepted": None}
    rows = await _rows(
        connection,
        "SELECT * FROM ingest_theories WHERE project_id = %s AND theory_id::text = %s",
        project,
        wanted,
    )
    if not rows:
        raise Missing(
            f"there is no publication {wanted}; there are: "
            + (", ".join(each["publication"] for each in attempts) or "none")
        )
    return {
        "theory": rows[0],
        "attempts": attempts,
        "accepted": accepted[0]["publication"] if accepted else None,
    }


def inside(scope: str, component: str) -> bool:
    """A scope is in a component, as readiness has it: `.` holds the root's files only."""
    if component == ".":
        return scope == "." or "/" not in scope
    return scope == component or scope.startswith(component + "/")


def locator(citation: dict[str, Any], forgotten: dict[str, bool]) -> dict[str, Any]:
    """Where the evidence Relay checked is, never `HEAD` (C-2)."""
    lines = citation.get("lines")
    said: dict[str, Any] = {
        "path": citation["path"], "lines": lines, "version": citation["version"],
        "content": citation["content"], "run": citation.get("run"), "commit": citation.get("commit"),
    }  # fmt: skip
    if citation["version"] == "commit":
        said["how"] = (
            f"git show {shlex.quote(str(citation.get('commit')) + ':' + citation['path'])}"
        )
        return said
    removed = forgotten.get(str(citation.get("run")), False)
    said["how"] = (
        "sha256 of the bytes this run read from your working copy; no command returns them"
    )
    said["retention"] = (
        "removed by `relay ingest forget`: Relay can identify this evidence but cannot show its "
        "text"
        if removed
        else "kept by the run that read it"
    )
    return said


async def _forgotten(connection: Any, runs: set[str]) -> dict[str, bool]:
    if not runs:
        return {}
    rows = await _rows(
        connection,
        "SELECT run_id::text AS run, forgotten_at IS NOT NULL AS gone FROM ingestion_runs "
        "WHERE run_id::text = ANY(%s)",
        sorted(runs),
    )
    return {each["run"]: each["gone"] for each in rows}


def owner(scope: str, components: list[str]) -> str | None:
    """The component a scope is of, of those a publication has: the most specific that
    holds it, and the root only where no other does. `billing` is not the root's because
    its name has no slash (I-9-B3.12)."""
    holding = [each for each in components if each != "." and inside(scope, each)]
    if holding:
        return max(holding, key=lambda each: each.count("/") + 1)
    return "." if "." in components and inside(scope, ".") else None


def _names(content: dict[str, Any]) -> list[str]:
    return [each["component"] for each in content["readiness"]["components"]]


def _in_component(claim: dict[str, Any], component: str | None, names: list[str]) -> bool:
    return component is None or owner(claim["scope"], names) == component


async def since(connection: Any, theory: dict[str, Any]) -> dict[str, Any]:
    """What was recorded after a publication was built, which it does not hold."""
    run, at = theory["run_id"], theory["made_at"]
    reviews = await _rows(
        connection,
        "SELECT review_id::text AS review, state, made_at FROM ingest_reviews "
        "WHERE run_id = %s AND made_at > %s ORDER BY made_at",
        run,
        at,
    )
    decisions = await _rows(
        connection,
        "SELECT d.decision_id::text AS decision, d.question_id::text AS question, d.kind, "
        "d.decided_at FROM ingest_decisions d JOIN ingest_questions q USING (question_id) "
        "WHERE q.run_id = %s AND d.decided_at > %s ORDER BY d.decided_at",
        run,
        at,
    )
    later = await _rows(
        connection,
        "SELECT theory_id::text AS publication, version, state, made_at FROM ingest_theories "
        "WHERE project_id = %s AND made_at > %s ORDER BY made_at",
        theory["project_id"],
        at,
    )
    from relay.ingest import challenges as challenging

    # Each with the claim it applies to and what it would do to the assessment (I-9-B2.12).
    challenges = await challenging.since_publication(connection, theory)
    return {
        "note": "recorded after this publication was built; it does not hold these",
        "reviews": reviews,
        "decisions": decisions,
        "publications": later,
        "challenges": challenges,
    }


async def progress(connection: Any, project: str) -> list[dict[str, Any]]:
    """Each run of the project, newest first: stages done and owed, what was not
    processed, and its calls. Never a share of the codebase understood."""
    from relay.ingest.status import spend_of

    runs = await _rows(
        connection,
        "SELECT run_id, state, refresh_state, commit_hash, recorded_at AS created_at, refresh_plan, "
        "(SELECT count(*) FROM ingest_gaps g WHERE g.run_id = r.run_id) AS not_listed "
        "FROM ingestion_runs r WHERE project_id = %s ORDER BY recorded_at DESC LIMIT 20",
        project,
    )
    said = []
    for run in runs:
        calls = await _rows(
            connection,
            "SELECT stage, state, provider, model, usage, provider_cost_usd, estimated_cost_usd, "
            "price_table FROM ingest_calls WHERE run_id = %s ORDER BY started_at",
            run["run_id"],
        )
        operations = await _rows(
            connection,
            "SELECT kind, state FROM ingest_refresh_operations WHERE run_id = %s AND plan_id = %s",
            run["run_id"],
            run["refresh_plan"],
        )
        done = sum(1 for each in operations if each["state"] != "planned")
        said.append({
            "run": str(run["run_id"]), "state": run["state"], "refresh_state": run["refresh_state"],
            "commit": run["commit_hash"], "created_at": run["created_at"],
            "not_listed": run["not_listed"],
            "operations": {"done": done, "owed": len(operations) - done},
            "planned_task_completion": (
                None if not operations else f"{100 * done // len(operations)}% of planned tasks"
            ),
            "calls": [
                {name: each[name] for name in ("stage", "state", "provider", "model")}
                for each in calls
            ],
            "spend": spend_of(calls),
        })  # fmt: skip
    return said


async def overview(
    connection: Any, project: str, chosen: dict[str, Any], component: str | None
) -> dict[str, Any]:
    theory = chosen["theory"]
    said: dict[str, Any] = {
        "attempts": chosen["attempts"], "accepted": chosen["accepted"], "theory": None,
        "progress": await progress(connection, project),
    }  # fmt: skip
    if theory is None:
        return said
    content = theory["content"]
    said["theory"] = {
        "publication": str(theory["theory_id"]), "version": theory["version"],
        "state": theory["state"], "reasons": theory["reasons"], "made_at": theory["made_at"],
        "is_accepted": chosen["accepted"] == str(theory["theory_id"]),
    }  # fmt: skip
    if content is None or "readiness" not in content:
        # A failed candidate keeps why and nothing else (I-9-B1.7).
        said["theory"]["withheld"] = (content or {}).get(
            "withheld", "this candidate's content is not kept"
        )
        return said
    components = [
        each for each in content["readiness"]["components"]
        if component is None or each["component"] == component
    ]  # fmt: skip
    if component is not None and not components:
        raise Missing(
            f"this version has no component {component}; it has: "
            + ", ".join(each["component"] for each in content["readiness"]["components"])
        )
    claims = [each for each in content["claims"] if _in_component(each, component, _names(content))]
    standing = content.get("review_standing", {})
    said.update({
        "as_published": {
            "snapshot": content["snapshot"], "run": content["run"],
            "refreshed_from": content.get("refreshed_from"),
            "assessed_at": content["readiness"]["assessed_at"], "components": components,
            "claims_by_lifecycle": dict(Counter(each["lifecycle"] for each in claims)),
            "claims_by_standing": dict(Counter(
                about["standing"] for each in claims for about in standing.get(each["claim"], [])
            )),
            "questions_awaiting": sum(1 for each in content["questions"] if awaiting(each)),
            "not_known": content["not_known"],
        },
        "since": await since(connection, theory),
        "trunk": {
            "as_observed_at_publication": theory["trunk_observation"],
            "now": "what the trunk holds now is not known here: `relay ingest readiness` "
                   "observes it and says what it would make stale",
            "command": command("relay", "ingest", "readiness", project=project),
        },
    })  # fmt: skip
    return said


async def claims_of(
    connection: Any, chosen: dict[str, Any], component: str | None, query: dict[str, str]
) -> list[dict[str, Any]]:
    content = complete(chosen)
    if content is None:
        return []
    standing = content.get("review_standing", {})
    return [
        {**each, "standing": [about["standing"] for about in standing.get(each["claim"], [])]}
        for each in content["claims"]
        if _in_component(each, component, _names(content))
        and query.get("status") in (None, "", each["asserted_status"])
        and query.get("lifecycle") in (None, "", each["lifecycle"])
        and (query.get("disputed") != "yes" or each["disputed"])
    ]


async def claim(
    connection: Any, project: str, chosen: dict[str, Any], identity: str
) -> dict[str, Any]:
    """One claim, with everything AC-10 names, as the publication holds it."""
    content = complete(chosen)
    if content is None:
        raise Missing("this publication has no such claim: it holds no theory")
    found = next(
        (each for each in (content or {}).get("claims", []) if each["claim"] == identity), None
    )
    if found is None:
        raise Missing("this publication has no such claim")
    forgotten = await _forgotten(
        connection, {str(each.get("run")) for each in found["citations"] if each.get("run")}
    )
    provenance = await _rows(
        connection,
        # A discovered claim's call is on its proposal; a refresh's, on the claim (I-9-B1.12).
        "SELECT coalesce(c.origin_call, p.origin_call)::text AS call, k.provider, k.model, "
        "k.stage, c.run_id::text AS run FROM ingest_claims c "
        "LEFT JOIN ingest_proposals p USING (proposal_id) "
        "LEFT JOIN ingest_calls k ON k.call_id = coalesce(c.origin_call, p.origin_call) "
        "WHERE c.claim_id::text = %s",
        identity,
    )
    inbound = [
        {"claim": each["claim"], "type": relation["type"]}
        for each in content["claims"] for relation in each.get("relations", [])
        if relation["claim"] == identity
    ]  # fmt: skip
    history = [
        {**review,
         "attempts": [
             {**attempt, "verdicts": [v for v in attempt["verdicts"] if v["claim"] == identity]}
             for attempt in review["attempts"]
         ],
         "items": [item for item in review["items"] if item["claim"] == identity]}
        for review in content.get("review_history", [])
        if any(item["claim"] == identity for item in review["items"])
        or any(v["claim"] == identity for a in review["attempts"] for v in a["verdicts"])
    ]  # fmt: skip
    names = _names(content)
    component_of = owner(found["scope"], names)
    return {
        "claim": found,
        "locators": [locator(each, forgotten) for each in found["citations"]],
        "relations_out": found.get("relations", []),
        "relations_in": inbound,
        "standing": content.get("review_standing", {}).get(identity, []),
        "review_history": history,
        "review_history_kept": "review_history" in content,
        "challenges": [
            each for each in content.get("challenge_history", []) if each["applies_to"] == identity
        ],
        "challenges_kept": "challenge_history" in content,
        "provenance": provenance[0] if provenance else None,
        "questions": [
            each for each in content["questions"]
            if (each.get("subject") or {}).get("claim") == identity
        ],
        "verification": [
            each for each in content.get("verification", [])
            if component_of is not None and owner(each.get("directory") or ".", names) == component_of
        ],
        "verification_note": "this says what the command did; it does not establish which "
        "behaviour it exercised",
        "commands": {
            # Of the occurrence this page shows: its run, and its version where it has
            # one, so the receipt names what was selected (I-9-B1.13).
            "challenge": command("relay", "challenge", identity, "--because", "WHY", "--cite",
                                 "PATH:FIRST-LAST", "--investigate", "WHAT",
                                 "--settled-by", "WHAT", "--run", str(content["run"]),
                                 *(("--version", str(chosen["theory"]["version"]))
                                   if chosen["theory"].get("state") == "accepted"
                                   and chosen["theory"].get("version") else ()),
                                 project=project),
            "review": command("relay", "ingest", "review", "--claim", identity, project=project),
        },
    }  # fmt: skip


def behaviours_of(chosen: dict[str, Any], component: str | None) -> list[dict[str, Any]]:
    content = complete(chosen)
    if content is None:
        return []
    return [
        each for each in content["behaviours"]
        if component is None or owner(each.get("component") or ".", _names(content)) == component
    ]  # fmt: skip


def verification_of(chosen: dict[str, Any], component: str | None) -> list[dict[str, Any]]:
    content = complete(chosen)
    if content is None:
        return []
    from relay.ingest import readiness

    said = []
    for each in content.get("verification", []):
        if (
            component is not None
            and owner(each.get("directory") or ".", _names(content)) != component
        ):
            continue
        # As published: each execution's identity and outcome, and the command's history
        # as a baseline worked out from them (I-9-B1.12). Captured output is never shown.
        said.append({
            "command": each["command"], "argv": shlex.join(each.get("argv") or []),
            "directory": each.get("directory") or ".",
            "history": readiness.history_of(each),
            "across_executions": each.get("across_executions"),
            "executions": [
                {"execution": run["execution"], "state": run["state"], "outcome": run["outcome"],
                 "ended": run["ended"], "exit_code": run["exit_code"]}
                for run in each.get("executions", [])
            ],
        })  # fmt: skip
    return said


def questions_of(
    chosen: dict[str, Any], project: str, component: str | None = None
) -> list[dict[str, Any]]:
    """The publication's questions; with a component, those that hold it up, by the
    scopes readiness gives them (I-9-B2.10)."""
    content = complete(chosen)
    if content is None:
        return []
    from relay.ingest import readiness

    by_claim = {each["claim"]: each for each in content["claims"]}

    def of_component(question: dict[str, Any]) -> bool:
        if component is None:
            return True
        scopes = readiness.question_scopes(
            {"holds_up": [], **question}, by_claim, content["behaviours"],
            content.get("verification", []),
        )  # fmt: skip
        return any(readiness.affects(scope, component) for scope in scopes)

    said = []
    for each in sorted(
        (each for each in content["questions"] if of_component(each)),
        key=lambda q: (not awaiting(q), -q["priority"]),
    ):
        said.append({
            **each,
            "commands": None if not awaiting(each) else {
                "answer": command("relay", "ingest", "answer", each["question"], "--text", "ANSWER",
                                  project=project),
                "defer": command("relay", "ingest", "answer", each["question"], "--defer",
                                 project=project),
            },
        })  # fmt: skip
    return said
