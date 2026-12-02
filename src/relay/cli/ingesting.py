"""`relay ingest`: an inventory of an existing repository (docs/INGEST.md, slice I-1).

    relay ingest [PATH] [--scope S]... [--include-dirty] [--dry-run] [--json]
    relay ingest status [--run RUN] | report [--run RUN] | resume RUN | forget RUN

Exit: 0 the inventory was completed; 2 the invocation; 4 PostgreSQL or the projection's
storage failed; 5 a boundary refused; 7 a source or configuration conflict. With
`--json` a status is printed on every exit."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import psycopg
import psycopg_pool

from relay.application import authority
from relay.cli import terminal
from relay.cli.selection import NoProject, select_project
from relay.ingest import projections, runs
from relay.ingest.inventory import SENSITIVE, Limits
from relay.persistence.database import Pool

SCHEMA = "relay.ingest.status/1"
SUBCOMMANDS = ("status", "report", "resume", "forget")
KEEPING = (
    "read the working versions of changed and untracked files, and copy the bytes read "
    "into Relay's store, where they stay until `relay ingest forget RUN`. No command "
    "returns them. " + projections.SENSITIVE_SENTENCE
)


def add_parser(commands: Any, which: str) -> None:
    ingesting = commands.add_parser(
        "ingest",
        help="take an inventory of an existing repository: no model, nothing executed",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ingesting.add_argument(
        "words",
        nargs="*",
        help="PATH (default: .), or one of: status, report, resume RUN, forget RUN",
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
        "--collaboration", default="auto", help="recorded; no provider is called"
    )
    ingesting.add_argument("--depth", default="standard", help="recorded; no provider is called")
    ingesting.add_argument("--budget", help="recorded; no provider is called")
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
    ingesting.add_argument("--json", action="store_true", help="a versioned status, on every exit")
    ingesting.add_argument("--project", help=which)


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
            print(f"relay: {message}" if code else message, file=sys.stderr if code else sys.stdout)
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
        "--project": asked.project is not None,
    }  # fmt: skip
    taken = {
        "ingest": set(given) - {"--run"},
        "status": {"--run", "--project"},
        "report": {"--run", "--project"},
        "resume": set(),
        "forget": set(),
    }[doing]
    stray = sorted(name for name, is_given in given.items() if is_given and name not in taken)
    if stray:
        return ended(
            2, "refused",
            f"`relay ingest{'' if doing == 'ingest' else ' ' + doing}` does not take "
            f"{', '.join(stray)}: nothing was done",
        )  # fmt: skip
    try:
        async with opened() as (pool, _):
            await pool.wait(timeout=5.0)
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
                return ended(0, "completed", None, run=outcome.run, summary=outcome.summary,
                             warnings=outcome.notes)  # fmt: skip
            if doing in ("resume", "forget"):
                if len(words) != 1:
                    return ended(2, "refused", f"`relay ingest {doing} RUN` takes one run")
                identity = words[0]
            else:
                identity = asked.run
                if identity is None:
                    # The project named, or the one this checkout is of.
                    try:
                        project = await select_project(pool, asked.project, os.environ, Path.cwd())
                    except NoProject as none:
                        try:
                            here = runs.Asked(Path.cwd(), at_this_commit=True)
                            project = (await runs.source_of(pool, here)).project
                        except runs.Refused:
                            return ended(2, "refused", str(none))
                    identity = await runs.latest_of(pool, project)
                    if identity is None:
                        return ended(2, "refused", f"{project} has no ingestion run")
            if doing == "status":
                found = await runs.status(pool, identity)
                if not asked.json:
                    print(_text(found))
                return ended(0, found["state"], None, **found)
            if doing == "report":
                text = await runs.report(pool, identity)
                if not asked.json:
                    print(text, end="")
                return ended(0, "reported", None, run=identity, report=text)
            if doing == "resume":
                outcome = await runs.resume(pool, identity, Path.cwd())
                if not asked.json:
                    print(f"run {outcome.run}: published (it was {outcome.summary['was']})")
                    for note in outcome.notes:
                        print(f"relay: warning: {note}", file=sys.stderr)
                return ended(0, "completed", None, run=outcome.run, warnings=outcome.notes)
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
