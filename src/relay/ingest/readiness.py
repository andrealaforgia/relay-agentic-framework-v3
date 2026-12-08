"""Readiness, by component (slice I-7): a vector, never one grade for a project.

Each level is a list of gates. A gate has a name, whether it holds, what it rests on by
identity, and why not where it does not. Everything here is computed by rule from what
is recorded: no model is asked, and a model's word earns nothing.

`discovered`: the run listed the component whole, and an interface, a dependency and a
behaviour of it are recorded with citations that support them.
`verified`: discovered, with a baseline that is reproducible and still runs, the lines
its outcomes cite in what that baseline was run against, and nothing of it in dispute.
`maintenance_ready`: verified, with a handoff check that established every
prerequisite, an integration this installation's push was acknowledged for, and no
question holding the component up."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from relay.ingest import behaviours, verify

RULES = "relay.readiness/2"
STATIC = ("source", "test")
CLEARS = ("answered", "not_applicable")
DISPUTED = ("challenged", "escalated", "information requested")
NOT_ESTABLISHED = "not established"


def _in(scope: str, component: str) -> bool:
    """Whether a scope is the component or within it."""
    return scope == component or scope.startswith(component + "/")


def affects(scope: str, component: str) -> bool:
    """Whether a blocker of this scope holds the component: one is the other, or
    contains it. `.` is the whole checkout (I-7.4)."""
    return scope == "." or _in(scope, component) or _in(component, scope)


def exercised(report: Any) -> int:
    """How many tests a runner's report says exercised code: those run, less those
    skipped. A suite that is all skipped exercised none (I-7-R3.4)."""
    if not isinstance(report, dict):
        return 0
    counts = report.get("counts") or {}
    if "passed" in counts:  # pytest names what it ran, one by one
        return sum(
            counts.get(each, 0) for each in ("passed", "failed", "error", "xfailed", "xpassed")
        )
    return int(max(0, counts.get("ran", 0) - counts.get("skipped", 0)))


def qualifies(execution: dict[str, Any]) -> str | None:
    """Why an execution does not qualify as one of a baseline, or None where it does."""
    if execution.get("stands") is False:
        return "the refresh operation that asked for it was skipped"
    if execution["ended"] != "exited":
        return f"it did not end by exiting ({execution['outcome']})"
    if any((execution[each] or {}).get("capture") != "complete" for each in ("stdout", "stderr")):
        return "its output is not complete"
    if execution["runner_report"] == "not established":
        return "its runner's report is not established"
    if exercised(execution["runner_report"]) < 1:
        return "no test of it exercised code"
    return None


def result_of(execution: dict[str, Any]) -> str:
    """A digest of what a baseline's execution showed: its exit, its runner's verdict and
    counts. A different failure is a different result (I-7-R3.5)."""
    report = execution["runner_report"] if isinstance(execution["runner_report"], dict) else {}
    said = [execution["exit_code"], report.get("verdict"), report.get("counts")]
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:16]


def baseline_key(command: dict[str, Any], execution: dict[str, Any]) -> str:
    image = (execution["enforced_policy"] or {}).get("image")
    # Everything executions are compared by, and what they showed (I-7-B1.10).
    return (
        f"baseline:{command['command']}:{execution['export']}:{image}:"
        f"{execution['timeout_seconds']}:{result_of(execution)}"
    )


def history_of(command: dict[str, Any]) -> dict[str, Any]:
    """A command's history as a baseline: reproducible, inconsistent or incomplete, of
    the executions comparable with its latest; and whether it still runs (I-7-R2.4,
    I-7-R3.4)."""
    executions = [each for each in command["executions"] if each["state"] == "ended"]
    if not executions:
        return {"history": "incomplete", "operable_now": False, "qualifying": [], "others": [],
                "why": "it has not been run"}  # fmt: skip
    latest = executions[-1]
    same = [
        each for each in executions
        if all(each[name] == latest[name] for name in ("export", "image", "timeout_seconds"))
        and (each["enforced_policy"] or {}).get("image") == (latest["enforced_policy"] or {}).get("image")
    ]  # fmt: skip
    qualifying = [each for each in same if qualifies(each) is None]
    others = [
        {"execution": each["execution"], "why": qualifies(each)} for each in same
        if qualifies(each) is not None
    ]  # fmt: skip
    pairs = [
        verify.compared(one, other)
        for index, one in enumerate(qualifying)
        for other in qualifying[index + 1 :]
    ]
    if any(each is None or each["label"] != "consistent" for each in pairs):
        history, why = "inconsistent", "two executions that qualify differ"
    elif len(qualifying) >= 2:
        history, why = "reproducible", None
    else:
        history, why = "incomplete", f"{len(qualifying)} execution(s) qualify, and two are needed"
    report = qualifying[-1]["runner_report"] if qualifying else None
    return {
        "history": history,
        "why": why,
        # Historical and present are two things: it was reproducible, and it runs now.
        "operable_now": qualifies(latest) is None,
        "latest": latest["execution"],
        "qualifying": [each["execution"] for each in qualifying],
        "others": others,
        "export": latest["export"],
        "timeout_seconds": latest["timeout_seconds"],
        "image": (latest["enforced_policy"] or {}).get("image"),
        "failing": bool(qualifying)
        and (qualifying[-1]["exit_code"] != 0 or (report or {}).get("verdict") == "FAILED"),
        "report": report,
        "key": baseline_key(command, qualifying[-1]) if qualifying else None,
    }


def components_of(
    paths: list[str], shown_behaviours: list[dict[str, Any]], scopes: list[str]
) -> list[str]:
    """The components of a run: each top-level directory, each component a behaviour was
    declared for, and the checkout's root (`.`) where anything is recorded of it: a
    behaviour declared for the whole checkout, a claim scoped to it or to a file at the
    root, or a command run there (I-7-B1.8)."""
    top = {each.split("/", 1)[0] for each in paths if "/" in each}
    declared = {each["component"] for each in shown_behaviours}
    at_root = {each for each in paths if "/" not in each} | {"."}
    root = {"."} if "." in declared or any(each in at_root for each in scopes) else set()
    return sorted(top | declared | root)


def question_scopes(question: dict[str, Any], by_claim: dict[str, dict[str, Any]],
                    shown_behaviours: list[dict[str, Any]], commands: list[dict[str, Any]]) -> list[str]:  # fmt: skip
    """The scopes a question holds up, from its subject: whatever it was recorded with
    (I-7.4)."""
    subject = question["subject"]
    if question["about"] == "part":
        return [
            each["component"]
            for each in shown_behaviours
            if each["behaviour"] == subject["behaviour"]
        ]
    if question["about"] == "baseline":
        return [each["directory"] for each in commands if each["command"] == subject.get("command")]
    claim = by_claim.get(subject.get("claim", ""))
    return [claim["scope"]] if claim else list(question["holds_up"])


def assess(
    *, run: dict[str, Any], claims_shown: list[dict[str, Any]],
    shown_behaviours: list[dict[str, Any]], questions_shown: list[dict[str, Any]],
    standing: dict[str, list[dict[str, Any]]], commands: list[dict[str, Any]],
    exports: dict[str, dict[str, str] | None], handoff: dict[str, Any] | None,
    acknowledged_integration: dict[str, Any] | None,
    verified_before: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """The readiness of each component of a run, as it stands in what was read.
    `verified_before`: of a refresh, where each component was last verified, which is
    shown and earns nothing at this snapshot (D-37)."""
    by_claim = {each["claim"]: each for each in claims_shown}
    paths = [each["path"] for each in run["rows"]]
    scopes = list(run["configuration"]["scopes"])
    gaps = [each["directory"] for each in run["gaps"]]

    at_root = {each for each in paths if "/" not in each}

    def inside(scope: str, component: str) -> bool:
        """Whether a scope is in a component; the root's are `.` and its own files."""
        if component == ".":
            return scope == "." or scope in at_root
        return _in(scope, component)

    def gate(
        name: str, holds: bool, rests_on: Any = None, why: str | None = None
    ) -> dict[str, Any]:
        # Every gate says on which snapshot it was earned (D-37).
        return {"gate": name, "holds": bool(holds), "rests_on": rests_on,
                "snapshot": {"run": str(run["run_id"]), "commit": run["commit_hash"]},
                "why_not": None if holds else why}  # fmt: skip

    def supported(claim: dict[str, Any]) -> list[dict[str, Any]]:
        """The citations that earn a gate: `supports`, checked, into source or a test."""
        return [
            each for each in claim["citations"]
            if each["relationship"] == "supports" and each["file_kind"] in STATIC
            and not each.get("stale") and claim["lifecycle"] != "stale"
            and not claim.get("rejected")
        ]  # fmt: skip

    # A question blocks while the decision in force does not clear it. A failing
    # baseline is cleared only by an explicit acceptance of it as a limitation.
    blocking = []
    withdrawn = {
        each["command"] for each in commands
        if (each.get("grant") or {}).get("standing") == "withdrawn"
    }  # fmt: skip
    for question in questions_shown:
        if question["about"] == "baseline" and question["subject"].get("command") in withdrawn:
            continue  # a withdrawn command holds nothing up (I-7-B3.7)
        decision = question["decision"]
        cleared = (
            question["state"] != "reopened"
            and decision is not None
            and (
                decision.get("accepts_limitation")
                if question["about"] == "baseline"
                else decision["kind"] in CLEARS
            )
        )
        if not cleared:
            blocking.append(
                {"question": question["question"], "about": question["about"],
                 "state": question["state"],
                 "scopes": question_scopes(question, by_claim, shown_behaviours, commands)}
            )  # fmt: skip
    accepted = {
        each["subject"].get("key") for each in questions_shown
        if each["about"] == "baseline" and each["decision"] and each["decision"].get("accepts_limitation")
    }  # fmt: skip
    assessed = []
    recorded_scopes = [each["scope"] for each in claims_shown] + [
        each["directory"] for each in commands
    ]
    for component in components_of(paths, shown_behaviours, recorded_scopes):
        covered = not scopes or any(_in(component, each) or each == "." for each in scopes)
        in_gap = [each for each in gaps if affects(each, component)]
        interfaces = [
            each for each in claims_shown
            if each["kind"] == "interface" and inside(each["scope"], component) and supported(each)
        ]  # fmt: skip
        dependencies = [
            each for each in claims_shown
            if each["kind"] == "dependency" and inside(each["scope"], component) and supported(each)
        ]  # fmt: skip
        mine = [each for each in shown_behaviours if inside(each["component"], component)]
        outcomes = [
            (each, part) for each in mine for part in each["parts"] if part["kind"] == "outcome"
        ]
        inferred = [
            each["behaviour"] for each, part in outcomes if part["state"] == behaviours.INFERRED
        ]
        discovered = [
            gate("the run listed it whole", covered and not in_gap,
                 {"scopes": scopes or ["the whole checkout"]},
                 f"the run did not list {', '.join(in_gap)}" if in_gap
                 else f"the run's scope ({', '.join(scopes)}) does not hold it"),
            gate("an interface of it is mapped", bool(interfaces),
                 [each["claim"] for each in interfaces],
                 "no interface claim scoped in it has a citation that supports it, into source or a test"),
            gate("a dependency of it is mapped", bool(dependencies),
                 [each["claim"] for each in dependencies],
                 "no dependency claim scoped in it has a citation that supports it, into source or a test"),
            gate("a behaviour of it has an inferred outcome", bool(inferred), sorted(set(inferred)),
                 "no behaviour declared for it has an outcome inferred from source or a test"),
        ]  # fmt: skip
        of_it = [each for each in commands if inside(each["directory"], component)]
        histories = [(each, history_of(each)) for each in of_it]
        # A command whose grant is withdrawn keeps its history; it cannot be run again,
        # and it holds nothing up (I-7-B2.9).
        for each, about in histories:
            if (each.get("grant") or {}).get("standing") == "withdrawn":
                about["operable_now"] = False
                about["withdrawn"] = True
        reproducible = [
            (each, about) for each, about in histories if about["history"] == "reproducible"
        ]
        contrary = [
            (each, about)
            for each, about in histories
            if about["history"] == "inconsistent" and not about.get("withdrawn")
        ]
        # The one that satisfies the gates, where one does: whatever order they were
        # proposed in (I-7-B1.10).
        reproducible.sort(
            key=lambda pair: (not pair[1]["operable_now"],
                              bool(pair[1]["failing"] and pair[1]["key"] not in accepted))
        )  # fmt: skip
        baseline = reproducible[0] if reproducible else None
        manifest = exports.get(baseline[1]["export"]) if baseline else None
        not_covered = []
        for each, part in outcomes:
            cited = [
                citation for claim in part["claims"]
                for citation in supported(by_claim[claim["claim"]])
            ]  # fmt: skip
            if not cited:
                not_covered.append(
                    f"{each['behaviour']} outcome {part['position']}: nothing supports it"
                )
            elif manifest is None:
                not_covered.append(
                    f"{each['behaviour']} outcome {part['position']}: no export to look in"
                )
            elif any(
                citation["version"] != "commit"
                or manifest.get(citation["path"]) != citation["content"].removeprefix("git:")
                for citation in cited
            ):
                not_covered.append(
                    f"{each['behaviour']} outcome {part['position']}: it cites lines that were "
                    "not in what the baseline was run against"
                )
        for_investigation = [
            f"{each['behaviour']} {part['kind']} {part['position']}"
            for each in mine for part in each["parts"] if part["differs_from_a_confirmed_rule"]
        ]  # fmt: skip
        under = {
            claim["claim"]
            for each in mine for part in each["parts"] if part["kind"] in ("outcome", "failure_mode")
            for claim in part["claims"]
        } | {each["claim"] for each in [*interfaces, *dependencies]}  # fmt: skip
        # A challenge that was conceded is still a challenge of that claim (I-7-B1.9); and
        # an interface or dependency the gates rest on is in dispute as well (I-9-B1.10).
        in_dispute = sorted(
            claim for claim in under
            if any(about["standing"].startswith(DISPUTED) for about in standing.get(claim, []))
        )  # fmt: skip
        rests_on_claims = {
            claim["claim"] for each in mine for part in each["parts"]
            if part["kind"] in ("outcome", "failure_mode") for claim in part["claims"]
        } | {each["claim"] for each in [*interfaces, *dependencies]}  # fmt: skip
        doubtful = sorted(
            (claim, "stale" if by_claim[claim]["lifecycle"] == "stale" else "of unknown impact")
            for claim in rests_on_claims
            if claim in by_claim and (by_claim[claim]["lifecycle"] == "stale" or by_claim[claim].get("impact"))
        )  # fmt: skip
        failing_unaccepted = bool(
            baseline and baseline[1]["failing"] and baseline[1]["key"] not in accepted
        )
        verified = [
            gate("a baseline of it is reproducible", bool(baseline),
                 None if baseline is None else {"command": baseline[0]["command"],
                                                "executions": baseline[1]["qualifying"],
                                                "report": baseline[1]["report"],
                                                "of": "the commit, as exported"},
                 "; ".join(f"{each['command']}: {about['why']}" for each, about in histories)
                 or "no verification command is run in it"),
            gate("that baseline still runs", bool(baseline and baseline[1]["operable_now"]),
                 None if baseline is None else baseline[1]["latest"],
                 "its latest execution does not qualify: a qualifying rerun is needed"
                 if baseline else "there is no baseline"),
            gate("no command of it gives a contrary result", not contrary,
                 None, "; ".join(each["command"] for each, _ in contrary) + " is inconsistent"),
            gate("a failing baseline is accepted as a known limitation", not failing_unaccepted,
                 None if baseline is None else baseline[1]["key"],
                 "its baseline fails reproducibly, and the Product Owner has not accepted that"),
            # What this shows: the cited bytes were present. Nothing links a test to an
            # outcome, and this does not say the outcome was exercised.
            gate("the lines its outcomes cite were in what the baseline was run against",
                 bool(baseline) and manifest is not None and not not_covered,
                 None if baseline is None else {"export": baseline[1]["export"]},
                 "; ".join(not_covered) or "there is no baseline, or its export's contents are not established"),
            gate("no part of its behaviours is for investigation", not for_investigation, None,
                 ", ".join(for_investigation)),
            gate("no claim it rests on is in dispute", not in_dispute, in_dispute or None,
                 ", ".join(in_dispute)),
            # What a refresh could not show to be unaffected is not verified, until a
            # reanalysis settles it (I-8-R1.4, I-8-R2.3).
            gate("no claim it rests on is stale or of unknown impact", not doubtful, None,
                 "; ".join(f"{claim}: {state}" for claim, state in doubtful)),
        ]  # fmt: skip
        holding = [
            each for each in blocking if any(affects(scope, component) for scope in each["scopes"])
        ]
        established = (handoff or {}).get("findings", {})
        prerequisites = ("workspace", "worker_route", "gates", "trunk_can_be_read")
        missing = [
            each for each in prerequisites if not (established.get(each) or {}).get("established")
        ]
        maintenance = [
            gate("a handoff check established every prerequisite",
                 handoff is not None and not missing,
                 None if handoff is None else {"check": handoff["check"], "checked_at": handoff["checked_at"],
                                               "valid_until": handoff["valid_until"]},
                 "no handoff check is recorded for this run" if handoff is None
                 else "not established: " + ", ".join(each.replace("_", " ") for each in missing)),
            gate("an integration by this installation was acknowledged by the trunk's remote",
                 acknowledged_integration is not None, acknowledged_integration,
                 "none is on record: the first feature's integration will establish it"),
            gate("no question holds it up", not holding, None,
                 ", ".join(f"{each['question']} ({each['state']})" for each in holding)),
        ]  # fmt: skip
        is_discovered = all(each["holds"] for each in discovered)
        is_verified = is_discovered and all(each["holds"] for each in verified)
        is_ready = is_verified and all(each["holds"] for each in maintenance)
        can_run = bool(baseline and baseline[1]["operable_now"])
        assessed.append(
            {
                "component": component,
                "discovered": {"holds": is_discovered, "gates": discovered},
                "verified": {"holds": is_verified, "gates": verified},
                "maintenance_ready": {"holds": is_ready, "gates": maintenance},
                "capabilities": {
                    "can_explain": is_discovered,
                    "can_reproduce_tests": can_run,
                    "can_write_acceptance_test": NOT_ESTABLISHED,
                    "can_build": bool(
                        handoff and not [each for each in ("workspace", "worker_route") if each in missing]
                    ),
                    "can_integrate": acknowledged_integration is not None,
                    "requires_human_decision": bool(holding or for_investigation),
                },
                # Where it was last verified, of a refresh: shown, and earning nothing here.
                "verified_at": (verified_before or {}).get(component),
                "baseline": None if baseline is None else {
                    "command": baseline[0]["command"], "failing": baseline[1]["failing"],
                    "report": baseline[1]["report"], "executions": baseline[1]["qualifying"],
                    "did_not_qualify": baseline[1]["others"],
                },
                "contrary_results": [each["command"] for each, _ in contrary],
                "held_up_by": holding,
                # Every claim its gates rest on: what a challenge made since would put in
                # dispute (I-9-B2.12).
                "rests_on_claims": sorted(rests_on_claims),
            }
        )  # fmt: skip
    return {
        "rules": RULES,
        "note": "Readiness is by component. Nothing here says the repository is ready, and "
                "nothing here is a model's word.",
        "components": assessed,
    }  # fmt: skip
