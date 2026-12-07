"""What `relay ingest status` says of a run beyond its inventory: the theory, readiness
as assessed, what holds the run up, the project's commands, what it has spent, and the
one command that comes next (I-9, C-4). Read in one snapshot, so that no two of these
are of different moments."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from relay.application.budgets import use_of

LEVELS = ("discovered", "verified", "maintenance_ready")
UNSETTLED_CALLS = ("intended", "returned", "uncertain")


def _level(component: dict[str, Any]) -> dict[str, Any]:
    """A component's highest level that holds, and the first gate that does not hold of
    the level above it."""
    reached = None
    for level in LEVELS:
        if not component[level]["holds"]:
            first = next((each for each in component[level]["gates"] if not each["holds"]), None)
            return {
                "component": component["component"],
                "level": reached or "none",
                "next_level": level,
                "first_gate_not_held": None if first is None else {
                    "gate": first["gate"], "why_not": first["why_not"],
                },
            }  # fmt: skip
        reached = level
    return {"component": component["component"], "level": reached, "next_level": None,
            "first_gate_not_held": None}  # fmt: skip


def spend_of(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Spend in `relay costs`'s words: what providers reported, what Relay estimated and
    from which table, and how many calls are of unknown cost. Never added together."""
    observed: Any = 0
    estimated: Any = 0
    tables: set[str] = set()
    unknown = 0
    for each in rows:
        use = use_of(
            each["usage"], each["provider_cost_usd"], each["estimated_cost_usd"],
            never_started=each["state"] == "not_started",
        )  # fmt: skip
        if use.cost_usd is None:
            unknown += 1
        elif each["provider_cost_usd"] is not None:
            observed += each["provider_cost_usd"]
        else:
            estimated += use.cost_usd
            if each.get("price_table"):
                tables.add(each["price_table"])
    return {
        "observed_usd": str(observed),
        "estimated_usd": str(estimated),
        "estimated_from": sorted(tables),
        "calls_of_unknown_cost": unknown,
        "note": "observed is what a provider reported; estimated is Relay's, from a dated "
        "table of list prices; neither is a bill",
    }


def next_of(project: str, run: str, said: dict[str, Any]) -> str | None:
    """The one command that comes next, by precedence: settle what is unsettled; give what
    only you can give; resume; publish; refresh."""
    blockers = said["blockers"]
    where = f" --project {project}"
    # Each names the run it is of: a newer run must not take its place (I-9-B1.14).
    if blockers["calls_unsettled"]:
        return f"relay ingest discover --finish --run {run}{where}"
    if blockers["executions_unfinished"]:
        return f"relay ingest verify recover --run {run}{where}"
    if blockers["questions_open"]:
        return f"relay ingest questions --run {run}{where}"
    # An allowance only where what comes next makes calls: publishing makes none, and
    # `limit` names its run (I-9-B2.13).
    more = f"relay ingest limit {run} --calls N{where}"
    if said["state"] == "inventoried":
        return more if blockers["calls_left"] == 0 else f"relay ingest resume {run}{where}"
    if blockers["plan_operations_owed"]:
        # An allowance only where the first owed operation makes a model call: a
        # verification or a publication makes none (I-9-B3.10).
        calling = blockers.get("plan_operation_next") in ("reanalyse", "review")
        return (
            more if blockers["calls_left"] == 0 and calling
            else f"relay ingest refresh --resume {run}{where}"
        )  # fmt: skip
    theory = said["theory"]
    # Publish where the run has something no publication of it was built from: never
    # published, or its inputs changed since, a newly settled execution included.
    if (
        said["state"] == "published"
        and said["claims"]
        and (theory["of_this_run"] is None or theory["of_this_run"]["inputs_changed"])
    ):
        return f"relay ingest publish --run {run}{where}"
    if said["trunk"]["behind"]:
        return f"relay ingest refresh{where}"
    return None


def component_of(path: str) -> str:
    """The component a path is counted under here: its top directory, or `.`."""
    return path.split("/", 1)[0] if "/" in path else "."


async def not_analysed(connection: AsyncConnection[Any], found: dict[str, Any]) -> dict[str, Any]:
    """What of a run no model was given, by component and why (I-10, C-8): discovery
    asked for and not done (refused for budget, say, or given nothing usable); files
    every applied call of the run left out, by the reason the package gave; and
    directories the inventory did not list. A file no discovery asked about is in
    none of these: only what was asked for is said."""
    run = found["run_id"]
    operations = [
        {"key": each["key"], "state": each["state"], "why": each["why"]}
        for each in await (
            await connection.execute(
                "SELECT key, state, why FROM ingest_operations WHERE run_id = %s "
                "AND state <> 'done' ORDER BY made_at",
                (run,),
            )
        ).fetchall()
    ]
    left = await (
        await connection.execute(
            "SELECT DISTINCT f.path, f.reason FROM ingest_call_files f JOIN ingest_calls c "
            "USING (call_id) WHERE c.run_id = %s AND c.state = 'applied' AND NOT f.given "
            "AND NOT EXISTS (SELECT 1 FROM ingest_call_files g JOIN ingest_calls d USING (call_id) "
            "WHERE d.run_id = c.run_id AND d.state = 'applied' AND g.given AND g.path = f.path) "
            "ORDER BY f.path",
            (run,),
        )
    ).fetchall()  # fmt: skip
    by_component: dict[str, dict[str, int]] = {}
    for each in left:
        reasons = by_component.setdefault(component_of(each["path"]), {})
        reasons[each["reason"]] = reasons.get(each["reason"], 0) + 1
    return {
        "discovery_owed": operations,
        "left_out": dict(sorted(by_component.items())),
        "not_listed": [
            {"directory": each["directory"], "reason": each["reason"]}
            for each in found.get("gaps", [])
        ],
    }


async def read(
    connection: AsyncConnection[Any], found: dict[str, Any], trunk_head: str | None = None
) -> dict[str, Any]:
    """Everything beyond the inventory, in the caller's transaction. `trunk_head` is the
    remote's trunk as the caller observed it, or None where it was not."""
    run = found["run_id"]
    project = found["project_id"]

    async def rows(sql: str, *args: Any) -> list[dict[str, Any]]:
        return [dict(each) for each in await (await connection.execute(sql, args)).fetchall()]

    accepted = (
        await rows(
            "SELECT t.theory_id, t.version, t.run_id, t.content->'snapshot'->>'commit' AS commit "
            "FROM ingest_accepted_theory a JOIN ingest_theories t USING (theory_id) "
            "WHERE a.project_id = %s",
            project,
        )
        or [None]  # type: ignore[list-item]
    )[0]
    mine = (
        await rows(
            "SELECT theory_id, version, state, reasons, content, input_identity FROM "
            "ingest_theories WHERE run_id = %s ORDER BY made_at DESC LIMIT 1",
            run,
        )
        or [None]  # type: ignore[list-item]
    )[0]
    # A failed candidate keeps only why: the assessment is the latest that kept one,
    # said apart from the publication that failed (I-9-B1.7).
    assessed_in = (
        await rows(
            "SELECT version, state, content FROM ingest_theories WHERE run_id = %s "
            "AND content ? 'readiness' ORDER BY made_at DESC LIMIT 1",
            run,
        )
        or [None]  # type: ignore[list-item]
    )[0]
    questions = await rows(
        "SELECT q.question_id, q.reopened, (SELECT kind FROM ingest_decisions d "
        "WHERE d.question_id = q.question_id ORDER BY revision DESC LIMIT 1) AS kind, "
        "(SELECT decision_id FROM ingest_decisions d WHERE d.question_id = q.question_id "
        "ORDER BY revision DESC LIMIT 1) AS decision FROM ingest_questions q WHERE q.run_id = %s",
        run,
    )
    from relay.ingest.questions import _still_reopened

    open_questions = sum(
        1
        for each in questions
        if each["kind"] is None
        or _still_reopened(
            each["reopened"],
            None
            if each["decision"] is None
            else {"decision_id": each["decision"], "carried": False},
        )
    )
    calls = await rows(
        "SELECT state, usage, provider_cost_usd, estimated_cost_usd, price_table "
        "FROM ingest_calls WHERE run_id = %s",
        run,
    )
    executions = await rows(
        "SELECT count(*) FILTER (WHERE state <> 'ended') AS unfinished FROM ingest_verifications "
        "WHERE run_id = %s",
        run,
    )
    claimed = await rows("SELECT count(*) AS n FROM ingest_claims WHERE run_id = %s", run)
    owed = await rows(
        "SELECT count(*) AS n, (array_agg(o.kind ORDER BY o.position))[1] AS first "
        "FROM ingest_refresh_operations o JOIN ingestion_runs r "
        "ON r.run_id = o.run_id AND r.refresh_plan = o.plan_id "
        "WHERE o.run_id = %s AND o.state = 'planned'",
        run,
    )
    approvals = await rows(
        "SELECT provider FROM (SELECT DISTINCT ON (provider) provider, standing, until "
        "FROM ingest_source_approvals WHERE project_id = %s ORDER BY provider, revision DESC) "
        "latest WHERE standing = 'in_force' AND until > clock_timestamp() ORDER BY provider",
        project,
    )
    from relay.ingest.challenges import OPEN, of_run

    # Of this run's claims' lineages, not the whole project's (I-9-B1.14).
    challenged = [each for each in await of_run(connection, run) if each["state"] == OPEN]
    from relay.ingest.readiness import history_of

    content = None if assessed_in is None else assessed_in["content"]
    readiness: Any = "not assessed"
    baseline: list[dict[str, Any]] = []
    if content is not None:
        assessed = content["readiness"]
        readiness = {
            "assessed_at": assessed["assessed_at"],
            "of_version": assessed_in["version"],
            "of_a_publication": assessed_in["state"],
            "latest_publication_failed": mine is not None and mine["state"] == "failed",
            "components": [_level(each) for each in assessed["components"]],
            "applies_now": "`relay ingest readiness` says, from the trunk as observed",
        }
    # The baseline as the run's settled executions make it now, as a publication now
    # would: not only as the last one kept it (I-9-B2.13).
    from relay.ingest import theory as theories

    inputs = await theories._inputs(connection, run)
    baseline = [
        {
            "command": each.get("command"),
            "directory": each.get("directory"),
            "history": history_of(each)["history"],
            "operable_now": history_of(each)["operable_now"],
            "as": "as the run's settled executions stand now",
        }
        for each in inputs["commands"]
    ]
    inputs_changed = mine is not None and theories.identity_of(inputs) != mine["input_identity"]
    calls_left = (
        None
        if found["call_limit"] is None
        else max(0, found["call_limit"] - found["calls_admitted"])
    )
    behind = (
        accepted is not None
        and accepted["run_id"] == run
        and trunk_head is not None
        and trunk_head != accepted["commit"]
    )
    if isinstance(readiness, dict) and behind:
        # What status already knows, it says (I-9-B1.14).
        readiness["applies_now"] = (
            f"no: the trunk is at {trunk_head}, and this was assessed at {accepted['commit']}; "
            "`relay ingest readiness` says what still holds"
        )
    elif isinstance(readiness, dict) and content is not None:
        # At the same commit, what the record says of its handoff check: in time, and
        # still the run's latest. The configuration and the worker route are observed
        # by `relay ingest readiness` alone (I-9-B3.10).
        check = content["readiness"].get("handoff_check")
        clock = await rows(
            "SELECT clock_timestamp() AS at, (SELECT check_id::text FROM ingest_handoff_checks "
            "WHERE run_id = %s ORDER BY checked_at DESC LIMIT 1) AS latest",
            run,
        )
        if check is not None:
            from datetime import datetime

            if datetime.fromisoformat(check["valid_until"]) < clock[0]["at"]:
                readiness["applies_now"] = (
                    f"no: its handoff check was good until {check['valid_until']}; "
                    "`relay ingest readiness` says what still holds"
                )
            elif clock[0]["latest"] != check["check"]:
                readiness["applies_now"] = (
                    f"no: a later handoff check than {check['check']} was made; "
                    "`relay ingest readiness` says what still holds"
                )
    said: dict[str, Any] = {
        "state": found["state"],
        "theory": {
            "accepted_now": None
            if accepted is None
            else {
                "version": accepted["version"],
                "commit": accepted["commit"],
                "run": str(accepted["run_id"]),
            },
            "of_this_run": None
            if mine is None
            else {
                "version": mine["version"],
                "state": mine["state"],
                "why_not": mine["reasons"],
                "inputs_changed": inputs_changed,
            },
        },
        "claims": claimed[0]["n"],
        "readiness": readiness,
        "blockers": {
            "questions_open": open_questions,
            "challenges_open": len(challenged),
            "calls_unsettled": sum(1 for each in calls if each["state"] in UNSETTLED_CALLS),
            "executions_unfinished": executions[0]["unfinished"],
            "plan_operations_owed": owed[0]["n"],
            # Which comes first: only a reanalysis or a review makes a model call.
            "plan_operation_next": owed[0]["first"],
            "calls_left": calls_left,
            "approvals_in_force": [each["provider"] for each in approvals],
        },
        "baseline": baseline,
        "observed_behaviours": 0,
        "observed_behaviours_why": "no execution is related to a behaviour: a baseline says "
        "what a command did, not which behaviour it exercised",
        "spend": spend_of(calls),
        "trunk": {"head": trunk_head, "behind": behind},
        "not_analysed": await not_analysed(connection, found),
    }
    said["next"] = next_of(project, str(run), said)
    return said
