"""`relay ingest`: an inventory of an existing repository (docs/INGEST.md, slice I-1).

    relay ingest [PATH] [--scope S]... [--include-dirty] [--dry-run] [--json]
    relay ingest status [--run RUN] | report [--run RUN] | resume RUN | forget RUN | abandon RUN
    relay ingest claims [--run RUN] [--status S] [--disputed]
    relay ingest claims propose FILE | show CLAIM | publish
    relay ingest proposals [--run RUN]
    relay ingest allow PROVIDER [--days N] [--with-uncommitted] | disallow PROVIDER | allowed
    relay ingest limit RUN [--calls N] [--budget USD]
    relay ingest release CALL
    relay ingest discover [--run RUN] [--scope S]... [--dry-run] [--finish]
                          [--request-id ID] [--retry CALL] [--again]
    relay ingest architecture [--run RUN]
    relay ingest behaviours [--run RUN] [--capability C] [--conflicts] [--disputed]
    relay ingest refresh [--since REVISION] [--dry-run] [--full] [--include-dirty]
    relay ingest refresh --resume RUN
    relay ingest history [--limit N]
    relay ingest publish [--run RUN]
    relay ingest readiness [--component C]
    relay ingest handoff-check [--run RUN]
    relay ingest review [--claim CLAIM]... [--with codex|claude] [--rounds N]
                        [--send-authored] [--informed-by DECISION] [--request-id ID] [--again]
    relay ingest review round REVIEW | retry REVIEW [--with claude] [--request-id ID]
    relay ingest review escalate REVIEW
    relay ingest review respond REVIEW FILE [--send-to PROVIDER]...
    relay ingest reviews [--run RUN]
    relay ingest questions [derive] [--run RUN]
    relay ingest ask TEXT... --about CLAIM
    relay ingest answer QUESTION (--text T | --defer | --unknown | --not-applicable)
                                 [--intended CLAIM] [--accept-limitation]
    relay ingest verify [--run RUN]
    relay ingest verify propose [--in DIR] [-- PROGRAM ARGUMENT...]
    relay ingest verify export
    relay ingest verify allow COMMAND [--timeout S] [--runs N] [--days N]
    relay ingest verify disallow COMMAND
    relay ingest verify run COMMAND
    relay ingest verify show EXECUTION
    relay ingest verify recover

A proposal is JSON, and is judged whole: a claim is recorded only if Relay itself finds
every line it cites, in that file, with that content identity. That is all Relay checks.

Exit: 0 the inventory was completed; 2 the invocation; 4 PostgreSQL or the projection's
storage failed; 5 a boundary refused; 7 a source or configuration conflict. With
`--json` a status is printed on every exit."""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import os
import shlex
import sys
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import psycopg
import psycopg_pool

from relay.application import authority
from relay.cli import terminal
from relay.cli.selection import NoProject, select_project
from relay.ingest import approvals, claims, projections, runs, verify
from relay.ingest.inventory import SENSITIVE, Limits
from relay.persistence.database import Pool

SCHEMA = "relay.ingest.status/1"
SUBCOMMANDS = (
    "status", "report", "resume", "forget", "abandon", "claims", "proposals", "allowed", "discover",
    "architecture", "behaviours", "verify", "questions", "ask", "review", "reviews",
    "publish", "readiness", "handoff-check", "refresh", "history",
)  # fmt: skip
KEEPING = (
    "read the working versions of changed and untracked files, and copy the bytes read "
    "into Relay's store, where they stay until `relay ingest forget RUN`. No command "
    "returns them. " + projections.SENSITIVE_SENTENCE
)


def add_parser(commands: Any, which: str) -> None:
    ingesting = commands.add_parser(
        "ingest",
        help="learn an existing repository: its inventory, claims, behaviours, tests and theory",
        description=f"{__doc__}\n\nA proposal:\n\n{claims.EXAMPLE}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ingesting.add_argument(
        "words",
        nargs="*",
        help="PATH (default: .), or one of: status, report, resume RUN, forget RUN, "
        "claims [propose FILE | show CLAIM | publish], proposals",
    )
    ingesting.add_argument(
        "--scope",
        action="append",
        default=[],
        help="a directory, from the checkout's root, or a glob",
    )
    ingesting.add_argument("--include-dirty", action="store_true", help=KEEPING)
    ingesting.add_argument("--verify", default="none", help="none (the others are not built)")
    ingesting.add_argument(
        "--collaboration",
        default="auto",
        help="who reviews the run's claims: auto (Codex if it can be had, else Claude), "
        "claude, or claude,codex (Codex or nothing)",
    )
    ingesting.add_argument(
        "--depth", default="standard", help="recorded on the run; nothing uses it yet"
    )
    ingesting.add_argument(
        "--budget",
        help="for limit: the most the run's calls may cost in USD at API prices, or none; "
        "on a new run: recorded",
    )
    ingesting.add_argument(
        "--at-this-commit",
        action="store_true",
        help="with --project: of a commit that is not the project's trunk, and marked so",
    )
    ingesting.add_argument(
        "--dry-run", action="store_true", help="say what a run would do; write nothing"
    )
    ingesting.add_argument("--resume", metavar="RUN", help="the same as `relay ingest resume RUN`")
    ingesting.add_argument("--run", help="for status and report: which run (default: the latest)")
    ingesting.add_argument("--max-files", help="files inventoried (default 50000)")
    ingesting.add_argument("--max-kept-bytes", help="bytes of working files kept")
    ingesting.add_argument(
        "--sensitive",
        action="append",
        default=[],
        metavar="PATTERN",
        help="a name or path never opened or kept, besides the built-in ones and those in "
        ".relay/sensitive-files of the checkout",
    )
    ingesting.add_argument("--days", help="for allow: how long the approval runs (default 30)")
    ingesting.add_argument(
        "--with-uncommitted",
        action="store_true",
        help="for allow: also cover uncommitted source that a run made with --include-dirty kept",
    )
    ingesting.add_argument("--calls", help="for limit: how many ingestion calls the run may make")
    ingesting.add_argument(
        "--request-id", help="for allow, disallow, limit and discover: repeat a request"
    )
    ingesting.add_argument(
        "--finish",
        action="store_true",
        help="for discover: only put right what earlier commands left, and make no call",
    )
    ingesting.add_argument(
        "--stage",
        choices=("architecture", "behaviour"),
        help="for discover: what the model is asked about (default architecture)",
    )
    ingesting.add_argument("--capability", help="for behaviours: only those of this capability")
    ingesting.add_argument("--claim", action="append", default=[], help="for review: a claim")
    ingesting.add_argument(
        "--with", dest="with_", choices=("codex", "claude"), help="for review: who reviews"
    )
    ingesting.add_argument("--rounds", dest="review_rounds", help="for review: its limit (1 to 3)")
    ingesting.add_argument(
        "--send-authored",
        action="store_true",
        help="for review: claims a person handed in may be sent to this reviewer",
    )
    ingesting.add_argument(
        "--informed-by", help="for review: a decision of the Product Owner's to carry to it"
    )
    ingesting.add_argument(
        "--send-to",
        action="append",
        default=[],
        help="for review respond: a provider this response may be sent to",
    )
    ingesting.add_argument("--about", help="for ask: the claim the question is about")
    ingesting.add_argument("--component", help="for readiness: one component, by its path")
    ingesting.add_argument(
        "--since", help="for refresh: the commit of an accepted theory version to refresh from"
    )
    ingesting.add_argument(
        "--full", action="store_true", help="for refresh: reanalyse everything, even unchanged"
    )
    ingesting.add_argument(
        "--retry", help="for refresh --resume and discover: a new attempt after this one"
    )
    ingesting.add_argument(
        "--again",
        action="store_true",
        help="for discover and review: another of what was done before",
    )
    ingesting.add_argument("--limit", type=int, help="for history: how many versions")
    ingesting.add_argument(
        "--reconcile",
        action="store_true",
        help="for refresh --resume: refresh again from the version accepted now",
    )
    ingesting.add_argument(
        "--publish-partial",
        action="store_true",
        help="for refresh --resume: publish what is known, with the rest unresolved",
    )
    ingesting.add_argument(
        "--accept-limitation",
        action="store_true",
        help="for answer: accept a failing baseline, as shown, as a known limitation",
    )
    ingesting.add_argument("--text", dest="answer_text", help="for answer: what you answer")
    ingesting.add_argument("--defer", action="store_true", help="for answer: not now")
    ingesting.add_argument("--unknown", action="store_true", help="for answer: it is not known")
    ingesting.add_argument(
        "--not-applicable", action="store_true", help="for answer: the question does not apply"
    )
    ingesting.add_argument(
        "--intended", help="for answer: the claim that states the rule that is meant"
    )
    ingesting.add_argument("--timeout", help="for verify allow: seconds a run of it may take")
    ingesting.add_argument("--runs", help="for verify allow: how many executions (default 3)")
    ingesting.add_argument("--in", dest="directory", help="for verify propose: the directory")
    ingesting.add_argument("--status", help="for claims: only those asserted with this status")
    ingesting.add_argument(
        "--disputed",
        action="store_true",
        help="for claims and behaviours: only those a recorded contradiction touches",
    )
    ingesting.add_argument(
        "--conflicts",
        action="store_true",
        help="for behaviours: only where a document says otherwise than what is inferred",
    )
    ingesting.add_argument("--json", action="store_true", help="a versioned status, on every exit")
    ingesting.add_argument("--project", help=which)


def as_a_decision(asked: argparse.Namespace) -> str:
    """One of ingest's three decisions as the deciding path takes it: one text holding
    everything that was asked. Raises `ValueError`, saying why, if the command is not one
    of them as typed."""
    if asked.words[0] == "verify":
        return _a_verify_decision(asked)
    if asked.words[0] == "answer":
        return _an_answer(asked)
    doing, rest = asked.words[0], asked.words[1:]
    takes = {
        "allow": {"days", "with_uncommitted"},
        "disallow": set(),
        "limit": {"calls", "budget"},
        "release": set(),
    }[doing] | {"project", "request_id", "words"}
    given = {
        name
        for name, value in vars(asked).items()
        if name not in ("command", "verb", "target", "text", "reason")
        and value not in (None, False, [], "none", "auto", "standard")
    }
    if stray := sorted(given - takes):
        named = ", ".join("--" + each.replace("_", "-") for each in stray)
        raise ValueError(f"`relay ingest {doing}` does not take {named}: nothing was done")
    if len(rest) != 1:
        raise ValueError(
            f"`relay ingest {doing}` takes one "
            + {"limit": "run", "release": "call"}.get(doing, "provider")
        )
    if any("|" in str(each) for each in (rest[0], asked.days, asked.calls, asked.budget)):
        raise ValueError("that is not something that can be asked")
    if doing == "allow":
        covers = "yes" if asked.with_uncommitted else "no"
        return f"allow|{rest[0]}|{asked.days or approvals.DEFAULT_DAYS}|{covers}"
    if doing == "disallow":
        return f"disallow|{rest[0]}"
    if doing == "release":
        return f"release|{rest[0]}"
    if asked.calls is None and asked.budget is None:
        raise ValueError(
            "`relay ingest limit RUN` sets --calls, --budget, or both: neither was given"
        )
    return f"limit|{rest[0]}|{asked.calls or 'keep'}|{asked.budget or 'keep'}"


def as_a_challenge(asked: argparse.Namespace) -> str:
    """`relay challenge CLAIM …` or `relay challenge resolve CHALLENGE …`, as the deciding
    path takes it: everything that was asked, as JSON after the verb. Raises `ValueError`,
    saying why, if the command is not one of them as typed."""
    import json

    words = list(asked.words)
    kinds = [each for each in ("uphold", "dismiss", "acknowledge") if getattr(asked, each)]
    making = {"because": asked.because, "cite": asked.cite, "investigate": asked.investigate_text,
              "settled-by": asked.settled_by, "provider": asked.provider, "run": asked.run,
              "version": asked.theory_version}  # fmt: skip
    if words[0] == "resolve":
        if len(words) != 2:
            raise ValueError("`relay challenge resolve` takes one challenge, by its identity")
        if stray := [f"--{name}" for name, value in making.items() if value]:
            raise ValueError(f"`relay challenge resolve` does not take {', '.join(stray)}")
        if len(kinds) != 1:
            raise ValueError("a resolution is one of: --uphold, --dismiss, --acknowledge")
        return "challenge-resolve|" + json.dumps(
            {"challenge": words[1], "kind": kinds[0], "text": asked.answer_text}
        )
    if len(words) != 1:
        raise ValueError("`relay challenge` takes one claim, by its identity")
    if kinds or asked.answer_text is not None:
        raise ValueError(
            "--uphold, --dismiss, --acknowledge and --text are for `relay challenge resolve`"
        )
    missing = [f"--{name}" for name in ("because", "investigate", "settled-by", "cite")
               if not making[name]]  # fmt: skip
    if missing:
        raise ValueError(
            f"a challenge names the claim, its counterevidence, what to investigate and what "
            f"would settle it: {', '.join(missing)} not given"
        )
    return "challenge|" + json.dumps({
        "claim": words[0], "run": asked.run, "version": asked.theory_version,
        "because": asked.because, "cites": list(asked.cite),
        "investigate": asked.investigate_text, "settled_by": asked.settled_by,
        "provider": asked.provider,
    })  # fmt: skip


async def challenging(asked: argparse.Namespace, opened: Any) -> int:
    """`relay challenge investigate CHALLENGE` and `relay challenges`: what needs no
    passphrase. Investigating is a call to a counterpart, under its approval."""
    import json

    from relay.cli.selection import select_project
    from relay.ingest import challenges

    async with opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            if asked.command == "challenges":
                listed = await challenges.listed(pool, project, asked.open)
                if asked.json:
                    print(json.dumps({"schema": SCHEMA, "challenges": listed}, indent=2))
                for each in [] if asked.json else listed:
                    print(
                        _line("", f"{each['challenge']}: {each['state']}, of claim {each['claim']}")
                    )
                    print(_line("  ", f"because: {each['because']}"))
                    inquiry = each["investigation"]
                    print(_line("  ", f"investigation: {inquiry['state']}"
                                + (f" ({inquiry['why']})" if inquiry.get("why") else "")
                                + (f": {inquiry['verdict']}" if inquiry.get("verdict") else "")))  # fmt: skip
                if not listed and not asked.json:
                    print("No challenge.")
                return 0
            if len(asked.words) != 2:
                raise runs.Refused("`relay challenge investigate` takes one challenge")
            providers = await _reviewers(pool, broker, project)
            requires = bool(providers.pop("requires", False))
            done = await challenges.investigate(
                pool, providers, project=project, challenge=asked.words[1],
                provider=asked.provider, installation_requires=requires,
            )  # fmt: skip
        except (runs.Refused, LookupError) as refused:
            print(f"relay: {claims._plain(str(refused))}", file=sys.stderr)
            return 2
    inquiry = done["investigation"]
    if asked.json:
        print(json.dumps({"schema": SCHEMA, **done}, indent=2, default=str))
    else:
        print(_line("", f"investigation of challenge {done['challenge']}: {inquiry['state']}"
                    + (f" ({inquiry['why']})" if inquiry.get("why") else "")))  # fmt: skip
    return 0 if inquiry["state"] in ("bound", "answered") else 3


def _an_answer(asked: argparse.Namespace) -> str:
    """`relay ingest answer QUESTION …`, as the deciding path takes it. The text is last,
    since it may hold anything."""
    kinds = [
        name
        for name, given in (("answered", asked.answer_text is not None or asked.intended
                             or asked.accept_limitation),
                            ("deferred", asked.defer), ("unknown", asked.unknown),
                            ("not_applicable", asked.not_applicable))
        if given
    ]  # fmt: skip
    takes = {"project", "request_id", "words", "answer_text", "defer", "unknown",
             "not_applicable", "intended", "run", "accept_limitation"}  # fmt: skip
    given = {
        name
        for name, value in vars(asked).items()
        if name not in ("command", "verb", "target", "text", "reason")
        and value not in (None, False, [], "none", "auto", "standard")
    }
    if stray := sorted(given - takes):
        named = ", ".join("--" + each.replace("_", "-") for each in stray)
        raise ValueError(f"`relay ingest answer` does not take {named}: nothing was done")
    if len(asked.words) != 2:
        raise ValueError("`relay ingest answer` takes one question, by its identity")
    if len(kinds) != 1:
        raise ValueError(
            "an answer is one of: --text (with or without --intended), --defer, --unknown, "
            "--not-applicable"
        )
    if "|" in asked.words[1] or "|" in (asked.intended or ""):
        raise ValueError("that is not something that can be asked")
    accepting = "accept" if asked.accept_limitation else ""
    return (
        f"answer|{asked.words[1]}|{kinds[0]}|{asked.intended or ''}|{accepting}|"
        f"{asked.answer_text or ''}"
    )


def _a_verify_decision(asked: argparse.Namespace) -> str:
    """`relay ingest verify allow|disallow COMMAND`, as the deciding path takes it."""
    doing, rest = asked.words[1], asked.words[2:]
    takes = ({"timeout", "runs", "days"} if doing == "allow" else set()) | {
        "project", "request_id", "words",
    }  # fmt: skip
    given = {
        name
        for name, value in vars(asked).items()
        if name not in ("command", "verb", "target", "text", "reason")
        and value not in (None, False, [], "none", "auto", "standard")
    }
    if stray := sorted(given - takes):
        named = ", ".join("--" + each.replace("_", "-") for each in stray)
        raise ValueError(f"`relay ingest verify {doing}` does not take {named}: nothing was done")
    if len(rest) != 1:
        raise ValueError(f"`relay ingest verify {doing}` takes one command, by its identity")
    if any("|" in str(each) for each in (rest[0], asked.timeout, asked.runs, asked.days)):
        raise ValueError("that is not something that can be asked")
    if doing == "disallow":
        return f"verify-disallow|{rest[0]}"
    return (
        f"verify-allow|{rest[0]}|{asked.timeout or verify.DEFAULT_TIMEOUT}|"
        f"{asked.runs or verify.DEFAULT_USES}|{asked.days or verify.DEFAULT_DAYS}"
    )


def _limits(asked: argparse.Namespace) -> Limits:
    changed = {}
    for option, name in (("max_files", "files"), ("max_kept_bytes", "kept")):
        written = getattr(asked, option)
        if written is not None:
            if not written.isdigit():
                raise runs.Refused(
                    f"--{option.replace('_', '-')} takes a number that is not negative"
                )
            changed[name] = int(written)
    return dataclasses.replace(Limits(), **changed)


def _text(outcome: dict[str, Any]) -> str:
    said = [
        f"{name.replace('_', ' ')}: {value}"
        for name, value in outcome.items()
        if not isinstance(value, dict | list) and value is not None
    ]
    said += [
        f"{name.replace('_', ' ')}: " + ", ".join(f"{k} {v}" for k, v in value.items())
        for name, value in outcome.items()
        if isinstance(value, dict) and value
    ]
    return "\n".join(said)


async def _trunk_of(pool: Pool, run: str) -> str | None:
    """The remote's trunk, observed now, where the run is the accepted theory's: the only
    case in which `status` says whether a refresh is due. None where it is not, or where
    it could not be read."""
    from relay.ingest import theory

    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT p.* FROM ingest_accepted_theory a JOIN ingest_theories t USING (theory_id) "
                "JOIN projects p ON p.project_id = a.project_id WHERE t.run_id::text = %s",
                (run,),
            )
        ).fetchone()
    if row is None:
        return None
    observed = await theory.observe_trunk(dict(row), "")
    head: str | None = observed["commit"]
    return head


def _not_analysed_text(said: dict[str, Any]) -> list[str]:
    """What no model was given, as `status` and `report` say it (I-10, C-8)."""
    lines = [
        _line("not analysed: ", f"discovery {each['key']}, {each['state']}"
              + (f": {each['why']}" if each["why"] else ""))
        for each in said["discovery_owed"]
    ]  # fmt: skip
    for component, reasons in said["left_out"].items():
        lines.append(
            _line(f"not analysed: {component}: ",
                  "; ".join(f"{count} file(s) that {why}" for why, count in reasons.items()))
        )  # fmt: skip
    for each in said["not_listed"]:
        lines.append(_line("not analysed: ", f"{each['directory']}, not listed: {each['reason']}"))
    return lines


def _status_text(said: dict[str, Any]) -> str:
    """`relay ingest status`, as the brief asks it be said: status, the last published
    version, what holds the run up, model spend, the baseline and the next action."""
    plain = {
        name: value for name, value in said.items()
        if name not in ("theory", "readiness", "blockers", "baseline", "spend", "trunk", "next",
                        "observed_behaviours_why", "not_analysed")
    }  # fmt: skip
    lines = [_text(plain)]
    theory = said["theory"]
    now = theory["accepted_now"]
    lines.append(
        "theory accepted now: "
        + ("none" if now is None else f"version {now['version']}, of {now['commit'][:12]}")
    )
    mine = theory["of_this_run"]
    if mine is not None:
        lines.append(
            f"this run's latest publication: {mine['state']}"
            + (f", version {mine['version']}" if mine["version"] is not None else "")
            + (f" ({'; '.join(mine['why_not'])})" if mine["why_not"] else "")
        )
    readiness = said["readiness"]
    if isinstance(readiness, str):
        lines.append(f"readiness: {readiness}")
    else:
        lines.append(f"readiness, as assessed at {readiness['assessed_at']} "
                     f"({readiness['applies_now']}):")  # fmt: skip
        for each in readiness["components"]:
            first = each["first_gate_not_held"]
            lines.append(
                _line("  ", f"{each['component']}: {each['level'].replace('_', ' ')}"
                      + ("" if first is None else f"; not {each['next_level'].replace('_', ' ')}: "
                         f"{first['gate']}"))
            )  # fmt: skip
    blockers = said["blockers"]
    lines.append(
        "holding it up: "
        + (", ".join(f"{name.replace('_', ' ')} {value}" for name, value in blockers.items()
                     if name not in ("calls_left", "approvals_in_force") and value) or "nothing")
        + f"; calls left {'no limit' if blockers['calls_left'] is None else blockers['calls_left']}"
        + f"; approvals in force: {', '.join(blockers['approvals_in_force']) or 'none'}"
    )  # fmt: skip
    for each in said["baseline"]:
        lines.append(
            _line("baseline: ", f"{each['command']} in {each['directory']}: {each['history']}")
        )
    lines.extend(_not_analysed_text(said["not_analysed"]))
    lines.append(f"behaviours observed: {said['observed_behaviours']} "
                 f"({said['observed_behaviours_why']})")  # fmt: skip
    spend = said["spend"]
    lines.append(
        f"spend: observed {spend['observed_usd']} USD; estimated {spend['estimated_usd']} USD"
        + (f" (from {', '.join(spend['estimated_from'])})" if spend["estimated_from"] else "")
        + f"; {spend['calls_of_unknown_cost']} call(s) of unknown cost. {spend['note']}."
    )
    if said["trunk"]["behind"]:
        lines.append(f"the trunk has moved to {said['trunk']['head'][:12]}")
    lines.append(f"next: {said['next'] or 'nothing is owed'}")
    return "\n".join(lines)


def _line(indent: str, text: str) -> str:
    """One line of what Relay says, whatever is in the text an author or a repository
    supplied: a key, a scope, a reason, a file's name (I-2-B1.9)."""
    return indent + claims._plain(text)


def _claim_text(claim: dict[str, Any]) -> str:
    said = [
        _line("", f"{claim['claim']}  [{claim['kind']}, scope {claim['scope']}]"),
        _line("  ", claim["statement"]),
        _line("  ", f"asserted: {claim['asserted_status']}, by {claim['asserted_by']}"),
        *([f"  about: {claims.ABOUT[claim['basis']]}"] if claim.get("basis") else []),
        _line(
            "  ",
            f"confidence as asserted: {claim['confidence']} ({claim['confidence_rationale']})",
        ),
    ]
    if claim["disputed"]:
        said.append("  disputed by: " + "; ".join(claim["disputed_by"]))
    for cited in claim["citations"]:
        # A citation is already one exact line: its path is quoted with every space kept.
        said.append(
            f"  Relay checked the citation ({cited['relationship']}) at "
            f"{cited['citations_checked_at']}: {cited['citation']}. Its bytes: {cited['bytes']}"
        )
    for relation in claim["relations"]:
        said.append(
            f"  {relation['type']} {relation['claim']}"
            + (" (proposed only)" if relation["proposed_only"] else "")
        )
    for by in claim["supersession_proposed_by"]:
        said.append(f"  a supersession is proposed by {by}; this claim is still current")
    return "\n".join(said)


def _architecture_text(view: dict[str, Any]) -> str:
    """The architecture view, to be read in a terminal and followed by identity."""
    said = [
        (
            f"Architecture of run {view['run']}, commit {view['commit']}, claims revision "
            f"{view['claims_revision']}."
        ),
        (
            "These are claims, each as asserted by whoever handed it in. Relay checked that "
            "each citation exists, and not that it supports its claim."
        ),
    ]
    titles = {
        "implemented": "What the code does",
        "documented_intent": "What a document says is intended",
        "not_said": "Not said whether of the code or of an intention",
    }
    for scope, groups in view["scopes"].items():
        said += ["", _line("", f"== {scope}")]
        for group, title in titles.items():
            if not groups[group]:
                continue
            said.append(f"-- {title}")
            for claim in groups[group]:
                said.append(_claim_text(claim))
                if claim["from"]:
                    said.append(_line("  ", f"from: {claim['from']}"))
    if not view["scopes"]:
        said += ["", "No claim about the architecture is recorded for this run."]
    said += ["", "What was and was not covered:"]
    covered = view["not_covered_by_the_run"]
    said.append(_line("  ", "the run inventoried: " + ", ".join(covered["scopes"])))
    for each in covered["not_listed"]:
        said.append(_line("  ", f"not listed by the run: {each}"))
    for call in view["calls"]:
        left = "; ".join(f"{count} that {why}" for why, count in call["left_out"].items())
        said.append(
            _line(
                "  ",
                f"call {call['call']} ({call['state']}), asked about {', '.join(call['asked'])}: "
                + (
                    f"{call['files_supplied']} file(s) were supplied to it"
                    if call["launched"]
                    else f"no provider was launched: nothing was supplied, of the "
                    f"{call['files_admitted']} file(s) it was admitted with"
                    if call["launched"] is False
                    else f"whether a provider was launched is not known: it was admitted "
                    f"with {call['files_admitted']} file(s)"
                )
                + f". Left out: {left or 'nothing'}",
            )
        )
    if not view["calls"]:
        said.append("  No architecture call has been made for this run.")
    said.append(
        "  A file supplied to a call was available to the model. Nothing records that it was read."
    )
    return "\n".join(said)


async def _claims(
    asked: argparse.Namespace, pool: Pool, doing: str, words: list[str], run: str | None,
    project: str, ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest claims …` and `relay ingest proposals`."""
    what = words[0] if doing == "claims" and words else "list"
    if (asked.status is not None or asked.disputed) and (doing != "claims" or what != "list"):
        return ended(2, "refused", "--status and --disputed are for `relay ingest claims`")
    if doing == "claims" and what == "propose":
        if len(words) != 2:
            return ended(2, "refused", "`relay ingest claims propose FILE` takes one file")
        try:
            # No more of it is read than a proposal may be, and one byte (I-2-B1.10).
            with open(words[1], "rb") as handed:  # noqa: ASYNC230 - one bounded read
                data = handed.read(claims.LARGEST_PROPOSAL + 1)
        except OSError as cannot:
            return ended(2, "refused", f"{words[1]} could not be read: {cannot.strerror}")
        receipt = await claims.propose(
            pool, data, project=project, by=f"operator:{getpass.getuser()}", run=asked.run
        )
        found = await runs.read(pool, receipt["run"])
        note = None
        if found is not None:
            # The proposal is judged and recorded. Whatever becomes of its file, the
            # receipt is what is answered, and the file is said of apart (I-2-B3.1).
            try:
                note = (await _write_claims(pool, found))["note"]
            except (runs.Refused, OSError) as cannot:
                note = (
                    f"claims.md was not written: {cannot}. The claims are recorded; `relay "
                    "ingest claims publish` writes them"
                )
        if not asked.json:
            again = (
                " (handed in before: this is the receipt it had then)"
                if receipt["replayed"]
                else ""
            )
            print(
                f"proposal {receipt['proposal']}{again}: {len(receipt['recorded'])} claim(s) "
                f"recorded, {len(receipt['refused'])} refused; claims revision "
                f"{receipt['claims_revision']}"
            )
            for each in receipt["recorded"]:
                print(_line("  ", f"recorded {each['key']}: {each['claim']}"))
                for dropped in each["dropped_relations"]:
                    print(_line("    ", f"relation dropped: {dropped}"))
            for each in receipt["refused"]:
                print(_line("  ", f"refused {each['key']} ({each['check']}): {each['reason']}"))
            for line in _behaviour_decisions(receipt):
                print(line)
            print(
                "Relay checked that each citation exists. It did not check that any of them "
                "supports its claim."
            )
            if note:
                print(f"relay: warning: {note}", file=sys.stderr)
        return ended(0, "judged", None, receipt=receipt, warnings=[note] if note else [])
    if doing == "claims" and what == "show":
        if len(words) != 2:
            return ended(2, "refused", "`relay ingest claims show CLAIM` takes one claim")
        async with pool.connection() as connection:
            try:
                of = await (
                    await connection.execute(
                        "SELECT c.run_id FROM ingest_claims c JOIN ingestion_runs r USING (run_id) "
                        "WHERE c.claim_id = %s AND r.project_id = %s",
                        (uuid.UUID(words[1]), project),
                    )
                ).fetchone()
            except ValueError:
                of = None
        if of is None:
            return ended(2, "refused", f"{project} has no claim {words[1]}")
        everything = claims.shown(await claims.read(pool, str(of["run_id"])))
        one = next(each for each in everything if each["claim"] == str(uuid.UUID(words[1])))
        related = [
            each for each in everything
            if each["claim"] in {relation["claim"] for relation in one["relations"]}
            or any(relation["claim"] == one["claim"] for relation in each["relations"])
        ]  # fmt: skip
        if not asked.json:
            print(_claim_text(one))
            print(f"  proposal: {one['proposal']}")
            for each in related:
                print("related:\n" + _claim_text(each))
        return ended(0, "shown", None, claim=one, related=related)
    if run is None:
        return ended(2, "refused", f"{project} has no ingestion run")
    found = await claims.read(pool, run)
    if found["project_id"] != project:
        return ended(2, "refused", f"run {run} is not of {project}")
    if doing == "claims" and what == "publish":
        whole = await runs.read(pool, run)
        assert whole is not None
        # What is said is of the revision the publisher had under its lock, and of
        # whether its file is in place: not of anything read before (I-2-B2.5).
        outcome = await _write_claims(pool, whole)
        revision, note = outcome["claims_revision"], outcome["note"]
        message = note or (
            f"claims revision {revision} of run {run} is at .relay/ingest/runs/{run}/claims.md"
            if revision
            else f"run {run} has no claims: nothing was written"
        )
        if not asked.json:
            print(message)
        return ended(
            0,
            "published" if outcome["in_place"] else "not_written",
            None,
            run=run,
            claims_revision=revision,
            in_place=outcome["in_place"],
            warnings=[note] if note else [],
        )
    if doing == "proposals":
        receipts = [each["receipt"] for each in found["proposals"]]
        if not asked.json:
            for each in receipts:
                print(
                    f"{each['proposal']}  by {each['handed_in_by']} at {each['judged_at']}: "
                    f"{len(each['recorded'])} claim(s) recorded, {len(each['refused'])} refused"
                )
                for refused in each["refused"]:
                    print(
                        _line(
                            "  ",
                            f"refused {refused['key']} ({refused['check']}): {refused['reason']}",
                        )
                    )
                for line in _behaviour_decisions(each):
                    print(line)
            if not receipts:
                print(f"run {run} has had no proposal")
        return ended(0, "listed", None, run=run, proposals=receipts)
    if what != "list":
        return ended(2, "refused", f"`relay ingest claims {what}` is not a command")
    if asked.status is not None and asked.status not in claims.ASSERTABLE:
        return ended(2, "refused", f"--status takes one of {', '.join(claims.ASSERTABLE)}")
    listed = [
        each
        for each in claims.shown(found)
        if (asked.status is None or each["asserted_status"] == asked.status)
        and (not asked.disputed or each["disputed"])
    ]
    if not asked.json:
        print(
            f"run {run}, claims revision {found['claims_revision']}: {len(listed)} claim(s). "
            "Relay checked that each citation exists, and not that it supports its claim."
        )
        for each in listed:
            print(_claim_text(each))
    return ended(
        0, "listed", None, run=run, claims_revision=found["claims_revision"], claims=listed
    )


def exit_for(state: str) -> int:
    """The command's exit for how a discovery ended: 0 where there is something to show
    for it, a plan or a judged proposal; 4 where a call was admitted and gave nothing to
    record, whatever it cost (I-3-B1.8)."""
    return 0 if state in ("planned", "applied") else 4


async def _means_for(relay: Any, pool: Pool, packages: Path, stage: str) -> tuple[Any, str] | str:
    """The means of a discovery call of a stage on this host, and the client it launches;
    or why there are none. Shared by `discover` and the refresh workflow."""
    import asyncio

    from relay.application.redaction import known_secrets
    from relay.ingest import calls
    from relay.providers.boundary_suite import runtime_now
    from relay.providers.claude import resolved
    from relay.providers.confinement import boundary_digest
    from relay.providers.definitions import DEFAULT_DEFINITIONS, find_definition, search_path
    from relay.runtime import profile_of, stated_policy

    role = calls.STAGES[stage][0]
    # One executable, found once: the one whose runtime is asked about, the one a pass
    # is required for, and the one that is launched (I-3-B1.4).
    binary = resolved(str(relay.settings.get("cli", "claude")))
    configured = [Path(each) for each in relay.settings.get("definitions", [])]
    try:
        definition = find_definition(
            DEFAULT_DEFINITIONS[role], search_path(configured, project=None, home=Path.home())
        )
    except (LookupError, OSError, ValueError) as missing:
        who = "Archaeologist" if stage == calls.STAGE else "Behaviour Archaeologist"
        return f"the {who}'s agent definition was not found: {missing}"
    async with pool.connection() as connection:
        policy = await stated_policy(connection)
    profile = profile_of(relay.settings, role)
    means = calls.Means(
        packages=packages,
        definition=definition,
        model=profile.model,
        timeout=profile.timeout,
        runtime=await asyncio.to_thread(runtime_now, policy, binary),
        boundaries=relay.boundaries,
        stated=stated_policy,
        digest_of=boundary_digest,
        effort=profile.effort,
        budget_usd=profile.budget_usd,
        secrets=known_secrets(os.environ),
        runtime_now=lambda: runtime_now(policy, binary),
        stage=stage,
    )
    return means, binary


async def _discover(
    asked: argparse.Namespace, pool: Pool, broker: Any, project: str, run: str | None,
    ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest discover`: one call to a model about a run, through the provider's
    client on this host, or what such a call would be given. The first thing in ingest
    that sends source anywhere (D-33, D-34)."""

    from relay.ingest import calls
    from relay.providers.claude import ClaudeAdapter
    from relay.runtime import assemble

    relay = await assemble(pool, broker)
    packages = Path(relay.settings["workspaces"]) / "ingest-packages"
    if asked.finish:
        # Bound to the run named, before anything is done; and with nothing of the
        # provider or the Archaeologist, which finishing does not need (I-3-B1.7).
        if asked.dry_run or asked.scope or asked.retry or asked.request_id or asked.again:
            return ended(
                2,
                "refused",
                "--finish makes no call, and takes no scope, dry run, retry, again or request",
            )
        only = None
        if asked.run is not None:
            found = await runs.read(pool, asked.run)
            if found is None or found["project_id"] != project:
                return ended(2, "refused", f"{project} has no ingestion run {asked.run}")
            only = found["run_id"]
        recovered = await calls.recover(pool, project, packages, only)
        # And the runs a review of which recovery ended: what their readers see changed
        # too (I-6-B3.8).
        applied = [*await calls.runs_of(pool, recovered["applied"]), *recovered["reviews_ended_in"]]
        recovered["claims_file"] = await _publish_claims(pool, applied)
        unusable = await calls.reasons_of(pool, recovered["unusable"])
        finished: dict[str, Any] = {**recovered, "unusable_because": unusable}
        if not asked.json:
            print(
                f"{len(recovered['applied'])} reply(ies) applied, {len(recovered['unusable'])} "
                f"that could not be applied, {len(recovered['uncertain'])} call(s) found "
                f"abandoned, {len(recovered['removed'])} package(s) removed"
            )
            for call, why in unusable.items():
                print(
                    _line("", f"relay: call {call} was paid for and gave nothing usable: {why}"),
                    file=sys.stderr,
                )
            for note in recovered["claims_file"]:
                print(f"relay: warning: {note}", file=sys.stderr)
            for each in recovered["still_running"]:
                print(
                    f"relay: warning: a provider could not be seen to end: call {each}",
                    file=sys.stderr,
                )
        # A paid call that gave nothing usable is not a success, here as in the command
        # that made it (I-3-B3.9).
        return ended(4 if recovered["unusable"] else 0, "finished", None, recovered=finished)
    stage = asked.stage or calls.STAGE
    waiting = None
    if not asked.dry_run:
        about = await calls._eligible_run(pool, project, run)
        if asked.request_id is not None:
            # A request sent again is what it came to the first time, whatever this host
            # could launch now, and only if it asks what it asked then: decided before
            # anything is recovered, so that a request of another thing changes nothing
            # (C-2, I-10-B1.2, I-10-B2.1).
            try:
                replayed = await calls._replay(
                    pool, project, asked.request_id,
                    calls.request_asked(about["run_id"], stage, tuple(asked.scope),
                                        asked.retry, asked.again),
                )  # fmt: skip
            except runs.Refused as refused:
                return ended(2, "refused", str(refused))
            if replayed is not None:
                return await _discovered(asked, pool, replayed, ended)
        # What an earlier command paid for and did not apply is applied first, before
        # anything of the stage asked for is resolved: it needs none of it, and is then
        # what this command did. A dry run recovers nothing (I-4-R3.4).
        waiting, _ = await calls.resume(pool, project, packages, about["run_id"])
    if waiting is not None and asked.request_id is not None:
        # A command that named a request is held to it: the reply that was waiting is
        # applied and said, and the request is still made as it asked (C-2, I-10-B3.1).
        print(
            f"relay: call {waiting['call']}, made earlier, had a reply recorded and not "
            f"applied: it is {waiting['state']} now",
            file=sys.stderr,
        )
        waiting = None
    if waiting is not None:
        return await _discovered(asked, pool, waiting, ended)
    if not asked.dry_run and asked.request_id is None:
        # Every discovery is a request, said before anything is done: if this command is
        # lost, the same command with `--request-id` is what it came to (C-2,
        # I-10-B1.1).
        asked.request_id = str(uuid.uuid4())
        print(f"request {asked.request_id}", file=sys.stderr)
    made = await _means_for(relay, pool, packages, stage)
    if isinstance(made, str):
        return ended(2, "refused", made)
    means, binary = made
    done = await calls.discover(
        pool, ClaudeAdapter(binary), means, project=project, run=run,
        scopes=tuple(asked.scope), dry_run=asked.dry_run,
        request_id=asked.request_id, retry=asked.retry, again=asked.again,
    )  # fmt: skip
    return await _discovered(asked, pool, done, ended)


async def _discovered(
    asked: argparse.Namespace, pool: Pool, done: dict[str, Any], ended: Callable[..., int]
) -> int:
    """Say how a discovery ended, and publish what it recorded."""
    # A call that gave nothing to record is not a success, whatever it cost (I-3-B1.8).
    code = exit_for(done["state"])
    # A proposal that was recorded is published where the run's claims are. That is
    # apart from the call's outcome, and is said apart (I-3-B2.8).
    published = [] if asked.dry_run else await _publish_claims(pool, [done["run"]])
    done["claims_file"] = published
    if not asked.json:
        left = "; ".join(f"{count} that {why}" for why, count in done["left_out"].items())
        package_was = (
            f"{done['files_given']} file(s), {done['bytes_given']} bytes, "
            f"{done['files_redacted']} with something masked. Left out: {left or 'nothing'}"
        )
        if asked.dry_run:
            print(
                f"A dry run: nothing was sent, written or charged.\nRun {done['run']} would "
                f"give {done['provider']} ({done['model']}), under approval revision "
                f"{done['approval_revision']}: {package_was}"
            )
        else:
            receipt = done.get("receipt")
            said = f" ({done['reason']})" if done["reason"] else ""
            print(_line("", f"call {done['call']}: {done['state']}{said}"))
            if done.get("done_before"):
                print(
                    f"Discovery {done['key']} was done before, by call {done['call']}. No call "
                    "was made now: `--again` makes another attempt."
                )
            elif done.get("replayed"):
                print(
                    f"Request {done['request_id']} was made before, and call {done['call']} is "
                    "its call. No call was made now."
                )
            if done["state"] == "kept":
                # Everything that names its discovery: a retry of another selection is
                # refused (I-10-B3.4).
                named = "".join(
                    [f" --run {done['run']}"]
                    + ([f" --stage {done['stage']}"] if done.get("stage") else [])
                    + [f" --scope {shlex.quote(each)}" for each in done.get("scopes") or ()]
                )
                print(
                    f"its reply is kept as the attempt's evidence and recorded nothing. "
                    f"`relay ingest discover{named} --retry {done['call']}` makes another call."
                )
                receipt = None
            if done.get("resumed"):
                print(
                    f"This is a call made earlier, about {done['stage']}, whose reply had "
                    "been recorded and not applied. No call was made now."
                )
            if done["launched"]:
                print(f"given to {done['provider']} ({done['model']}): {package_was}")
            elif done["launched"] is False:
                print(
                    f"nothing was given to {done['provider']}: the call was admitted, and "
                    f"counted, and no provider was launched. Its package would have been: "
                    f"{package_was}"
                )
            else:
                print(
                    f"whether anything was given to {done['provider']} is not known. The "
                    f"call was admitted with: {package_was}"
                )
            if receipt:
                print(
                    f"its reply became proposal {receipt['proposal']}: {len(receipt['recorded'])} "
                    f"claim(s) recorded, {len(receipt['refused'])} refused. `relay ingest claims` "
                    "shows them. Relay checked that each citation exists, and not that it "
                    "supports its claim."
                )
                if "behaviours" in receipt:
                    print(
                        f"{len(receipt['behaviours']['recorded'])} behaviour(s) recorded, "
                        f"{len(receipt['behaviours']['refused'])} refused. `relay ingest "
                        "behaviours` shows them. Nothing was run: nothing was observed."
                    )
            for note in published:
                print(f"relay: warning: {note}", file=sys.stderr)
    return ended(code, done["state"], None, **done)


class _CommandDoer:
    """What the refresh workflow asks for, made as `discover`, `review` and `verify run`
    make it on this host (I-8-R1.7)."""

    def __init__(self, pool: Pool, broker: Any, project: str) -> None:
        self.pool, self.broker, self.project = pool, broker, project

    async def reanalyse(
        self, run: str, stage: str, scopes: tuple[str, ...], admitted: Any
    ) -> dict[str, Any]:
        from relay.ingest import approvals, calls
        from relay.providers.claude import ClaudeAdapter
        from relay.runtime import assemble

        # The Product Owner's approval first: without it nothing else on this host matters.
        async with self.pool.connection() as connection:
            approval = await approvals.latest(connection, self.project, "claude")
        if approval is None or not approval["in_force"]:
            raise calls.NeedsDecision(
                f"the source of {self.project} is not approved to be given to claude: "
                "`relay ingest allow claude` is the Product Owner's to give"
            )
        relay = await assemble(self.pool, self.broker)
        made = await _means_for(
            relay, self.pool, Path(relay.settings["workspaces"]) / "ingest-packages", stage
        )
        if isinstance(made, str):
            raise calls.NeedsDecision(made)
        means, binary = made
        return await calls.discover(
            self.pool, ClaudeAdapter(binary), means, project=self.project, run=run,
            scopes=scopes, admitted=admitted, planned=True,
        )  # fmt: skip

    async def review(self, run: str, claims_chosen: list[str], created: Any) -> dict[str, Any]:
        from relay.ingest import reviews

        providers = await _reviewers(self.pool, self.broker, self.project)
        requires = bool(providers.pop("requires", False))
        try:
            view = await reviews.start(
                self.pool, providers, project=self.project, run=run, named=claims_chosen,
                installation_requires=requires, created=created,
                # The plan's operation asked for it, and is its authority (I-10-B2.7).
                again=True,
            )  # fmt: skip
        except reviews.Blocked as blocked:
            # Required and not to be had: the refresh waits. Optional: it goes on without.
            return {"blocked": str(blocked)} if requires else {"skipped": True, "why": str(blocked)}
        return {"review": view.get("review"), "state": view.get("state")}

    async def verify(self, run: str, proposal: str, reserved: Any) -> dict[str, Any]:
        import uuid as uuids

        from relay.application.redaction import known_secrets
        from relay.ingest import sandbox
        from relay.runtime import assemble

        relay = await assemble(self.pool, self.broker)
        try:
            said = await sandbox.execute(
                self.pool, sandbox.Engine(), project=self.project, proposal=proposal,
                workspaces=Path(relay.settings["workspaces"]), image=str(relay.settings["image"]),
                secrets=known_secrets(os.environ), run=uuids.UUID(run), reserved=reserved,
            )  # fmt: skip
        except sandbox.NotGranted as not_granted:
            raise runs.Refused(str(not_granted)) from None
        return {"execution": said.get("execution"), "outcome": said.get("outcome")}


async def _walk(
    asked: argparse.Namespace, pool: Pool, broker: Any, run: str, ended: Callable[..., int],
    carried: dict[str, Any],
) -> int:  # fmt: skip
    """Walk a carried refresh's plan, and say where it got to: published as the version
    accepted now (0), stopped for something only a person can give (3), or published and
    not accepted now (8), as `relay ingest publish` says it (I-8-B1.7)."""
    from relay.application.redaction import known_secrets
    from relay.ingest import refresh_flow

    found = await runs.read(pool, run)
    assert found is not None
    walked = await refresh_flow.advance(
        pool, run, _CommandDoer(pool, broker, found["project_id"]), retry=asked.retry,
        publish_partial=asked.publish_partial, bound=tuple(asked.scope),
        secrets=known_secrets(os.environ),
    )  # fmt: skip
    if not asked.json:
        print(_flow_text(walked))
    code = 0 if walked["state"] == "published" else 3 if walked["state"] == "stopped" else 8
    return ended(code, walked["state"], None, carried=carried, **walked)


def _flow_text(walked: dict[str, Any]) -> str:
    if walked["state"] == "stopped":
        lines = [_line("", f"stopped at operation {walked['operation']}: {walked['why']}")]
        lines += [_line("  ", each) for each in walked["needs"]]
        return "\n".join(lines)
    made = walked.get("theory") or {}
    if walked["state"] == "published":
        lines = [_line("", f"published: theory version {made.get('version')} is accepted")]
    else:
        now = made.get("accepted_now")
        lines = [_line("", f"not accepted ({str(made.get('state', walked['state'])).replace('_', ' ')}): "
                           + "; ".join(made.get("details") or made.get("reasons") or [])
                           + (f". The version accepted now is {now['version']}" if now else ""))]  # fmt: skip
    files = walked.get("files") or {}
    for name, state in (files.get("files") or {}).items():
        lines.append(_line("  ", f".relay/knowledge/{name}: {state}"))
    if files.get("note"):
        lines.append(_line("  ", f".relay/knowledge: {files['note']}"))
    return "\n".join(lines)


def _refresh_text(done: dict[str, Any]) -> str:
    """What a refresh found and carried, for a person."""
    baseline = done["baseline"]
    lines = [
        ("A dry run: nothing was written. " if done.get("dry_run") else f"Refresh run {done.get('run')}: ")
        + f"from theory version {baseline['version']} at {baseline['commit'][:12]} to {done.get('commit', '')[:12]}".rstrip(),
        (f"{len(done['changed'])} path(s) changed; {len(done['stale'])} claim(s) stale; "
        f"{len(done['unknown'])} of unknown impact."),
        "Components to reanalyse: " + (", ".join(done["affected_components"]) or "none"),
    ]  # fmt: skip
    if done["wide"]:
        lines.append(
            "A configuration, manifest, lock, build or CI file changed in: "
            + ", ".join(done["wide"])
        )
    if done.get("carried"):
        carried = done["carried"]
        lines.append(
            f"Carried {carried['claims']} claim(s), {carried['behaviours']} behaviour(s); "
            f"{carried['questions_reopened']} question(s) reopened; commands: "
            f"{carried['commands']['carried']} carried, {carried['commands']['no_longer_detected']} "
            "no longer detected. Verification is not carried: it is of the commit it ran against."
        )
    return "\n".join(_line("", each) for each in lines)


def _readiness_text(component: dict[str, Any]) -> list[str]:
    lines = [_line("", f"{component['component']}:")]
    for level in ("discovered", "verified", "maintenance_ready"):
        about = component[level]
        lines.append(f"  {level.replace('_', ' ')}: {'yes' if about['holds'] else 'no'}")
        for gate in about["gates"]:
            lines.append(
                _line("    ", f"{'holds' if gate['holds'] else 'DOES NOT HOLD'}: {gate['gate']}"
                              + ("" if gate["holds"] else f". {gate['why_not']}"))
            )  # fmt: skip
    lines.append(
        "  can: " + ", ".join(
            f"{name.removeprefix('can_').replace('_', ' ')} "
            f"({value if isinstance(value, str) else 'yes' if value else 'no'})"
            for name, value in component["capabilities"].items()
        )
    )  # fmt: skip
    return lines


async def _theory(
    asked: argparse.Namespace, pool: Pool, broker: Any, doing: str, project: str,
    run: str | None, ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest publish`, `readiness` and `handoff-check` (slice I-7)."""
    from relay.application.redaction import known_secrets
    from relay.cli import doctor
    from relay.ingest import theory
    from relay.runtime import settings_of

    if doing == "handoff-check":
        assert run is not None
        findings = await doctor.examine(pool, broker)
        made = await theory.handoff_check(pool, project, run, findings, await settings_of(pool))
        if not asked.json:
            for name, each in made["established"].items():
                print(
                    _line("", f"{name.replace('_', ' ')}: "
                              + ("established" if each["established"] else f"NOT established. {each['why_not']}"))
                )  # fmt: skip
            print(f"integration: {made['integration']}")
            print(
                f"Recorded as check {made['check']}, good until {made['valid_until']}. Nothing "
                "was committed, pushed or started. `relay ingest publish` assesses readiness with it."
            )
        return ended(0, "checked", None, **made)
    if doing == "publish":
        assert run is not None
        made = await theory.publish(pool, project, run, secrets=known_secrets(os.environ))
        files = await theory.project_files(pool, project, known_secrets(os.environ))
        if not asked.json:
            now = made["accepted_now"]
            if made["state"] == "accepted" and now and now["version"] == made["version"]:
                print(f"theory version {made['version']} of {project} is accepted (run {run})")
            elif made["state"] == "accepted":
                print(
                    f"these inputs made theory version {made['version']} of {project}; the "
                    f"version accepted now is {now['version'] if now else 'none'}"
                    + (f", of run {now['run']}" if now else "")
                )
            else:
                print(_line("", f"not accepted ({made['state'].replace('_', ' ')}): "
                                + "; ".join(made["details"] or made["reasons"])))  # fmt: skip
                print(
                    f"The accepted theory is unchanged: version {files['version']}."
                    if files["version"] is not None
                    else "No theory of this project is accepted."
                )
            for name, state in files["files"].items():
                print(_line("  ", f".relay/knowledge/{name}: {state}"))
            if files.get("note"):
                print(_line("  ", f".relay/knowledge: {files['note']}"))
        # 0 only where what these inputs made is the version accepted now (I-7-B3.8).
        current = (
            made["accepted_now"] is not None and made["accepted_now"]["version"] == made["version"]
        )
        return ended(0 if current else 8, made["state"], None, **made, files=files)
    async with pool.connection() as connection:
        accepted = await theory.accepted_of(connection, project)
        the_project = await (
            await connection.execute("SELECT * FROM projects WHERE project_id = %s", (project,))
        ).fetchone()
    if accepted is None:
        return ended(2, "refused", f"no theory of {project} is accepted: `relay ingest publish`")
    assert the_project is not None
    findings = await doctor.examine(pool, broker)
    route = theory.established_by(findings, project)["worker_route"]["established"]
    found = await runs.read(pool, str(accepted["run_id"]))
    assert found is not None
    from relay.ingest import refresh

    observed = await theory.observe_trunk(dict(the_project), str(found["root"]))
    now = await theory.applies_now(
        pool, accepted, observed=observed, configuration=await settings_of(pool), worker_route_now=route,
    )  # fmt: skip
    # What the theory would hold stale at the trunk as observed, before any refresh
    # (failure condition 13).
    from relay.ingest import challenges

    async with pool.connection() as connection:
        since = await refresh.live(connection, accepted, observed["commit"], observed.get("why"))
        # What the Product Owner's challenges since would do to it (I-9-B2.12).
        challenged = await challenges.since_publication(connection, accepted)
    assessed = accepted["content"]["readiness"]
    components = [
        each
        for each in assessed["components"]
        if asked.component is None or each["component"] == asked.component
    ]
    if asked.component is not None and not components:
        return ended(2, "refused", f"the accepted theory has no component {asked.component}")
    if not asked.json:
        print(
            f"Readiness of {project}, as assessed at {assessed['assessed_at']} in theory version "
            f"{accepted['version']}. {assessed['note']}"
        )
        print(
            f"Does that assessment still apply? {now['applies']}: "
            + "; ".join(f"{name.replace('_', ' ')}: {value}" for name, value in now.items()
                        if name not in ("applies", "remote_trunk"))
        )  # fmt: skip
        print(
            _line("", f"Since this theory, at the trunk as observed ({str(since['observed_head'])[:12]}): "
                  + ("unknown: " + str(since.get("why")) if since["state"] == "unknown"
                     else f"{len(since['changed'])} path(s) changed; {len(since['stale'])} claim(s) would be "
                          f"stale, {len(since['unknown'])} of unknown impact"
                          + ("; `relay ingest refresh` brings the theory up to date" if since["changed"] else "")))
        )  # fmt: skip
        for each in challenged:
            print(_line("", f"Since this theory, challenge {each['challenge']} of claim "
                            f"{each['claim']} ({each['state']}): {each['consequence']}"))  # fmt: skip
        for each in components:
            for line in _readiness_text(each):
                print(line)
    return ended(0, "shown", None, version=accepted["version"], theory=str(accepted["theory_id"]),
                 assessed_at=assessed["assessed_at"], applies_now=now, since_accepted=since,
                 challenges_since=challenged, components=components)  # fmt: skip


def _review_text(view: dict[str, Any]) -> str:
    lines = [
        f"review {view['review']}: {view['state']}"
        + (f", {view['ended_as']}" if view["ended_as"] else "")
        + f" ({view['rounds_settled']} of {view['limit_of_rounds']} round(s); a counterpart of "
        f"another provider is {view['counterpart']})"
    ]
    for each in view["attempts"]:
        lines.append(
            f"  round {each['round']}, attempt {each['number']}, by {each['reviewer']}: "
            f"{each['claims_sent']} claim(s) sent, {each['bytes']} bytes"
            + (", settled" if each["settled"] else ", owed" if each["owed"] else ", not settled")
        )
    for claim in view["claims"]:
        lines.append(
            _line("  ", f"claim {claim['claim']}: {claim['standing']}"
                        + (f", by {claim['by']}" if claim["by"] else ""))
        )  # fmt: skip
        for item in claim["items"]:
            lines.append(
                _line(
                    "    ", f"{item['kind']} {item['item']} ({item['state']}): {item['statement']}"
                )
            )
            for cited in item["counterevidence"]:
                lines.append(
                    _line("      ", f"cited against it: {claims.quoted(cited['path'])} lines "
                                    f"{cited['lines'][0]}-{cited['lines'][1]}")
                )  # fmt: skip
            if item["question"]:
                lines.append(f"      question {item['question']}: `relay ingest questions`")
    lines.append(
        "  A reviewer's acceptance does not change what a claim's citations earn. Reaching "
        "the limit of rounds is never acceptance."
    )
    return "\n".join(lines)


async def _reviewers(pool: Pool, broker: Any, project: str) -> dict[str, Any]:
    """For each provider, the means of a review by it on this host, or why it cannot be
    had before a launch. Nothing is launched here beyond asking each client what it is.
    A provider whose calls could be billed beyond a subscription is not available (D-20)."""
    import asyncio

    from relay.application.redaction import known_secrets
    from relay.ingest import calls, reviews
    from relay.providers.boundary_suite import runtime_now
    from relay.providers.claude import ClaudeAdapter, resolved
    from relay.providers.codex import CodexAdapter
    from relay.providers.codex_suite import codex_boundary_digest, codex_runtime_for, host_identity
    from relay.providers.confinement import boundary_digest
    from relay.providers.definitions import DEFAULT_DEFINITIONS, find_definition, search_path
    from relay.runtime import assemble, profile_of, state_directory, stated_policy

    relay = await assemble(pool, broker)
    role = calls.STAGES[calls.REVIEW][0]
    packages = Path(relay.settings["workspaces"]) / "ingest-packages"
    # Said first, whatever then cannot be had: a requirement is not lost with a client
    # (I-6-B1.1).
    made: dict[str, Any] = {
        "requires": relay.settings.get("counterpart", {}).get("ingest") == "required"
    }
    try:
        configured = [Path(each) for each in relay.settings.get("definitions", [])]
        definition = find_definition(
            DEFAULT_DEFINITIONS[role], search_path(configured, project=None, home=Path.home())
        )
    except (LookupError, OSError, ValueError) as missing:
        why = f"the reviewer's agent definition was not found: {missing}"
        return {**made, "claude": why, "codex": why}
    profile = profile_of(relay.settings, role)
    secrets = known_secrets(os.environ)
    billed = [name for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                                "CLAUDE_CODE_USE_VERTEX") if os.environ.get(name)]  # fmt: skip
    async with pool.connection() as connection:
        policy = await stated_policy(connection)
    binary = resolved(str(relay.settings.get("cli", "claude")))
    if billed:
        made["claude"] = (
            f"{', '.join(billed)} is set: its calls could be billed beyond a subscription"
        )
    else:
        made["claude"] = reviews.Reviewer(
            ClaudeAdapter(binary),
            calls.Means(
                packages=packages, definition=definition, model=profile.model,
                timeout=profile.timeout,
                runtime=await asyncio.to_thread(runtime_now, policy, binary),
                boundaries=relay.boundaries, stated=stated_policy, digest_of=boundary_digest,
                effort=profile.effort, budget_usd=profile.budget_usd, secrets=secrets,
                runtime_now=lambda: runtime_now(policy, binary), stage=calls.REVIEW,
                provider="claude",
            ),
        )  # fmt: skip
    # Codex, on this host: its client, its own statement of policy, its own pass.
    billed = [name for name in ("OPENAI_API_KEY", "CODEX_API_KEY") if os.environ.get(name)]
    codex_binary = str(relay.settings.get("codex_cli", "codex"))
    model = str(
        relay.settings.get("profiles", {}).get(role, {}).get("codex_model", "gpt-6.2-astra")
    )
    try:
        host = host_identity(state_directory())
        async with pool.connection() as connection:
            statement = await stated_policy(connection, host)
        adapter = CodexAdapter(codex_binary)
        runtime = await asyncio.to_thread(codex_runtime_for, adapter, host, statement, model, "")
    except Exception as cannot:  # noqa: BLE001 - whatever it is, it is why Codex cannot be had
        made["codex"] = (
            f"its client on this host could not be asked: {type(cannot).__name__}: {cannot}"
        )
        return made

    async def stated_here(connection: Any) -> str | None:
        return await stated_policy(connection, host)

    if billed:
        made["codex"] = (
            f"{', '.join(billed)} is set: its calls could be billed beyond a subscription"
        )
    elif runtime.get("cli") in (None, "", "unavailable"):
        made["codex"] = "its client is not installed, or did not say what it is"
    elif statement is None:
        made["codex"] = f"no remote policy is stated for Codex on this host ({host})"
    elif not await relay.boundaries.holds(codex_boundary_digest(runtime)):
        made["codex"] = "no pass of its boundary suite stands on this host: `relay doctor`"
    else:
        async with pool.connection() as connection:
            approval = await approvals.latest(connection, project, "codex")
        if approval is None or not approval["in_force"]:
            made["codex"] = (
                "the project's source is not approved for it: `relay ingest allow codex`"
            )
        else:
            made["codex"] = reviews.Reviewer(
                adapter,
                calls.Means(
                    packages=packages, definition=definition, model=model, timeout=profile.timeout,
                    runtime=runtime, boundaries=relay.boundaries, stated=stated_here,
                    digest_of=lambda _, at: codex_boundary_digest(at), secrets=secrets,
                    runtime_now=lambda: codex_runtime_for(adapter, host, statement, model, ""),
                    stage=calls.REVIEW, provider="codex",
                ),
            )  # fmt: skip
    return made


async def _review(
    asked: argparse.Namespace, pool: Pool, broker: Any, doing: str, project: str, run: str,
    words: list[str], ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest review …` and `relay ingest reviews`: a counterpart's review of
    claims, in rounds (slice I-6)."""
    from relay.ingest import reviews

    found = await claims.read(pool, run)
    if found["project_id"] != project:
        return ended(2, "refused", f"run {run} is not of {project}")
    if doing == "reviews":
        if words:
            return ended(2, "refused", "`relay ingest reviews` takes no word")
        listed = reviews.shown(found)
        if not asked.json:
            for each in listed:
                print(_review_text(each))
            if not listed:
                print(
                    "No claim of this run has been reviewed: `relay ingest review` makes a review."
                )
        return ended(0, "listed", None, run=run, reviews=listed)
    what = words[0] if words else "start"
    if what not in ("start", "round", "retry", "escalate", "respond"):
        return ended(2, "refused", f"`relay ingest review` does not know {what!r}")
    takes = {"start": 0, "round": 1, "retry": 1, "escalate": 1, "respond": 2}[what]
    if len(words) != (takes + 1 if words else 0):
        return ended(2, "refused", f"`relay ingest review {what}` takes {takes} word(s) after it")
    if asked.send_to and what != "respond":
        return ended(2, "refused", "--send-to is for `relay ingest review respond`")
    if what != "start" and (asked.claim or asked.informed_by or asked.review_rounds):
        return ended(2, "refused", "--claim, --rounds and --informed-by are for a new review")
    if asked.send_authored and what not in ("start", "round", "retry"):
        return ended(2, "refused", "--send-authored is for a review, a round or a retry")
    if what in ("escalate", "respond"):
        whole = await runs.read(pool, run)
        assert whole is not None
        async with pool.connection() as connection, connection.transaction():
            await runs._lock(connection, project)
            row = await (
                await connection.execute(
                    "SELECT * FROM ingest_reviews WHERE review_id::text = %s AND run_id = %s",
                    (words[1].lower(), found["run_id"]),
                )
            ).fetchone()
            if row is None:
                return ended(2, "refused", f"run {run} has no review {words[1]}")
            if what == "escalate":
                made = await reviews.escalate(connection, whole, dict(row))
                done: dict[str, Any] = {"questions": made}
            else:
                if any(each not in approvals.PROVIDERS for each in asked.send_to):
                    return ended(
                        2, "refused", f"--send-to is one of: {', '.join(approvals.PROVIDERS)}"
                    )
                try:
                    with open(words[2], "rb") as handed:  # noqa: ASYNC230 - one bounded read
                        data = handed.read(1024 * 1024 + 1)
                except OSError as cannot:
                    return ended(2, "refused", f"{words[2]} could not be read: {cannot.strerror}")
                done = {"receipt": await reviews.respond(
                    connection, whole, dict(row), data, "operator", list(asked.send_to)
                )}  # fmt: skip
        await _publish_claims(pool, [run])
        view = await reviews.view_of(pool, run, str(row["review_id"]))
        if not asked.json:
            if what == "respond":
                receipt = done["receipt"]
                for each in receipt["responses"]:
                    print(
                        _line(
                            "",
                            f"{each['item']}: "
                            + (each.get("kind") or f"refused: {each['refused']}"),
                        )
                    )
                print(
                    "Sent to nobody: a person's words go to a reviewer only with --send-to."
                    if receipt["not_sent_to_anyone"]
                    else f"May be sent to: {', '.join(receipt['sent_to'])}."
                )
            else:
                print(f"{len(done['questions'])} item(s) escalated, each to a question.")
            print(_review_text(view))
        return ended(0, "responded" if what == "respond" else "escalated", None, **view, **done)
    providers = await _reviewers(pool, broker, project)
    requires = bool(providers.pop("requires", False))
    if what == "start":
        from relay.ingest import requests

        try:
            rounds = int(asked.review_rounds or reviews.DEFAULT_ROUNDS)
        except ValueError:
            return ended(2, "refused", "--rounds is a whole number, from 1 to 3")
        # A review is a request, said before anything is made: the same command with
        # `--request-id` is what it made, and makes no other (C-2, I-10-B1.4).
        wanted = {"run": str(found["run_id"]), "claims": sorted(asked.claim), "with": asked.with_,
                  "rounds": rounds, "send_authored": bool(asked.send_authored),
                  "informed_by": asked.informed_by}  # fmt: skip
        request = asked.request_id or str(uuid.uuid4())
        if asked.request_id is None:
            print(f"request {request}", file=sys.stderr)
        wanted["again"] = bool(asked.again)
        before = await requests.made_by(pool, project, request, "review", wanted)
        if before is not None:
            return await _review_made(asked, pool, run, before, ended,
                                      f"Request {request} was made before, and review {before} "
                                      "is what it made. Nothing was made now.")  # fmt: skip
        bind = requests.binding(project, request, "review", found["run_id"], wanted)
        try:
            view = await reviews.start(
                pool, providers, project=project, run=run, named=list(asked.claim),
                with_=asked.with_, rounds=rounds, installation_requires=requires,
                send_authored=asked.send_authored, informed_by=asked.informed_by,
                created=bind, again=bool(asked.again), blocked_bind=bind,
            )  # fmt: skip
        except reviews.MadeBefore as made:
            # This request is answered by that review, and is bound to it: sent again,
            # it is that review, and makes nothing (I-10-B3.9).
            await requests.record(pool, project, request, "review", found["run_id"], wanted,
                                  made.review)  # fmt: skip
            return await _review_made(asked, pool, run, made.review, ended,
                                      f"Review {made.review} was made before of these claims, "
                                      "as asked now. Nothing was made now: `--again` makes "
                                      "another.")  # fmt: skip
    else:
        from relay.ingest import requests

        if asked.again:
            return ended(2, "refused", "--again is for a new review: nothing was done")
        # A round or a retry is a request too: sent again, it is the attempt it made,
        # and makes no other (C-2, I-10-B2.8).
        wanted = {"review": words[1].lower(), "what": what, "with": asked.with_,
                  "send_authored": bool(asked.send_authored)}  # fmt: skip
        request = asked.request_id or str(uuid.uuid4())
        if asked.request_id is None:
            print(f"request {request}", file=sys.stderr)
        before = await requests.made_by(pool, project, request, "review", wanted)
        if before is not None:
            return await _review_made(asked, pool, run, before, ended,
                                      f"Request {request} was made before, and its attempt of "
                                      f"review {before} is what it made. Nothing was made now.",
                                      await requests.attempt_of(pool, project, request))  # fmt: skip
        view = await reviews.again(
            pool, providers, project=project, review=words[1], retry=what == "retry",
            with_=asked.with_, installation_requires=requires, run=str(found["run_id"]),
            send_authored=asked.send_authored,
            created=requests.binding(project, request, "review", found["run_id"], wanted),
        )  # fmt: skip
    await _publish_claims(pool, [run])
    if not asked.json:
        if view.get("note"):
            print(view["note"])
        print(_review_text(view))
        if view.get("call"):
            print(f"  its call {view['call']} is {view['call_state']}")
    # A round that was settled is something to show for the call; one that was not is not.
    code = 0 if view["call_state"] in ("applied", "nothing to send") else 4
    return ended(code, view["state"], None, **view)


async def _review_made(
    asked: argparse.Namespace,
    pool: Pool,
    run: str,
    review: str,
    ended: Callable[..., int],
    said: str,
    attempt: str | None = None,
) -> int:
    """A review, or an attempt of one, that a request made before: shown, with the exit
    its attempt's call earned, as the command that made it ended: the attempt the
    request made where it is on record, else the review's latest (I-10-B2.9,
    I-10-B3.10)."""
    from relay.ingest import reviews

    view = await reviews.view_of(pool, run, review)
    async with pool.connection() as connection:
        latest = await (
            await connection.execute(
                "SELECT a.call_id, c.state FROM ingest_review_attempts a LEFT JOIN ingest_calls c "
                "USING (call_id) WHERE a.review_id = %s AND (%s::uuid IS NULL OR a.attempt_id = %s) "
                "ORDER BY a.round DESC, a.attempt DESC LIMIT 1",
                (uuid.UUID(review), attempt, attempt),
            )
        ).fetchone()
    if latest is None:
        # Blocked before any attempt: as the command that recorded it ended.
        code, call_state = 3, None
    else:
        call_state = latest["state"] or "nothing to send"
        code = 0 if call_state in ("applied", "nothing to send") else 4
    if not asked.json:
        print(said)
        print(_review_text(view))
    return ended(code, view["state"], None, **view, call_state=call_state, replayed=True)


async def _questions(
    asked: argparse.Namespace, pool: Pool, doing: str, project: str, run: str,
    words: list[str], ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest questions [derive]` and `relay ingest ask`: what is asked of the
    Product Owner, and why. Answering is `relay ingest answer`, which is theirs."""
    from relay.ingest import behaviours, questions

    if doing == "questions" and words not in ([], ["derive"]):
        return ended(2, "refused", "`relay ingest questions` takes `derive`, or nothing")
    made: list[tuple[dict[str, Any], bool]] = []
    if doing == "ask" or words == ["derive"]:
        async with pool.connection() as connection, connection.transaction():
            # The lock first: the revision a question is recorded under is the one that
            # stands then, whoever else is asking (I-6-B2.9).
            await runs._lock(connection, project)
            found = await claims._read(connection, uuid.UUID(run))
            if found["project_id"] != project:
                return ended(2, "refused", f"run {run} is not of {project}")
            everything = claims.shown(found)
            if doing == "ask":
                if asked.about is None or not words:
                    return ended(2, "refused", "`relay ingest ask TEXT... --about CLAIM`")
                made.append(
                    await questions.ask(
                        connection, found, everything, asked.about, " ".join(words), "operator"
                    )
                )
            else:
                made = await questions.derive(
                    connection, found, behaviours.shown(found, everything)
                )
            if any(new for _, new in made):
                at = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
                assert at is not None
                await claims._revise(
                    connection, found["run_id"], found["claims_revision"] + 1, "decision",
                    None, at["at"],
                )  # fmt: skip
        await _publish_claims(pool, [run])
    found = await claims.read(pool, run)
    if found["project_id"] != project:
        return ended(2, "refused", f"run {run} is not of {project}")
    listed = questions.shown(found)
    new = [str(row["question_id"]) for row, is_new in made if is_new]
    if not asked.json:
        for each in listed:
            mark = " (new)" if each["question"] in new else ""
            print(_line("", f"{each['question']}  [{each['state']}]{mark} {each['prompt']}"))
            print(_line("  ", f"holds up: {', '.join(each['holds_up'])}"))
            print(_line("  ", f"why it is asked: {each['why_it_cannot_be_established']}"))
            if each["decision"] is None:
                print(_line("  ", f"without an answer: {each['without_an_answer']}"))
            else:
                decision = each["decision"]
                print(
                    _line(
                        "  ",
                        f"decision {decision['revision']} by {decision['by']}: "
                        f"{decision['kind'].replace('_', ' ')}"
                        + (f". {decision['text']}" if decision["text"] else "")
                        + (f" Intended: claim {decision['intended_claim']}"
                           if decision["intended_claim"] else ""),
                    )
                )  # fmt: skip
            for claim in each["subject"].get("claims", []):
                print(f"  between: claim {claim}")
        if not listed:
            print(
                "No question is asked of this run. `relay ingest questions derive` makes "
                "those that follow by rule from what is recorded."
            )
        else:
            print(
                f"`relay ingest answer QUESTION` is the Product Owner's. {questions.NOT_EVIDENCE}"
            )
    return ended(0, "listed", None, run=run, questions=listed, new=new)


def _execution_text(said: dict[str, Any]) -> str:
    """One execution, for a terminal: the facts first, then what was made of them."""
    lines = [
        f"execution {said['execution']}: {said['outcome']}"
        + (f" ({said['reason']})" if said["reason"] else ""),
        f"  command: {json.dumps(said['argv'])} in {said['directory']}",
        f"  of run {said['run']}, export {said['export'][:16]}, image {said['image']}",
    ]
    policy = said["enforced_policy"]
    if policy:
        lines.append(
            f"  as the engine created it: network {policy['network']}, read-only root "
            f"{policy['read_only_root']}, user {policy['user']}, "
            f"{len(policy['mounts'])} mount(s), none writable; at most "
            f"{said['timeout_seconds']} second(s)"
        )
    if said["launched"]:
        code = "" if said["exit_code"] is None else f", exit code {said['exit_code']}"
        lines.append(
            f"  how it ended, by the engine: {said['ended']}{code}, after "
            f"{said['seconds_it_had']} second(s)"
        )
    report = said["runner_report"]
    lines.append(
        "  the runner's report: not established"
        if report == "not established"
        else f"  the runner's report, by {report['by']}: {report.get('verdict', '')} "
        + ", ".join(f"{count} {name}" for name, count in report["counts"].items())
    )
    for sign in said["signs_of_the_sandbox"]:
        lines.append(_line("  ", f"a sign of the sandbox: {sign['rule']}: {sign['line']}"))
    for name in ("stdout", "stderr"):
        stream = said[name]
        if stream is None:
            continue
        lines.append(
            f"  {name}: {stream['capture']}, {stream['bytes_received']} byte(s) received"
            + (f". {stream['text_note']}" if stream["text_note"] else "")
        )
        for line in (stream["text"] or "").splitlines():
            lines.append(_line("    | ", line))
    lines.append("  Tool versions were not established. This makes no behaviour observed.")
    if said["cleanup_owed"]:
        lines.append("  CLEANUP IS OWED: `relay ingest verify recover` looks again")
    return "\n".join(lines)


async def _verify(
    asked: argparse.Namespace, pool: Pool, broker: Any, project: str, run: str,
    words: list[str], ended: Callable[..., int],
) -> int:  # fmt: skip
    """`relay ingest verify …`: propose a command, see what one would be given, run a
    granted one in the sandbox, and read what was recorded (slice I-5)."""
    import asyncio

    from relay.application.redaction import known_secrets
    from relay.ingest import sandbox
    from relay.runtime import assemble

    what, rest = (words[0] if words else "list"), words[1:]
    found = await runs.read(pool, run)
    if found is None or found["project_id"] != project:
        return ended(2, "refused", f"{project} has no ingestion run {run}")
    if what in ("list", "export", "recover") and rest:
        return ended(2, "refused", f"`relay ingest verify {what}` takes no {' '.join(rest)!r}")
    if asked.directory is not None and what != "propose":
        return ended(2, "refused", "--in is for `relay ingest verify propose`")
    if what == "list":
        async with pool.connection() as connection:
            listed = await verify.listing(connection, found["run_id"])
        if not asked.json:
            print(f"Verification commands of run {run}. {listed['note']}")
            for each in listed["commands"]:
                grant = each["grant"]
                standing = (
                    "not granted"
                    if grant is None
                    else f"granted, revision {grant['revision']}: {grant['used']} of "
                    f"{grant['executions']} execution(s) used, each at most "
                    f"{grant['timeout_seconds']} s, no network"
                    if grant["in_force"]
                    else f"its grant (revision {grant['revision']}) is {grant['standing']}".replace(
                        "in_force", "expired"
                    )
                )
                print(
                    _line(
                        "", f"{each['command']}  {json.dumps(each['argv'])} in {each['directory']}"
                    )
                )
                print(
                    _line(
                        "  ", f"proposed by {each['proposed_by']}, from {each['from']}; {standing}"
                    )
                )
                for need in each["needs"]["recognised"]:
                    print(_line("  ", f"needs: {need}"))
                print(f"  what else it needs: {each['needs']['otherwise']}")
                for execution in each["executions"]:
                    print(_line("    ", f"{execution['execution']}: {execution['outcome']}"))
                if each["executions"]:
                    print(f"  across executions: {each['across_executions']}")
            if not listed["commands"]:
                print("No command is proposed: `relay ingest verify propose` proposes by rule.")
        return ended(0, "listed", None, **listed)
    # Reading a receipt and settling what was left need nothing of the checkout: they
    # are answered before Git is asked anything (I-5-B1.4).
    if what == "show":
        if len(rest) != 1:
            return ended(2, "refused", "`relay ingest verify show` takes one execution")
        try:
            said = await sandbox.shown(pool, rest[0])
        except ValueError, AssertionError:
            return ended(2, "refused", f"{project} has no execution {rest[0]}")
        if said["run"] != str(found["run_id"]):
            return ended(2, "refused", f"execution {rest[0]} is not of run {run}")
        if not asked.json:
            print(_execution_text(said))
        return ended(0, "shown", None, **said)
    if what == "recover":
        done = await sandbox.recover(
            pool, sandbox.Engine(), project, found["run_id"], known_secrets(os.environ)
        )
        if not asked.json:
            print(
                f"{len(done['settled'])} execution(s) settled, {len(done['cleaned'])} "
                f"cleaned up after, {len(done['live'])} with an owner or still running, "
                f"{len(done['owed'])} with cleanup owed"
            )
        return ended(0, "recovered", None, **done)
    if what in ("export", "propose"):
        # A request sent again needs no checkout: the export is built only here
        # (I-10-B2.10).
        export = await asyncio.to_thread(verify.export_of, found)
    if what == "export":
        view = {
            "run": run, "identity": export.identity, "files": len(export.files),
            "bytes": export.size, "exported": [each.path for each in export.files],
            "left_out": [{"path": path, "reason": why} for path, why in export.left_out],
            "not_listed_by_the_run": export.not_listed, "scopes": export.scopes,
        }  # fmt: skip
        if not asked.json:
            print(f"export {export.identity}: {len(export.files)} file(s), {export.size} bytes")
            for path, why in export.left_out:
                print(_line("  ", f"left out: {path}, which {why}"))
            for gap in export.not_listed:
                print(_line("  ", f"not listed by the run; how many is not known: {gap}"))
        return ended(0, "shown", None, **view)
    if what == "propose":
        made: list[tuple[dict[str, Any], bool]] = []
        notes: list[str] = []
        async with pool.connection() as connection, connection.transaction():
            if rest:
                row, new = await verify.propose_in(
                    connection, found, export, rest, asked.directory or ".", "operator"
                )
                made.append((row, new))
            else:
                detected, notes = verify.detect(found, export)
                for each in detected:
                    made.append(
                        await verify.propose_in(
                            connection, found, export, each["argv"], each["directory"], "relay",
                            origin="rule", rule=each["rule"], needs=each["needs"],
                            cited=each["cited"],
                        )
                    )  # fmt: skip
        proposed = [
            {"command": str(row["proposal_id"]), "argv": row["argv"],
             "directory": row["directory"], "new": new}
            for row, new in made
        ]  # fmt: skip
        if not asked.json:
            for each in proposed:
                again = "" if each["new"] else " (proposed before)"
                print(_line("", f"{each['command']}  {json.dumps(each['argv'])} in "
                                f"{each['directory']}{again}"))  # fmt: skip
            for note in notes:
                print(_line("", f"relay: note: {note}"))
            if not proposed:
                print("Relay's rules found no command to propose: propose one after `--`.")
            else:
                print("Nothing was run. `relay ingest verify allow COMMAND` grants one.")
        return ended(0, "proposed", None, run=run, proposed=proposed, notes=notes)
    if what != "run":
        return ended(2, "refused", f"`relay ingest verify` does not know {what!r}")
    if len(rest) != 1:
        return ended(2, "refused", "`relay ingest verify run` takes one command, by its identity")
    # The run that was named governs, and is asked before anything of the installation
    # or the engine is (I-5-B1.4).
    async with pool.connection() as connection:
        named = await verify.proposal_of(connection, project, rest[0])
    if named is None:
        return ended(2, "refused", f"{project} has no verification command {rest[0]}")
    if named["run_id"] != found["run_id"]:
        return ended(
            2, "refused",
            f"command {rest[0]} is of run {named['run_id']}, and not of run {run}: nothing "
            "was done",
        )  # fmt: skip
    from relay.ingest import requests

    # A verification is a request, said before anything is reserved: the same command
    # with `--request-id` is the execution it made, and takes no other use of the grant
    # (C-2, I-10-B1.4).
    wanted = {"run": str(found["run_id"]), "proposal": str(named["proposal_id"])}
    request = asked.request_id or str(uuid.uuid4())
    if asked.request_id is None:
        print(f"request {request}", file=sys.stderr)
    earlier = await requests.made_by(pool, project, request, "verification", wanted)
    if earlier is not None:
        made_before = earlier
        said = await sandbox.shown(pool, made_before)
        if not asked.json:
            print(
                f"Request {request} was made before, and execution {made_before} is what it "
                "made. Nothing was run now."
            )
            print(_execution_text(said))
        return ended(0 if said["ended"] == "exited" else 4, said["outcome"], None, **said,
                     replayed=True)  # fmt: skip
    relay = await assemble(pool, broker)
    said = await sandbox.execute(
        pool, sandbox.Engine(), project=project, proposal=rest[0],
        workspaces=Path(relay.settings["workspaces"]), image=str(relay.settings["image"]),
        secrets=known_secrets(os.environ), run=found["run_id"],
        reserved=requests.binding(project, request, "verification", found["run_id"], wanted),
    )  # fmt: skip
    if not asked.json:
        print(_execution_text(said))
    # A baseline was recorded where the command ran to an exit, whatever it showed.
    return ended(0 if said["ended"] == "exited" else 4, said["outcome"], None, **said)


def _behaviour_decisions(receipt: dict[str, Any]) -> list[str]:
    """What a receipt says was decided of each behaviour, for a terminal (I-4-B1.6)."""
    if "behaviours_not_read" in receipt:
        return [_line("  ", f"its behaviours were not read: {receipt['behaviours_not_read']}")]
    decided = receipt.get("behaviours")
    if decided is None:
        return []
    said = [
        (
            f"  {len(decided['recorded'])} behaviour(s) recorded, {len(decided['refused'])} refused. "
            "Nothing was run: nothing was observed."
        )
    ]
    for each in decided["recorded"]:
        said.append(_line("  ", f"recorded behaviour {each['key']}: {each['behaviour']}"))
        said += [_line("    ", f"reference dropped: {lost}") for lost in each["dropped_references"]]
    for each in decided["refused"]:
        said.append(
            _line("  ", f"refused behaviour {each['key']} ({each['check']}): {each['reason']}")
        )
    return said


async def _publish_claims(pool: Pool, run_ids: list[str]) -> list[str]:
    """Write `claims.md` for each run, by the publisher that keeps a person's edit. What
    to tell the person of any that was not written; never a reason to fail the command,
    whose claims are recorded whatever becomes of the file."""
    notes = []
    for identity in dict.fromkeys(run_ids):
        try:
            whole = await runs.read(pool, identity)
        except Exception as cannot:  # noqa: BLE001 - the same: what was applied stays applied
            notes.append(
                f"claims.md of run {identity} was not written ({type(cannot).__name__}). The "
                f"claims are recorded: `relay ingest claims publish --run {identity}` writes them"
            )
            continue
        if whole is None or whole["claims_revision"] == 0:
            continue
        try:
            note = (await _write_claims(pool, whole))["note"]
        except Exception as cannot:  # noqa: BLE001 - whatever it was, the claims are recorded
            note = (
                f"claims.md of run {identity} was not written ({type(cannot).__name__}: "
                f"{cannot}). The claims are recorded: `relay ingest claims publish --run "
                f"{identity}` writes them"
            )
        if note:
            notes.append(note)
    return notes


async def _write_claims(pool: Pool, run: dict[str, Any]) -> dict[str, Any]:
    """Write a run's claims into its checkout, if the directory at the run's path is still
    that project's checkout. The publisher's own account of what it did."""
    root = Path(run["root"])
    try:
        here = runs.Asked(root, project=run["project_id"], at_this_commit=True)
        source = await runs.source_of(pool, here)
    except runs.Refused as refused:
        note = (
            f"claims.md was not written: {refused}. The claims are recorded; `relay ingest "
            "claims publish` writes them once the checkout is there"
        )
        return {"claims_revision": run["claims_revision"], "in_place": False, "note": note}
    if str(source.root) != run["root"]:
        # Git found a checkout, and not the one the run is of: an enclosing one, where
        # the run's own is no longer a checkout. Nothing is written there (I-2-B3.2).
        note = (
            f"claims.md was not written: run {run['run_id']} is of the checkout at "
            f"{run['root']}, and what is there now is inside the checkout at {source.root}"
        )
        return {"claims_revision": run["claims_revision"], "in_place": False, "note": note}
    return await claims.published(pool, str(run["run_id"]), source.root, source.identity)


async def run(
    asked: argparse.Namespace, opened: Callable[[], AbstractAsyncContextManager[tuple[Pool, Any]]]
) -> int:
    def ended(code: int, status: str, message: str | None = None, **more: Any) -> int:
        if asked.json:
            print(
                json.dumps(
                    {"schema": SCHEMA, "status": status, "exit": code, "message": message, **more},
                    indent=2,
                    default=str,
                )
            )
        elif message:
            # One line, whatever of an author's text the message quotes (I-2-B2.6).
            shown = claims._plain(message)
            print(f"relay: {shown}" if code else shown, file=sys.stderr if code else sys.stdout)
        return code

    words = list(asked.words)
    doing = words.pop(0) if words and words[0] in SUBCOMMANDS else "ingest"
    if asked.resume:
        doing, words = "resume", [asked.resume, *words]
    # An option that means nothing to what was asked is refused, before anything is
    # asked for or written: `forget --dry-run` must not forget (I-1-B1.8).
    given = {
        "--scope": bool(asked.scope), "--include-dirty": asked.include_dirty,
        "--verify": asked.verify != "none", "--collaboration": asked.collaboration != "auto",
        "--depth": asked.depth != "standard", "--budget": asked.budget is not None,
        "--at-this-commit": asked.at_this_commit, "--dry-run": asked.dry_run,
        "--max-files": asked.max_files is not None, "--sensitive": bool(asked.sensitive),
        "--max-kept-bytes": asked.max_kept_bytes is not None, "--run": asked.run is not None,
        "--project": asked.project is not None, "--status": asked.status is not None,
        "--disputed": asked.disputed, "--days": asked.days is not None,
        "--with-uncommitted": asked.with_uncommitted, "--calls": asked.calls is not None,
        "--request-id": asked.request_id is not None,
        "--finish": asked.finish, "--stage": asked.stage is not None,
        "--conflicts": asked.conflicts, "--capability": asked.capability is not None,
        "--timeout": asked.timeout is not None, "--runs": asked.runs is not None,
        "--in": asked.directory is not None, "--about": asked.about is not None,
        "--text": asked.answer_text is not None, "--defer": asked.defer,
        "--unknown": asked.unknown, "--not-applicable": asked.not_applicable,
        "--intended": asked.intended is not None, "--claim": bool(asked.claim),
        "--with": asked.with_ is not None, "--rounds": asked.review_rounds is not None,
        "--send-authored": asked.send_authored, "--informed-by": asked.informed_by is not None,
        "--send-to": bool(asked.send_to), "--component": asked.component is not None,
        "--accept-limitation": asked.accept_limitation,
        "--since": asked.since is not None, "--full": asked.full,
        "--retry": asked.retry is not None, "--publish-partial": asked.publish_partial,
        "--again": asked.again,
        "--reconcile": asked.reconcile, "--limit": asked.limit is not None,
    }  # fmt: skip
    taken = {
        "ingest": set(given)
        - {
            "--run",
            "--stage",
            "--conflicts",
            "--capability",
            "--timeout",
            "--runs",
            "--in",
            "--about",
            "--text",
            "--defer",
            "--unknown",
            "--not-applicable",
            "--intended",
            "--claim",
            "--with",
            "--rounds",
            "--send-authored",
            "--informed-by",
            "--send-to",
            "--component",
            "--accept-limitation",
            "--status",
            "--disputed",
            "--days",
            "--with-uncommitted",
            "--calls",
            "--request-id",
            "--finish",
            "--since",
            "--full",
            "--retry",
            "--publish-partial",
            "--reconcile",
            "--limit",
        },
        "history": {"--project", "--limit"},
        "refresh": {
            "--scope",
            "--project",
            "--dry-run",
            "--include-dirty",
            "--since",
            "--full",
            "--max-files",
            "--max-kept-bytes",
            "--sensitive",
        },
        "status": {"--run", "--project"},
        "verify": {"--run", "--project", "--in", "--request-id"},
        "questions": {"--run", "--project"},
        "reviews": {"--run", "--project"},
        "publish": {"--run", "--project"},
        "readiness": {"--project", "--component"},
        "handoff-check": {"--run", "--project"},
        "review": {
            "--run",
            "--project",
            "--claim",
            "--with",
            "--rounds",
            "--send-authored",
            "--informed-by",
            "--send-to",
            "--request-id",
            "--again",
        },
        "ask": {"--run", "--project", "--about"},
        "report": {"--run", "--project"},
        "resume": {"--retry", "--publish-partial", "--scope", "--reconcile"},
        "forget": set(),
        "abandon": set(),
        "claims": {"--run", "--project", "--status", "--disputed"},
        "proposals": {"--run", "--project"},
        "allowed": {"--project"},
        "discover": {
            "--run",
            "--project",
            "--scope",
            "--dry-run",
            "--finish",
            "--stage",
            "--request-id",
            "--retry",
            "--again",
        },
        "architecture": {"--run", "--project"},
        "behaviours": {"--run", "--project", "--conflicts", "--disputed", "--capability"},
    }[doing]
    stray = sorted(name for name, is_given in given.items() if is_given and name not in taken)
    if stray:
        return ended(
            2, "refused",
            f"`relay ingest{'' if doing == 'ingest' else ' ' + doing}` does not take "
            f"{', '.join(stray)}: nothing was done",
        )  # fmt: skip
    # A word a command does not take is refused here, before the database is opened and
    # so before anything is recovered, admitted, published or shown: `discover behaviour`
    # must not buy an architecture call, nor `claims publish RUN` publish another run
    # (I-4-B2.2, I-4-B3.4).
    unread = (
        words
        if doing in ("discover", "architecture", "behaviours", "allowed", "proposals", "status",
                     "report", "publish", "readiness", "handoff-check", "history")
        else words[1:]
        if doing == "claims" and words[:1] == ["publish"]
        else []
    )  # fmt: skip
    if unread:
        hint = (
            f": the stage is said with `--stage {unread[0]}`"
            if doing == "discover" and unread[0] in ("architecture", "behaviour")
            else ": one behaviour is read from the list, or with --json"
            if doing == "behaviours"
            else ": the run is said with `--run`"
        )
        return ended(
            2, "refused",
            f"`relay ingest {doing}` takes no {' '.join(unread)!r}{hint}. Nothing was done",
        )  # fmt: skip
    try:
        async with opened() as (pool, broker):
            await pool.wait(timeout=5.0)
            if doing == "refresh":
                from relay.ingest import refresh

                if words:
                    return ended(
                        2,
                        "refused",
                        "`relay ingest refresh` takes no words: run it in the checkout",
                    )
                wanted = runs.Asked(
                    Path("."), (), asked.include_dirty, project=asked.project, limits=_limits(asked),
                    sensitive=tuple(dict.fromkeys((*SENSITIVE, *asked.sensitive))),
                )  # fmt: skip
                done = await refresh.start(
                    pool, wanted, since=asked.since, dry_run=asked.dry_run, full=asked.full,
                    environ_project=os.environ.get("RELAY_PROJECT"), scope=tuple(asked.scope),
                )  # fmt: skip
                if not asked.json:
                    print(_refresh_text(done))
                if asked.dry_run:
                    return ended(0, "planned", None, **done)
                return await _walk(asked, pool, broker, done["run"], ended, done)
            if doing == "ingest":
                if len(words) > 1:
                    return ended(2, "refused", "one PATH is taken")
                wanted = runs.Asked(
                    Path(words[0] if words else "."),
                    tuple(asked.scope),
                    asked.include_dirty,
                    asked.verify,
                    asked.collaboration,
                    asked.depth,
                    asked.budget,
                    asked.project,
                    asked.at_this_commit,
                    _limits(asked),
                    tuple(dict.fromkeys((*SENSITIVE, *asked.sensitive))),
                )
                named = os.environ.get("RELAY_PROJECT")
                if asked.dry_run:
                    planned = await runs.plan(pool, wanted, named)
                    if not asked.json:
                        print("A dry run: nothing was written, no provider was called, and "
                              "nothing of the repository was run.\n" + _text(planned))  # fmt: skip
                        print(
                            "A run with --include-dirty would " + KEEPING
                            if asked.include_dirty
                            else "A run would read no working file. "
                            + projections.SENSITIVE_SENTENCE
                        )
                    return ended(0, "planned", None, plan=planned)
                outcome = await runs.start(pool, wanted, named)
                if not asked.json:
                    print(
                        f"Inventory completed: run {outcome.run}\n{_text(outcome.summary)}\n"
                        f"report: .relay/ingest/runs/{outcome.run}/report.md\n"
                        "Readiness has not been assessed: an inventory is not an understanding."
                    )
                    for note in outcome.notes:
                        print(f"relay: warning: {note}", file=sys.stderr)
                # A fresh run overwrites nothing; where a theory is accepted, a refresh is
                # what brings it up to date (D-36).
                from relay.ingest import theory as theories

                async with pool.connection() as connection:
                    accepted = await theories.accepted_of(
                        connection, outcome.summary.get("project") or ""
                    )
                    if accepted is None:
                        row = await (
                            await connection.execute(
                                "SELECT project_id FROM ingestion_runs WHERE run_id = %s",
                                (outcome.run,),
                            )
                        ).fetchone()
                        accepted = (
                            None
                            if row is None
                            else await theories.accepted_of(connection, row["project_id"])
                        )
                invitation = None if accepted is None else (
                    f"A theory of this project is accepted: version {accepted['version']}, of commit "
                    f"{accepted['content']['snapshot']['commit'][:12]}. This run starts afresh and "
                    "changes nothing of it; `relay ingest refresh` brings it up to date"
                )  # fmt: skip
                if invitation and not asked.json:
                    print(invitation)
                return ended(0, "completed", None, run=outcome.run, summary=outcome.summary,
                             warnings=outcome.notes, invitation=invitation)  # fmt: skip
            if doing in ("resume", "forget", "abandon"):
                if len(words) != 1:
                    return ended(2, "refused", f"`relay ingest {doing} RUN` takes one run")
                identity = words[0]
            else:
                # The project named, or the one this checkout is of.
                project = None
                try:
                    project = await select_project(pool, asked.project, os.environ, Path.cwd())
                except NoProject as none:
                    if asked.project or os.environ.get("RELAY_PROJECT"):
                        # A project was named, and is not one: that is the answer, and
                        # the checkout is not asked instead (I-2-B1.5).
                        return ended(2, "refused", str(none))
                    try:
                        here = runs.Asked(Path.cwd(), at_this_commit=True)
                        project = (await runs.source_of(pool, here)).project
                    except runs.Refused:
                        if asked.run is None or doing in ("claims", "proposals"):
                            return ended(2, "refused", str(none))
                identity = asked.run
                if identity is None and project is not None and doing != "allowed":
                    identity = await runs.latest_of(pool, project)
                    if identity is None and words[:1] != ["propose"]:
                        return ended(2, "refused", f"{project} has no ingestion run")
            if doing == "allowed":
                if project is None:
                    return ended(2, "refused", "which project is meant was not said")
                async with pool.connection() as connection:
                    stands = await approvals.standing(connection, project)
                listed = [
                    {"provider": each["provider"], "revision": each["revision"],
                     "in_force": each["in_force"], "standing": each["standing"],
                     "until": each["until"], "with_uncommitted": each["with_uncommitted"],
                     "stated_by": each["stated_by"]}
                    for each in stands
                ]  # fmt: skip
                if not asked.json:
                    for each in listed:
                        print(
                            f"{each['provider']}: "
                            + (
                                f"approved until {each['until']:%Y-%m-%d %H:%M:%S %Z}, "
                                + ("uncommitted source too" if each["with_uncommitted"]
                                   else "committed source only")
                                if each["in_force"]
                                else "withdrawn" if each["standing"] == "withdrawn" else "expired"
                            )
                            + f" (revision {each['revision']})"
                        )  # fmt: skip
                    if not listed:
                        print(f"the source of {project} is approved for no provider")
                return ended(0, "listed", None, project=project, approvals=listed)
            if doing == "discover":
                if project is None:
                    return ended(2, "refused", "which project is meant was not said")
                return await _discover(asked, pool, broker, project, identity, ended)
            if doing == "architecture":
                if project is None or identity is None:
                    return ended(2, "refused", "which run is meant could not be told")
                from relay.ingest import calls

                found = await claims.read(pool, identity)
                if found["project_id"] != project:
                    return ended(2, "refused", f"run {identity} is not of {project}")
                view = claims.architecture(found, await calls.of_run(pool, str(found["run_id"])))
                whole = await runs.read(pool, identity)
                assert whole is not None
                view["not_covered_by_the_run"] = {
                    "scopes": whole["configuration"]["scopes"] or ["the whole checkout"],
                    "not_listed": [
                        f"{each['directory']}: {each['reason']}" for each in whole["gaps"]
                    ],
                }
                if not asked.json:
                    print(_architecture_text(view))
                return ended(0, "shown", None, **view)
            if doing == "behaviours":
                if project is None or identity is None:
                    return ended(2, "refused", "which run is meant could not be told")
                from relay.ingest import behaviours, calls

                read = await calls.behaviours_of(pool, identity)
                if read["project"] != project:
                    return ended(2, "refused", f"run {identity} is not of {project}")
                view = read["view"]
                only = [
                    each
                    for each in view["behaviours"]
                    if (not asked.conflicts or each["conflict"])
                    and (not asked.disputed or each["disputed"])
                    and (asked.capability is None or each["capability"] == asked.capability)
                ]
                view["behaviours"] = only
                if not asked.json:
                    print(behaviours.catalogue_text(view, only))
                return ended(0, "shown", None, **view)
            if doing in ("claims", "proposals"):
                assert project is not None
                return await _claims(asked, pool, doing, words, identity, project, ended)
            if doing in ("status", "report") and project is not None:
                # The run named must be of the project meant: one project's account is
                # not read through another's name (I-3-B2.7).
                whose = await runs.read(pool, identity)
                if whose is None or whose["project_id"] != project:
                    return ended(2, "refused", f"{project} has no ingestion run {identity}")
            if doing == "history":
                from relay.ingest import theory as theories

                if project is None:
                    return ended(2, "refused", "which project is meant could not be told")
                listed = await theories.history(pool, project, asked.limit or 20)
                if not asked.json:
                    if not listed:
                        print(f"no theory of {project} has been published: `relay ingest publish`")
                    for each in listed:
                        print(_line("", (
                            f"{'*' if each['accepted_now'] else ' '} "
                            f"{('version ' + str(each['version'])) if each['version'] else 'not accepted'} "
                            f"({each['state'].replace('_', ' ')}) at {str(each['commit'])[:12]}, run {each['run'][:8]}, "
                            f"{each['made_at'][:19]}"
                            + (f"; refreshed version {each['refreshed_from']['version']}: "
                               f"{each['refreshed_from']['changed']} path(s) changed, {each['stale']} stale, "
                               f"{each['impact_unknown']} of unknown impact" if each["refreshed_from"] else "")
                        )))  # fmt: skip
                return ended(0, "shown", None, history=listed)
            if doing in ("publish", "readiness", "handoff-check"):
                if project is None or (identity is None and doing != "readiness"):
                    return ended(2, "refused", "which run is meant could not be told")
                return await _theory(asked, pool, broker, doing, project, identity, ended)
            if doing in ("review", "reviews"):
                if project is None or identity is None:
                    return ended(2, "refused", "which run is meant could not be told")
                return await _review(asked, pool, broker, doing, project, identity, words, ended)
            if doing in ("questions", "ask"):
                if project is None or identity is None:
                    return ended(2, "refused", "which run is meant could not be told")
                return await _questions(asked, pool, doing, project, identity, words, ended)
            if doing == "verify":
                if project is None or identity is None:
                    return ended(2, "refused", "which run is meant could not be told")
                return await _verify(asked, pool, broker, project, identity, words, ended)
            if doing == "status":
                found = await runs.status(pool, identity, await _trunk_of(pool, identity))
                if not asked.json:
                    print(_status_text(found))
                return ended(0, found["state"], None, **found)
            if doing == "report":
                text = await runs.report(pool, identity)
                analysed = (await runs.status(pool, identity))["not_analysed"]
                if any(analysed.values()):
                    text += "\n## Not analysed\n\n" + "".join(
                        f"- {line}\n" for line in _not_analysed_text(analysed)
                    )
                if not asked.json:
                    print(text, end="")
                return ended(0, "reported", None, run=identity, report=text)
            if doing == "resume":
                from relay.ingest import refresh

                resumed = await runs.read(pool, identity)
                if resumed is not None and resumed["refreshes"] is not None and asked.reconcile:
                    wanted = runs.Asked(Path("."), project=asked.project)
                    done = await refresh.reconcile(
                        pool, identity, wanted, environ_project=os.environ.get("RELAY_PROJECT")
                    )
                    if not asked.json:
                        print(_refresh_text(done))
                    return await _walk(asked, pool, broker, done["run"], ended, done)
                if resumed is not None and resumed["refreshes"] is not None:
                    # A refresh: its inventory published if it was not, carried if it was
                    # not, and its plan walked on from where it stopped (I-8-R1.7).
                    if resumed["state"] != "published":
                        await runs.resume(pool, identity, Path.cwd())
                    done = await refresh.finish_carry(pool, identity)
                    return await _walk(asked, pool, broker, identity, ended, done)
                outcome = await runs.resume(pool, identity, Path.cwd())
                if not asked.json:
                    print(f"run {outcome.run}: published (it was {outcome.summary['was']})")
                    for note in outcome.notes:
                        print(f"relay: warning: {note}", file=sys.stderr)
                from relay.ingest import calls as continued

                owed = await continued.next_owed(pool, outcome.run)
                if owed is None or resumed is None:
                    return ended(0, "completed", None, run=outcome.run, warnings=outcome.notes)
                # A discovery asked for and still owed is continued: one call, by the
                # ordinary path, with everything that path checks (C-8).
                if not asked.json:
                    print(
                        f"continuing discovery {owed['key']}, {owed['state']}"
                        + (f": {owed['why']}" if owed["why"] else "")
                    )
                continuing = argparse.Namespace(**{
                    **vars(asked), "stage": owed["stage"], "scope": list(owed["scopes"]),
                    "finish": False, "dry_run": False, "request_id": None, "retry": None,
                    "again": False,
                })  # fmt: skip
                return await _discover(
                    continuing, pool, broker, resumed["project_id"], outcome.run, ended
                )
            if doing == "abandon":
                # An operator's: it gives nothing away and decides nothing of the
                # Product Owner's; it ends a run that never made an accepted theory.
                gone = await runs.abandon(pool, identity, "operator")
                if not asked.json:
                    print(
                        f"run {identity} had already been abandoned"
                        if gone["already"]
                        else f"run {identity}: abandoned. No call is made for it again, no "
                        "reply applied to it and no theory of it accepted"
                    )
                return ended(0, "abandoned", None, **gone)
            # forget: the Product Owner's, with their passphrase.
            terminal.say(
                f"This removes the uncommitted file contents that ingestion run {identity} "
                "kept. Its inventory stays; what relied on those contents can no longer be "
                "reproduced."
            )
            await authority.require(pool, terminal.read_secret("The passphrase: "))
            gone = await runs.forget(pool, identity)
            message = (
                f"run {identity} had already been forgotten"
                if gone["already"]
                else f"run {identity}: the contents of {gone['files']} file(s) are no longer "
                f"kept for it; {gone['contents_removed']} removed from the store"
            )
            if not asked.json:
                print(message)
            return ended(0, "forgotten", None, **gone)
    except runs.Refused as refused:
        return ended(refused.code, "conflict" if refused.code == 7 else "refused", str(refused))
    except (authority.Refused, terminal.NoTerminal) as refused:
        return ended(2, "refused", str(refused))
    except (psycopg.Error, psycopg_pool.PoolTimeout) as failed:
        return ended(
            4, "failed", f"PostgreSQL could not be used, and nothing is known to have been "
            f"recorded: {type(failed).__name__}: {str(failed).splitlines()[0] if str(failed) else ''}"
        )  # fmt: skip
    except OSError as failed:
        return ended(4, "failed", f"the projection could not be written: {failed}")
    except Exception as failed:  # noqa: BLE001 - whatever it is, it is answered as asked
        return ended(4, "failed", f"relay ingest failed: {type(failed).__name__}: {failed}")
