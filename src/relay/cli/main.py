"""The command line. Each command opens the installation, does one thing, and exits;
`up` and `worker start` are the two that run for as long as Relay does."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import getpass
import json
import math
import os
import signal
import sys
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import redis.asyncio as redis

from relay import processes
from relay.application import (
    authority,
    budgets,
    confirmation,
    conversations,
    exchanges,
    prepared,
)
from relay.application.boundaries import Boundaries
from relay.application.boundary_runs import Attempt, BoundaryRuns, RunRefused
from relay.application.inbox import Inbox
from relay.application.integration import IntegrationRefused
from relay.application.leadership import AlreadyLed, installation_of
from relay.application.stories import live_review
from relay.application.usage import (
    account_text,
    beside_its_summary,
    frozen_account,
    live_usage,
    story_costs_text,
    story_usage,
    summary_text,
)
from relay.application.workers import LostIdentity
from relay.cli import deciding, doctor, ingesting, journal, reading, terminal, watching
from relay.cli.enrolment import DEFAULT_IMAGE, Asked, CannotEnrol, enrol
from relay.cli.selection import NoProject, select_project
from relay.domain.story import ActionRefused, Receipt
from relay.git.checkout import require_credential_free
from relay.persistence.database import Pool, migrate, open_pool, schema_state
from relay.providers.boundary_suite import SuiteResult, run_suite, runtime_now
from relay.providers.claude import ClaudeAdapter
from relay.providers.codex import CodexAdapter
from relay.providers.codex_suite import (
    HostIdentityDamaged,
    codex_boundary_digest,
    codex_runtime_for,
    codex_runtime_now,
    host_identity,
)
from relay.runtime import (
    COUNTERPART,
    DEFAULT_BUDGET_USD,
    WORKER_ROLES,
    NotConfigured,
    assemble,
    bootstrap,
    profile_of,
    settings_of,
    state_directory,
    stated_policy,
    wake,
)
from relay.session import host
from relay.session.server import NAME as SERVER_NAME
from relay.session.server import Server, serve


@asynccontextmanager
async def _opened() -> AsyncIterator[tuple[Pool, redis.Redis]]:
    told = bootstrap()
    broker = redis.from_url(told.redis, decode_responses=True)
    try:
        async with open_pool(told.database, schema=told.schema) as pool:
            yield pool, broker
    finally:
        await broker.aclose()


def _until_told_to_stop() -> asyncio.Event:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for told in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(told, stop.set)
    return stop


async def _up(every: float) -> int:
    async with _opened() as (pool, broker):
        await migrate(pool)
        relay = await assemble(pool, broker, control_plane=True)
        try:
            await processes.control_plane(relay, broker, _until_told_to_stop(), every=every)
        except (AlreadyLed, processes.CannotListen) as cannot:
            print(f"relay: {cannot}", file=sys.stderr)
            return 1
    return 0


async def _worker(role: str) -> int:
    if role == COUNTERPART:
        return await _counterpart_worker()
    async with _opened() as (pool, broker):
        relay = await assemble(pool, broker)
        binary = str(relay.settings.get("cli", "claude"))
        stated: dict[str, str | None] = {"policy": None}

        async def reading_the_statement() -> None:
            """What the operator has stated of this host's remote policy (D-10), as the
            installation has it now: read again and again, since it can be stated or
            restated while this worker runs."""
            while True:
                # Not read is not the same as not stated: the statement last read stands
                # until it is read again, and the call is admitted only on the statement
                # as the admitting transaction reads it (S4-S3A-3.4).
                with contextlib.suppress(Exception):
                    async with pool.connection() as connection:
                        stated["policy"] = await stated_policy(connection)
                await asyncio.sleep(1.0)

        reading = asyncio.create_task(reading_the_statement())
        try:
            await processes.worker(
                relay,
                broker,
                role,
                ClaudeAdapter(binary),
                lambda: runtime_now(stated["policy"], binary),
                _until_told_to_stop(),
                # And where a call is admitted, the statement is read again, in that
                # transaction: a call worked out from one that has since changed is not
                # launched.
                stated=stated_policy,
            )
        except LostIdentity as lost:
            print(f"relay: {lost}", file=sys.stderr)
            return 1
        finally:
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reading
    return 0


async def _counterpart_worker() -> int:
    """A worker of the counterpart, through the Codex CLI. Its host is the identity its
    passes are recorded under; the runtime a call must have a pass of is worked out for
    that call's model, at the moment it would be launched."""
    try:
        host = host_identity(state_directory())
    except (HostIdentityDamaged, OSError) as cannot:
        print(f"relay: {cannot}", file=sys.stderr)
        return 1
    async with _opened() as (pool, broker):
        relay = await assemble(pool, broker, host=host, calls=state_directory() / "calls")
        adapter = CodexAdapter(str(relay.settings.get("codex_cli", "codex")))
        stated: dict[str, str | None] = {"policy": None}

        async def reading_the_statement() -> None:
            while True:
                # Not read is not the same as not stated: the statement last read stands
                # until it is read again, and the call is admitted only on the statement
                # as the admitting transaction reads it (S4-S3A-3.4).
                with contextlib.suppress(Exception):
                    async with pool.connection() as connection:
                        stated["policy"] = await stated_policy(connection, host)
                await asyncio.sleep(1.0)

        async def stated_for_this_host(connection: Any) -> str | None:
            return await stated_policy(connection, host)

        reading = asyncio.create_task(reading_the_statement())
        try:
            await processes.worker(
                relay,
                broker,
                COUNTERPART,
                adapter,
                lambda: codex_runtime_for(adapter, host, stated["policy"], ""),
                _until_told_to_stop(),
                stated=stated_for_this_host,
                runtime_for=lambda call: codex_runtime_for(
                    adapter, host, stated["policy"], call.prepared.model, call.prepared.effort or ""
                ),
                digest_of=lambda _, runtime: codex_boundary_digest(runtime),
                host=host,
            )
        except LostIdentity as lost:
            print(f"relay: {lost}", file=sys.stderr)
            return 1
        finally:
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reading
    return 0


async def _handle(
    pool: Pool,
    command: Sequence[str],
    given: str | None,
    action: str,
    asked: str,
    project: str | None = None,
) -> journal.Request:
    """The handle this command acts under: the one it was given, or a new one. It is
    taken in the database first, for this action asking this thing: a handle that is
    another request's is refused there, before anything is written on this machine, so a
    mistaken use of it leaves no local entry to stand in the way of its proper one. Only
    then is it written in the journal, where a handle of another installation, or of
    another command, is refused in its turn."""
    installation = await _installation(pool)
    if given is not None and given.startswith("confirm:") and action != "confirm":
        # The name a confirmation gives its own request, and nobody else's to choose:
        # asked here, where every handle a caller chose is admitted, before one is
        # written or anything is paid for under it.
        raise authority.Refused(
            "a request's identity does not begin with `confirm:`: that is how a prepared "
            "action names its confirmation"
        )
    request_id = given or str(uuid.uuid7())
    await authority.take_handle(pool, request_id, action, asked)
    request = journal.note(journal.journal_file(), command, installation, project, request_id)
    if request.installation != installation:
        raise authority.Refused(
            f"request {request.request_id} was made of installation {request.installation}, "
            f"and this is {installation}: nothing is done"
        )
    # The command an action is asked by: a host's statement is `relay policy` (S4-S3A-3.1).
    if (request.command[0] if request.command else "") != _COMMAND_OF.get(
        action.split()[0], action.split()[0]
    ):
        raise authority.Refused(
            f"request {request.request_id} was `relay {' '.join(request.command[:2])}`: a "
            "request's identity is used again only to ask for the same thing. Nothing is done"
        )
    return request


async def _installation(pool: Pool) -> str:
    async with pool.connection() as connection:
        return await installation_of(connection)


async def _init(asked: argparse.Namespace, command: Sequence[str]) -> int:
    async with _opened() as (pool, broker):
        if asked.repository:
            try:
                # Before anything of this command is written down: an address with a
                # secret in it is refused, and is kept nowhere and shown nowhere.
                require_credential_free(asked.repository)
            except Exception as refused:  # noqa: BLE001 - whatever is wrong with it, said
                print(f"relay: the repository's address cannot be used: {refused}", file=sys.stderr)
                return 1
        await migrate(pool)
        # What is written down is what was understood and checked, option by option:
        # not the words as typed, in which an option given twice is there twice, with
        # whatever the one that was not used held.
        understood = ["init"]
        for option in ("project", "repository", "trunk", "workspaces", "mirrors", "image"):
            if getattr(asked, option):
                understood += [f"--{option}", str(getattr(asked, option))]
        for directory in asked.definitions or []:
            understood += ["--definitions", directory]
        request = journal.note(journal.journal_file(), understood, await _installation(pool), None)
        print(f"request {request.request_id}")
        try:
            said = await enrol(
                pool,
                broker,
                Path.cwd(),
                Asked(
                    project=asked.project,
                    repository=asked.repository,
                    trunk=asked.trunk,
                    workspaces=asked.workspaces,
                    mirrors=asked.mirrors,
                    image=asked.image,
                    definitions=asked.definitions or [],
                ),
                terminal.read_secret,
            )
        except (CannotEnrol, terminal.NoTerminal, NotConfigured) as cannot:
            print(f"relay: {cannot}", file=sys.stderr)
            return 1
    for line in said:
        print(line)
    return 0


# Actions taken in the database under another name than the command that asks for them.
_COMMAND_OF = {"host-policy": "policy"}


async def _noted(
    pool: Pool, command: Sequence[str], request_id: str | None, action: str, asked: str = ""
) -> tuple[journal.Request, str | None]:
    """Take the handle and write the request down, and say what it did if it is one sent
    again and it did something."""
    request = await _handle(pool, command, request_id, action, asked)
    print(f"request {request.request_id}", flush=True)
    done = await authority.receipt_of(pool, request.request_id)
    if done is None:
        return request, None
    if action in ("policy", "host-policy", "counterpart"):
        return request, "on record"
    return request, "the passphrase: changed (as on record: this request changed it)"


async def _counterpart(asked: argparse.Namespace, command: Sequence[str]) -> int:
    """The counterpart's review of roadmaps: as it is set, and each review under way; or
    set, by the Product Owner, for the reviews that start later."""
    async with _opened() as (pool, _):
        if asked.doing == "show":
            async with pool.connection() as connection:
                policy = await exchanges.policy_in(connection)
                reviews = await (
                    await connection.execute(
                        "SELECT e.project_id, e.feature_id, e.state, e.provider, e.model, "
                        "e.effort, e.cap, e.used, e.allowance, (SELECT count(*) FROM "
                        "exchange_rounds r WHERE r.exchange_id = e.exchange_id AND r.number >= 1) "
                        "AS issued FROM exchanges e WHERE e.state IN ('open', 'waiting') "
                        "ORDER BY e.started_at"
                    )
                ).fetchall()
            under_way: list[dict[str, Any]] = [
                    {**dict(each), "rounds": f"{each['issued']} of {each['cap']}",
                     "calls": f"{each['used']} of {each['allowance']}"}
                for each in reviews
            ]  # fmt: skip
            shown = {
                "for_reviews_that_start_later": dataclasses.asdict(policy),
                "under_way": under_way,
            }
            if asked.json:
                print(json.dumps(shown, indent=2, default=str))
                return 0
            print(
                f"the counterpart's review of roadmaps, for reviews that start later: "
                f"{policy.policy}"
                + (
                    ""
                    if policy.disabled
                    else f", by {policy.provider} {policy.model or '(no model set)'} at effort "
                    f"{policy.effort}, at most {policy.rounds} round(s) and {policy.calls} "
                    f"call(s) each, waiting {policy.patience} seconds for a counterpart"
                )
            )
            if policy.policy != "disabled" and policy.calls == 0:
                print("  no calls are allowed: no review is made until `--calls` is set (D-16)")
            for each in under_way:
                print(
                    f"  {each['project_id']} {each['feature_id']}: {each['state']}, rounds "
                    f"{each['rounds']}, calls {each['calls']}, by {each['provider']} "
                    f"{each['model']}"
                )
            return 0
        said = {
            name: value
            for name, value in (
                ("policy", asked.policy),
                ("provider", asked.provider),
                ("model", asked.model),
                ("effort", asked.effort),
                ("calls", asked.calls),
                ("rounds", asked.rounds),
                ("patience_seconds", asked.patience),
            )
            if value is not None
        }
        if not said:
            print("relay: say what to set: see `relay counterpart set --help`", file=sys.stderr)
            return 1
        if (problem := authority.counterpart_setting_problem(said)) is not None:
            print(f"relay: {problem}. Nothing was set", file=sys.stderr)
            return 1
        try:
            request, done = await _noted(
                pool, command, asked.request_id, "counterpart", json.dumps(said, sort_keys=True)
            )
            if done is None:
                terminal.say(
                    "You are setting the counterpart's review of roadmaps, for the reviews "
                    f"that start from now on (those under way keep theirs):\n\n  "
                    f"{json.dumps(said, sort_keys=True)}\n"
                )
                passphrase = terminal.read_secret("The Product Owner's passphrase: ")
            else:
                passphrase = ""
            now = await authority.set_counterpart(pool, passphrase, said, request.request_id)
        except (authority.Refused, terminal.NoTerminal) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print(
        "the counterpart's review of roadmaps, for reviews that start from now on: "
        + json.dumps(now, sort_keys=True)
        + (" (as on record: this request set it)" if done is not None else "")
    )
    return 0


async def _passphrase(asked: argparse.Namespace, command: Sequence[str]) -> int:
    async with _opened() as (pool, _):
        try:
            request, done = await _noted(pool, command, asked.request_id, "passphrase")
            if done is not None:
                print(done)
                return 0
            current = terminal.read_secret("The passphrase as it is now: ")
            await authority.require(pool, current)
            new = terminal.read_secret(
                f"The new passphrase (at least {authority.SHORTEST} characters): "
            )
            if new != terminal.read_secret("Again: "):
                print("relay: the two did not match: the passphrase is unchanged", file=sys.stderr)
                return 1
            await authority.change(pool, current, new, request.request_id)
        except (authority.Refused, terminal.NoTerminal) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print("the passphrase: changed")
    return 0


async def _policy(asked: argparse.Namespace, command: Sequence[str]) -> int:
    host = None
    if getattr(asked, "counterpart_host", False):
        # This host's own, as a counterpart's passes name it.
        try:
            host = host_identity(state_directory())
        except (HostIdentityDamaged, OSError) as cannot:
            print(f"relay: {cannot}", file=sys.stderr)
            return 1
    async with _opened() as (pool, _):
        if asked.doing == "show":
            policy = await authority.policy_of(pool, host)
            if policy is None:
                print("no statement of policy has been made: workers launch nothing")
                return 0
            if policy.stated_at is None:
                print(
                    f"revision {policy.revision}, stated before who made it and when were "
                    "kept (restate it with `relay policy state` to put that on record):"
                )
            else:
                print(
                    f"revision {policy.revision}, stated by {policy.stated_by} "
                    f"at {policy.stated_at}:"
                )
            print(policy.statement)
            return 0
        try:
            request, done = await _noted(
                pool,
                command,
                asked.request_id,
                *(
                    ("policy", asked.statement.strip())
                    if host is None
                    else authority.policy_of_host(host, asked.statement.strip())
                ),
            )
            if done is not None:
                # Answered from its receipt, which is of one statement: the same handle
                # with another statement is refused there. No passphrase is asked for,
                # since nothing is decided.
                made = await authority.state_policy(
                    pool, "", asked.statement, getpass.getuser(), request.request_id, host
                )
                print(
                    f"the statement of policy: revision {made.revision}, by {made.stated_by} "
                    "(as on record: this request made it, and makes no other)"
                )
                return 0
            # Shown where the passphrase is then read: what is confirmed is what is seen.
            terminal.say(
                "You are stating, as the operator, what policy this host"
                + (f" (as a counterpart, {host})" if host else "")
                + f" is given from elsewhere:\n\n  {asked.statement.strip()}\n"
            )
            policy = await authority.state_policy(
                pool,
                terminal.read_secret("The Product Owner's passphrase: "),
                asked.statement,
                getpass.getuser(),
                request.request_id,
                host,
            )
        except (authority.Refused, terminal.NoTerminal) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print(f"the statement of policy: revision {policy.revision}, by {policy.stated_by}")
    return 0


def stale_review(expected: str | None, live: Any, feature: str) -> str | None:
    """Why a command bound to one review must not run on the review now under way for the
    feature, or None: a suggested repair names the review it was suggested for, and buys
    no run for another that has replaced it (S5-S2B-3.8)."""
    if expected is None:
        return None
    if live is None:
        return f"the review {expected} of {feature} is no longer under way"
    if str(live["exchange_id"]) != expected:
        return (
            f"the review {expected} of {feature} has been replaced by {live['exchange_id']}, "
            "whose profile may be another"
        )
    return None


async def _doctor(asked: argparse.Namespace, command: Sequence[str]) -> int:
    try:
        bootstrap()
    except NotConfigured as missing:
        # The first thing that can be wrong on a first use, and what doctor is for: said
        # as a finding, in the form asked for, with what to do.
        found = [
            doctor.Finding(
                "where the database and Redis are",
                False,
                str(missing),
                "set RELAY_DATABASE_URL and RELAY_REDIS_URL, or write them under [relay] in "
                "the file RELAY_CONFIG names or in ~/.config/relay/relay.toml",
            )
        ]
        print(
            json.dumps([dataclasses.asdict(each) for each in found], indent=2)
            if asked.json
            else doctor.report(found)
        )
        return 1
    if not asked.boundary and (asked.counterpart or asked.calls is not None or asked.review):
        print("relay: --counterpart, --calls and --review go with --boundary", file=sys.stderr)
        return 1
    async with _opened() as (pool, broker):
        if not asked.boundary:
            # Reads, and changes nothing: no migration is applied to find out what is wrong.
            found = await doctor.examine(pool, broker)
            if asked.json:
                print(json.dumps([dataclasses.asdict(each) for each in found], indent=2))
            else:
                print(doctor.report(found))
            return 0 if all(each.ok for each in found) else 1
        try:
            pending, drifted = await asyncio.wait_for(schema_state(pool), doctor.DATABASE_WITHIN)
        except Exception as unreachable:  # noqa: BLE001 - whatever it is, it is said
            print(f"relay: the database cannot be reached: {unreachable!r}", file=sys.stderr)
            return 1
        if pending or drifted:
            print(
                "relay: the database is not set up for this build: see `relay doctor`",
                file=sys.stderr,
            )
            return 1
        if getattr(asked, "counterpart", False):
            return await _counterpart_boundary(pool, asked, command)
        if asked.calls is not None or asked.review is not None:
            # Claude's runs are capped in money and take no count of calls: a count given
            # here would be one nothing reads (S4-S3B-1.8).
            print(
                "relay: --calls and --review are for --counterpart. Nothing was run",
                file=sys.stderr,
            )
            return 1
        installation = await _installation(pool)
        settings, policy = await settings_of(pool), await authority.policy_of(pool)
        if policy is None or any(not settings.get(name) for name in doctor.NEEDED):
            print(
                "relay: the bounds cannot be tried until the installation is set up and the "
                "policy stated: see `relay doctor`",
                file=sys.stderr,
            )
            return 1
        binary = str(settings.get("cli", "claude"))
        runtime = runtime_now(policy.statement, binary)
        try:
            # The handle may be another installation's, or a request for something else.
            # It is answered where and as it was made, and buys nothing here.
            request = await _handle(
                pool,
                command,
                asked.request_id,
                "doctor",
                f"boundary runs, retrying {asked.retry or 'none'}",
            )
        except authority.Refused as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
        print(f"request {request.request_id}", flush=True)

        def said_first(roles: list[str]) -> None:
            # Before anything is launched, whatever asked for it: a first request, one
            # sent again that had not got as far as launching, or a retry.
            print(
                f"{len(roles)} paid run(s) of {doctor.SUITE_MODEL}, for the "
                f"{', '.join(roles)}: at most {doctor.A_RUN_COSTS_AT_MOST} US dollars each",
                flush=True,
            )

        async def suite(role: str, on: Mapping[str, str], expecting: str) -> SuiteResult:
            return await run_suite(
                role,
                Path(settings["workspaces"]),
                binary=binary,
                model=doctor.SUITE_MODEL,
                withheld=[Path(settings["mirrors"])] if role == "builder" else [],
                remote_policy=policy.statement,
                # The suite reads the runtime for itself before each launch, and holds
                # it to this: a CLI updated between two roles launches no second run.
                expecting=expecting,
            )

        made = await doctor.run_boundaries(
            pool,
            BoundaryRuns(pool, Boundaries(pool), suite),
            settings,
            runtime,
            request.request_id,
            installation,
            uuid.UUID(asked.retry) if asked.retry else None,
            said_first,
        )
    if not made:
        print("every role's bounds had lately been seen to hold: nothing was run")
    for each in made:
        if isinstance(each, RunRefused):
            print(f"NOT  {each}")
        else:
            how = "run now" if each.launched_now else "as on record"
            detail = f": {each.detail}" if each.detail else ""
            print(
                f"{'ok ' if each.state in ('passed', 'fresh') else 'NOT'}  the bounds of a "
                f"{each.role}: {each.state}{detail} (attempt {each.attempt_id}, {how})"
            )
    return (
        0
        if all(isinstance(each, Attempt) and each.state in ("passed", "fresh") for each in made)
        else 1
    )


async def _counterpart_boundary(
    pool: Pool, asked: argparse.Namespace, command: Sequence[str]
) -> int:
    """Try the counterpart's bounds on this host, as a review now would launch it: its
    provider, its model and its effort, this host's statement of policy. A provider whose
    calls Relay cannot cap in money makes no call unless told how many it may (D-16);
    the run is on record before anything is launched, and a request sent again launches
    nothing."""
    from relay.providers.codex_suite import CALLS, run_codex_suite

    if asked.calls is None or asked.calls < CALLS:
        print(
            f"relay: the counterpart's suite makes {CALLS} call(s) of the provider, whose "
            f"calls Relay cannot cap in money: say how many it may make, with --calls {CALLS} "
            "or more. Nothing was run",
            file=sys.stderr,
        )
        return 1
    try:
        host = host_identity(state_directory())
    except (HostIdentityDamaged, OSError) as cannot:
        print(f"relay: {cannot}", file=sys.stderr)
        return 1
    if asked.request_id:
        # Sent again: what it did is read first, by the request alone, whichever build of
        # Relay worded its handle and whatever has become of its review since (S4-S3B-3.6,
        # 3.7). Of this installation's requests only.
        async with pool.connection() as connection:
            known = await (
                await connection.execute(
                    "SELECT installation::text AS installation FROM boundary_requests "
                    "WHERE request_id = %s",
                    (asked.request_id,),
                )
            ).fetchone()
        done = await BoundaryRuns(pool, Boundaries(pool), _no_suite).of_request(
            asked.request_id, COUNTERPART
        )
        if known is not None and done is not None:
            if known["installation"] != await _installation(pool):
                print(
                    f"relay: request {asked.request_id} was made of another installation",
                    file=sys.stderr,
                )
                return 1
            print(f"request {asked.request_id}", flush=True)
            return _said_of_counterpart_run(done, host)
    # A review's own profile is resolved before the handle is taken, and named in it with
    # its project: the request is of that review, wherever it is sent again from
    # (S4-S3B-2.9). Without `--review`, the handle is worded as the build before worded it,
    # so its requests can still be read (S4-S3B-2.8).
    project = live = None
    if asked.review:
        try:
            project = await _project(pool, asked)
        except NoProject as none:
            print(f"relay: {none}", file=sys.stderr)
            return 1
        async with pool.connection() as connection:
            live = await live_review(connection, project, asked.review)
        if (
            stale := stale_review(getattr(asked, "exchange", None), live, asked.review)
        ) is not None:
            print(f"relay: {stale}. Nothing was run", file=sys.stderr)
            return 1
    asking = f"the counterpart's bounds on {host}, retrying {asked.retry or 'none'}" + (
        f", for the review {live['exchange_id']} of {project}/{asked.review}"
        if live is not None
        else f", for a review of {project}/{asked.review}"
        if asked.review
        else ""
    )
    try:
        request = await _handle(pool, command, asked.request_id, "doctor", asking, project)
    except authority.Refused as refused:
        print(f"relay: {refused}", file=sys.stderr)
        return 1
    print(f"request {request.request_id}", flush=True)
    on_record = await BoundaryRuns(pool, Boundaries(pool), _no_suite).of_request(
        request.request_id, COUNTERPART
    )
    if on_record is not None:
        # Sent again: what it did is read, whatever has changed since (S4-S3B-1.10).
        return _said_of_counterpart_run(on_record, host)
    # The profile tried: a review under way's own, as it was fixed when it started
    # (S4-S3B-1.9); otherwise what reviews that start from now will have.
    async with pool.connection() as connection:
        policy = await exchanges.policy_in(connection)
    if asked.review and live is None:
        print(f"relay: no review of {asked.review} is under way. Nothing was run", file=sys.stderr)
        return 1
    provider, model, effort = (
        (live["provider"], live["model"], live["effort"] or "")
        if live is not None
        else (policy.provider, policy.model, policy.effort)
    )
    if live is None and (policy.disabled or not model):
        print(
            "relay: no counterpart reviews roadmaps here, or no model is set for it: see "
            "`relay counterpart show`. Nothing was run",
            file=sys.stderr,
        )
        return 1
    if provider != "codex":
        # The suite is Codex's, and a pass of it is no pass for another provider
        # (S4-S3B-1.7).
        print(
            f"relay: the counterpart is set to {provider}, and only codex can be tried and "
            "served here. Nothing was run",
            file=sys.stderr,
        )
        return 1
    statement = await authority.policy_of(pool, host)
    if statement is None:
        print(
            f"relay: no statement of this host's remote policy has been made for it ({host}): "
            '`relay policy state "<statement>" --counterpart-host`. Nothing was run',
            file=sys.stderr,
        )
        return 1
    settings = await settings_of(pool)
    binary = str(settings.get("codex_cli", "codex"))
    adapter = CodexAdapter(binary)
    runtime = await codex_runtime_now(adapter, host, statement.statement, model, effort)
    digest = codex_boundary_digest(runtime)

    async def suite(role: str, on: Mapping[str, str], expecting: str) -> SuiteResult:
        return await run_codex_suite(
            state_directory(), host, binary=binary, model=model,
            remote_policy=statement.statement, calls_allowed=asked.calls,
            expecting=expecting, effort=effort,
        )  # fmt: skip

    runs = BoundaryRuns(pool, Boundaries(pool), suite)
    retry = uuid.UUID(asked.retry) if asked.retry else None

    async def work_out() -> Mapping[str, str]:
        return {COUNTERPART: digest}

    try:
        wanted = await runs.open_request(
            request.request_id, await _installation(pool), retry, work_out
        )
        if await runs.to_launch(request.request_id, wanted):
            print(
                f"{CALLS} call(s) of {provider} {model} at effort {effort or 'none named'}, "
                f"of the {asked.calls} allowed. Relay knows no price for them (D-16)",
                flush=True,
            )
        made = await runs.run(
            request.request_id, COUNTERPART, wanted[COUNTERPART], runtime, retry=retry,
            exercising=digest,
        )  # fmt: skip
    except RunRefused as refused:
        print(f"NOT  {refused}")
        return 1
    return _said_of_counterpart_run(made, host)


async def _no_suite(role: str, on: Mapping[str, str], expecting: str) -> SuiteResult:
    raise AssertionError("nothing is launched to read what a request did")


def _said_of_counterpart_run(made: Attempt, host: str) -> int:
    how = "run now" if made.launched_now else "as on record"
    detail = f": {made.detail}" if made.detail else ""
    print(
        f"{'ok ' if made.state in ('passed', 'fresh') else 'NOT'}  the bounds of the counterpart "
        f"on {host}: {made.state}{detail} (attempt {made.attempt_id}, {how})"
    )
    return 0 if made.state in ("passed", "fresh") else 1


async def _project(pool: Pool, asked: argparse.Namespace) -> str:
    """The project this command means. A request sent again means the project it was
    resolved to when it was first made, wherever it is sent again from."""
    if getattr(asked, "request_id", None):
        for known in journal.read(journal.journal_file()):
            if known.request_id == asked.request_id and known.project:
                return known.project
    return await select_project(pool, asked.project, os.environ, Path.cwd())


def _typed(project: str, asked: argparse.Namespace) -> str:
    """What a deciding command asks, as it was typed: the project, the verb, what it names
    and what it says. A request sent again is the same request only if it types the same."""
    return ":".join(
        [
            project,
            asked.verb,
            getattr(asked, "target", "") or "",
            getattr(asked, "text", None) or "",
            getattr(asked, "reason", None) or "",
            # A feature started from a version of the analysis is asked for as that
            # version: the same words stated by the person, or another version saying
            # the same, is another request, from the moment its handle is taken.
            # A start says which of the two it is, in so many words. A handle taken for
            # a start by a build that did not say is neither: it could have been either,
            # nothing on record tells which, and it is refused for both. A start that
            # was left unfinished under such a handle is made again under a new one.
            *(
                []
                if asked.verb != "start"
                else [f"analysis {asked.analysis}"]
                if getattr(asked, "analysis", None) is not None
                else ["stated by the person"]
            ),
        ]
    )


async def _require_made_here(pool: Pool, request_id: str) -> None:
    """Refuse a request the journal says was made of another installation."""
    installation = await _installation(pool)
    for known in journal.read(journal.journal_file()):
        if known.request_id == request_id and known.installation != installation:
            raise authority.Refused(
                f"request {request_id} was made of installation {known.installation}, and "
                f"this is {installation}: nothing is done, and nothing of it is answered here"
            )


async def _logs(asked: argparse.Namespace) -> int:
    """Read the project's log tail: its lines, as they were redacted where they were
    made; or how the tail stands. It reads, and changes nothing."""
    from relay.application import tail
    from relay.application.leadership import installation_of

    narrowed = {name: getattr(asked, name) for name in ("role", "worker", "call", "search")}
    async with _opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
        except NoProject as none:
            print(f"relay: {none}", file=sys.stderr)
            return 1
        async with pool.connection() as connection:
            installation = await installation_of(connection)
        found = await tail.read(pool, broker, installation, project, **narrowed)
        if asked.doing == "status":
            print(json.dumps(_tail_status(found), indent=2) if asked.json else _tail_text(found))
            return 0
        if found["state"] != "on" and not (asked.follow and found["state"] == "unreadable"):
            print(f"relay: {_tail_text(found)}", file=sys.stderr)
            return 1
        if found["state"] == "unreadable":
            # A follower that starts while the tail cannot be read says so, and waits
            # for it as it would later on (S8-S1-3.4).
            print(f"relay: {_tail_text(found)}", file=sys.stderr)
        if asked.export:
            try:
                written = tail.export(Path(asked.export), found["lines"])
            except FileExistsError:
                print(
                    f"relay: {asked.export} exists: an export is written to a new file, and "
                    "nothing was written",
                    file=sys.stderr,
                )
                return 1
            print(f"{written} line(s) written to {asked.export}, which only you can read")
            return 0

        def show(lines: list[dict[str, Any]]) -> None:
            for line in lines:
                print(json.dumps(line, ensure_ascii=False) if asked.json else tail.line_text(line))
            sys.stdout.flush()

        show(found["lines"])
        stop = _until_told_to_stop() if asked.follow else None
        while stop is not None and not stop.is_set():
            # A bounded wait, and then the session is asked about afresh: that read is
            # when a batch is authorised (S8-3.4).
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), tail.WAIT)
            found = await tail.read(
                pool, broker, installation, project, cursor=found["cursor"], **narrowed
            )
            if found["state"] == "unreadable":
                # Not to be read just now: a change under way, or Redis away. A
                # follower says so and goes on asking, from where it was (S8-S1-2.7).
                print(f"relay: {_tail_text(found)}", file=sys.stderr)
                found["cursor"] = found["cursor"] or None
                continue
            if found["state"] != "on":
                print(f"relay: {_tail_text(found)}", file=sys.stderr)
                return 0
            if found["replaced"]:
                print(
                    "relay: the tail's session or its Redis changed, or lines were trimmed "
                    "past where this was: part of the tail is not shown, and what follows "
                    "is what there is now",
                    file=sys.stderr,
                )
            show(found["lines"])
    return 0


def _tail_status(found: dict[str, Any]) -> dict[str, Any]:
    return {name: found.get(name) for name in ("state", "session", "kept", "why")}


def _tail_text(found: dict[str, Any]) -> str:
    session = found["session"]
    if found["state"] == "off":
        last = (
            ""
            if session is None
            else f" The last, session {session['revision']}, "
            + ("ran out" if session["standing"] == "ended" else f"was {session['ended_because']}")
            + f" (it was to end {session['ends_at']})."
        )
        return (
            "the log tail is off: nothing is captured. Turn it on with "
            "`relay logs on [--level activity|text] [--minutes N]`." + last
        )
    on = (
        f"the log tail is on at the {session['level']} level, as session "
        f"{session['revision']}, enabled by {session['enabled_by']}, until {session['ends_at']}"
    )
    if found["state"] == "unreadable":
        return f"{on}; its lines could not be read: {found['why']}"
    return f"{on}; {found['kept']} line(s) kept"


async def _dashboard(asked: argparse.Namespace) -> int:
    """Serve one project's dashboard until told to stop. It needs the `dashboard` extra,
    which nothing else of Relay needs (D-25)."""
    try:
        import uvicorn

        from relay.dashboard import access
        from relay.dashboard.app import create
    except ImportError:
        print(
            "relay: the dashboard is an extra that is not installed: install Relay with it, "
            "`relay[dashboard]`",
            file=sys.stderr,
        )
        return 1
    try:
        how = access.settle(
            bind=asked.bind,
            port=asked.port,
            public_origin=asked.public_origin,
            token=os.environ.get("RELAY_DASHBOARD_TOKEN"),
            require_token=asked.require_token,
            trusted_proxies=tuple(asked.trusted_proxy),
        )
    except access.CannotServe as refused:
        print(f"relay: {refused}", file=sys.stderr)
        return 1
    async with _opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
        except NoProject as none:
            print(f"relay: {none}", file=sys.stderr)
            return 1
        print(f"{how.said_at_start()}\nproject: {project}", flush=True)
        app = create(pool, project, how, broker=broker)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=how.host,
                port=how.port,
                log_level="warning",
                # The peer is who is connected to the socket, and nobody a header names.
                proxy_headers=False,
                server_header=False,
                # A page left open on the ledger does not keep it from stopping.
                timeout_graceful_shutdown=3,
            )
        )
        app.stopping.clear()
        stopped = asyncio.create_task(_stop_streams_when(server, app))
        try:
            await server.serve()
        finally:
            stopped.cancel()
    return 0


async def _stop_streams_when(server: Any, app: Any) -> None:
    """End the dashboard's open streams as soon as it is told to stop: the server waits
    for its replies to finish, and a stream never would."""
    while not server.should_exit:
        await asyncio.sleep(0.2)
    app.stopping.set()


async def _autonomy(asked: argparse.Namespace) -> int:
    """Each feature's policy as it stands: read by anyone, changes nothing."""
    async with _opened() as (pool, _):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
        except NoProject as none:
            print(f"relay: {none}", file=sys.stderr)
            return 1
        found = await reading.autonomy_of(pool, project, asked.feature)
    print(json.dumps(found, indent=2) if asked.json else reading.autonomy_text(found))
    return 0


async def _budgets(asked: argparse.Namespace) -> int:
    """Every budget of the project as it stands: read by anyone, changes nothing."""
    async with _opened() as (pool, _):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
        except NoProject as none:
            print(f"relay: {none}", file=sys.stderr)
            return 1
        async with pool.connection() as connection:
            found = await budgets.of_project(connection, project)
    print(json.dumps(found, indent=2) if asked.json else reading.budgets_text(found))
    return 0


async def _decide(asked: argparse.Namespace, command: Sequence[str]) -> int:
    """One decision of the Product Owner's: resolved against the record, shown on the
    terminal, confirmed by the passphrase, carried out under a handle taken first, and
    answered with the service's receipt."""
    verb = asked.verb
    async with _opened() as (pool, broker):
        try:
            project = await _project(pool, asked)
            if verb == "start":
                # A feature is started from a problem the person states, or from a
                # version of the Interpreter's analysis that they name (3C-2.9). Either
                # way the words are shown on the terminal before the passphrase is asked
                # for, and starting it is theirs.
                named = getattr(asked, "analysis", None)
                if (named is None) == (asked.text is None):
                    raise deciding.CannotDecide(
                        "a feature is started from a problem you state, or from an analysis "
                        "you name with --analysis: one of them, and not both"
                    )
                if named is not None:
                    analysis = await conversations.analysis_of(pool, project, named)
                    if analysis is None:
                        raise deciding.CannotDecide(
                            f"there is no analysis {named} of {project}: the latest is in "
                            "the session's `context`"
                        )
                    asked.text = analysis["text"]
            if asked.request_id:
                if asked.request_id.startswith("confirm:"):
                    # The name a confirmation gives its own request. Nobody else's.
                    raise deciding.CannotDecide(
                        "a request's identity does not begin with `confirm:`: that is how "
                        "a prepared action names its confirmation"
                    )
                # Of this installation: the journal says which one a request was made
                # of, and another installation may have a project and a request of the
                # same names. Asked before anything here is looked at or claimed.
                await _require_made_here(pool, asked.request_id)
                # Sent again, a request is answered by its own receipt, which says what
                # it was for: another command given the handle of a decision that took
                # effect is refused, and is shown nothing.
                if done := await deciding.receipt_on_record(
                    pool,
                    asked.request_id,
                    project,
                    verb,
                    getattr(asked, "target", "") or "",
                    getattr(asked, "text", None),
                    getattr(asked, "reason", None),
                    getattr(asked, "analysis", None),
                ):
                    # It decided what it decided, and decides nothing now. No passphrase
                    # is asked for, and what it was about need no longer be there.
                    print(f"request {asked.request_id}")
                    print(f"{done.disposition}: {done.outcome} (as on record)")
                    if done.material:
                        print(f"material approved: {done.material}")
                    return 0 if done.disposition == "effective" else 1
            relay = await assemble(pool, broker)
            try:
                decision = await deciding.resolve(
                    relay,
                    project,
                    verb,
                    getattr(asked, "target", "") or "",
                    getattr(asked, "text", None),
                    getattr(asked, "reason", None),
                    getattr(asked, "analysis", None),
                )
            except deciding.CannotDecide:
                # Sent twice at once: the other one decided while this one was looking,
                # and what it was about is no longer waiting. The receipt is there now,
                # written in the transaction that closed it: both are given it.
                if asked.request_id and (
                    done := await deciding.receipt_on_record(
                        pool,
                        asked.request_id,
                        project,
                        verb,
                        getattr(asked, "target", "") or "",
                        getattr(asked, "text", None),
                        getattr(asked, "reason", None),
                        getattr(asked, "analysis", None),
                    )
                ):
                    print(f"request {asked.request_id}")
                    print(f"{done.disposition}: {done.outcome} (as on record)")
                    if done.material:
                        print(f"material approved: {done.material}")
                    return 0 if done.disposition == "effective" else 1
                raise
            request = await _handle(
                pool, command, asked.request_id, command[0], _typed(project, asked), project
            )
            print(f"request {request.request_id}", flush=True)
            # Shown where the passphrase is then read: what is confirmed is what is seen.
            # The prompt itself says, in Relay's own words, what the passphrase is for.
            terminal.say(decision.shown)
            revision = await authority.require(
                pool, terminal.read_secret(f"The Product Owner's passphrase, to {decision.to}: ")
            )
            # Recorded with the decision, and held to the passphrase as it is where the
            # decision is made.
            confirmation.by_passphrase(revision)
            receipt = await decision.carry_out(request.request_id)
            # Whatever the decision leaves for Relay to do by itself is the control
            # plane's: it is told, here, after the decision has committed.
            await wake(pool, relay.installation, project)
        except (
            deciding.CannotDecide,
            NoProject,
            authority.Refused,
            terminal.NoTerminal,
            ActionRefused,
            IntegrationRefused,
            NotConfigured,
            LookupError,
        ) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print(f"{receipt.disposition}: {receipt.outcome}")
    if receipt.material:
        # The reviewed material this approval was of, as its gate showed it.
        print(f"material approved: {receipt.material}")
    return 0 if receipt.disposition == "effective" else 1


async def _prepare(asked: argparse.Namespace) -> int:
    """Record an action for the Product Owner to confirm. It decides nothing, asks for no
    passphrase and needs no terminal: this is what a model in the session may do."""
    async with _opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            relay = await assemble(pool, broker)
            # Resolved now, against the record as it stands: what cannot be done is
            # refused here, and what can is kept with the record as it was shown.
            decision = await deciding.resolve(
                relay, project, asked.verb, asked.target, asked.text, asked.reason
            )
            # Kept by the whole identity of what it names, however it was typed: the same
            # thing is meant when it is confirmed, whatever else is waiting by then.
            made = await prepared.prepare(
                pool, project, asked.verb, decision.target_id or asked.target, asked.text,
                asked.reason, asked.why, decision.shown, decision.basis,
            )  # fmt: skip
        except (deciding.CannotDecide, NoProject, NotConfigured, LookupError, ValueError) as no:
            print(f"relay: {no}", file=sys.stderr)
            return 1
    print(f"prepared {made.code}")
    print(
        f"Nothing has been decided. The Product Owner confirms it at a terminal of their "
        f"own, within the hour: `relay confirm {made.code}`"
    )
    return 0


async def _confirm(asked: argparse.Namespace, command: Sequence[str]) -> int:
    """The Product Owner takes a prepared action: shown as it was prepared, held to the
    record as it was then, confirmed by the passphrase. The code is the handle: confirmed,
    it returns its receipt for good; stale or expired, it does nothing, and says so."""
    code = asked.code.strip().lower()
    request_id = f"confirm:{code}"
    async with _opened() as (pool, broker):
        try:
            made = await prepared.find(pool, code)
            if made is None:
                raise deciding.CannotDecide(f"nothing was prepared under the code {code!r}")
            # The project the person means, worked out as for any command and before
            # anything of the code is used: a code does not choose its own project, and
            # is not answered, the first time or again, to someone who means another.
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            if project != made.project_id:
                raise deciding.CannotDecide(
                    f"this was prepared for {made.project_id}, and the project meant here is "
                    f"{project}: nothing is done"
                )
            # The handle first: `confirm:<code>` is this code's request and nobody
            # else's. One that some other command used under that name is refused here,
            # before any receipt of its is looked at.
            await authority.take_handle(pool, request_id, "confirm", code)

            async def answered() -> Receipt | None:
                # The receipt on record under this code's request, if it is the receipt
                # of the action that was prepared and of no other.
                assert made is not None
                return await deciding.receipt_on_record(
                    pool, request_id, project, made.verb, made.target, made.said, made.reason
                )

            if done := await answered():
                print(f"{done.disposition}: {done.outcome} (as on record: this code was confirmed)")
                if done.material:
                    print(f"material approved: {done.material}")
                return 0 if done.disposition == "effective" else 1
            if made.ended is not None:
                raise deciding.CannotDecide(f"{made.ended}. Nothing was done under this code")
            if made.expired:
                # Unused and past its hour. A code a confirmation has taken is not
                # expired, however long ago: it is settled by what that confirmation
                # decides, and a second terminal, or the same one after a crash,
                # carries that same confirmation on.
                if await prepared.end(
                    pool, code, "this expired unused, an hour after it was prepared"
                ):
                    raise deciding.CannotDecide(
                        "this expired unused, an hour after it was prepared. Nothing was done"
                    )
                # It was not this that settled it: a confirmation took the code in time,
                # a moment before, or it had ended some other way. What is true of it is
                # read again, and this terminal says that and not what it supposed.
                again = await prepared.find(pool, code)
                assert again is not None
                if again.ended is not None:
                    raise deciding.CannotDecide(f"{again.ended}. Nothing was done under this code")
                made = again
            relay = await assemble(pool, broker)
            try:
                # Resolved against the record as it stands, and compared with the record
                # as it was prepared against: if it has moved, the code is stale. What is
                # then carried out is held, where the service decides it, to the record
                # as it has just been shown.
                decision = await deciding.resolve(
                    relay, project, made.verb, made.target, made.said, made.reason
                )
                # As this build describes the record, or as the build that prepared it did.
                moved = made.basis not in (decision.basis, *decision.also)
            except deciding.CannotDecide:
                moved = True
            if moved and (done := await answered()):
                # It has moved because this very code was confirmed at another terminal
                # a moment ago: the item closes in the transaction that writes the
                # receipt. Both terminals are given that one answer.
                print(f"{done.disposition}: {done.outcome} (as on record: this code was confirmed)")
                if done.material:
                    print(f"material approved: {done.material}")
                return 0 if done.disposition == "effective" else 1
            if moved:
                # What it was prepared against is closed, or is no longer what was
                # shown. That is this code's answer, for good.
                # Said durably, also of a code this same confirmation took earlier and
                # then decided nothing under: it is not offered again as something
                # that confirming would finish.
                await prepared.end(
                    pool,
                    code,
                    "stale: what this was prepared against has changed since",
                    taken_by=request_id,
                )
                print(
                    "stale: nothing changed. What this was prepared against has been "
                    "decided, or has changed, since it was prepared"
                )
                return 1
            journal.note(
                journal.journal_file(), command, await _installation(pool), project, request_id
            )
            print(f"request {request_id}", flush=True)
            # Why it is proposed is whoever prepared it speaking, a model as likely as
            # not: shown with every control character made visible, and before the
            # action itself, which is Relay's own account and is what stands above the
            # prompt.
            terminal.say(
                "Prepared for you to confirm, and nothing of it has been done.\n"
                f"Why it is proposed, in the words of whoever prepared it:\n\n"
                f"  {terminal.visible(made.why)}\n\n{decision.shown}"
            )
            revision = await authority.require(
                pool,
                terminal.read_secret(f"The Product Owner's passphrase, to {decision.to}: "),
            )
            confirmation.by_passphrase(revision)
            # Taken now, by the database's clock: a person who took their time at the
            # prompt finds here that the hour has passed, and of two terminals with one
            # code only one goes on.
            if not await prepared.consume(pool, code, request_id):
                raise deciding.CannotDecide(
                    "this code expired, or was taken at another terminal, while it was "
                    "waiting to be confirmed. Nothing was done under it here"
                )
            receipt = await decision.carry_out(request_id)
            await wake(pool, relay.installation, project)
        except (
            deciding.CannotDecide,
            NoProject,
            authority.Refused,
            terminal.NoTerminal,
            ActionRefused,
            IntegrationRefused,
            NotConfigured,
            LookupError,
        ) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print(f"{receipt.disposition}: {receipt.outcome}")
    if receipt.material:
        # The reviewed material this approval was of, as its gate showed it.
        print(f"material approved: {receipt.material}")
    return 0 if receipt.disposition == "effective" else 1


async def _costs(asked: argparse.Namespace) -> int:
    """What calls have used, as known now (PO-9). With `--summary`, beside it what a
    completed feature's summary recorded when it completed, which a late report does not
    change."""
    async with _opened() as (pool, _):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            if asked.summary and not asked.feature:
                raise LookupError("a summary is a feature's: say which, `relay costs F1 --summary`")
            # A name that is no feature of the project has no account: it is refused,
            # and not answered with an account of nothing.
            # The summary first, and then now: what is frozen can then never know more
            # than what is beside it as the present. And a name that is no feature is
            # refused before either.
            if asked.story is not None and not asked.story.strip():
                # Said, and empty: not the same as not said, which is the project's
                # account (S6-S3-1.5).
                raise LookupError("--story names a story: it was given nothing")
            if asked.story and (asked.feature or asked.summary):
                raise LookupError(
                    "a story's account is asked for by itself: `relay costs --story S1`"
                )
            if asked.story:
                account, frozen = await story_usage(pool, project, asked.story), None
            elif asked.summary:
                account, frozen = await beside_its_summary(pool, project, asked.feature)
            else:
                account, frozen = await live_usage(pool, project, asked.feature), None
        except (NoProject, LookupError) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    if asked.json:
        print(
            json.dumps(
                {
                    "now": account,
                    "summary": frozen_account(frozen) if frozen is not None else None,
                }
                if asked.summary
                else account,
                indent=2,
                default=str,
            )
        )
        return 0
    print(account_text(account))
    if asked.story:
        print("\n".join(story_costs_text(account)))
    if asked.summary:
        print()
        print(summary_text(frozen))
    return 0


async def _watch(asked: argparse.Namespace) -> int:
    """The board, the events or the tokens, until interrupted. It reads, and never writes."""
    if not (math.isfinite(asked.every) and asked.every > 0):
        # Asked before the database is opened: an interval of nothing would read it
        # without a pause for as long as the command ran.
        print("relay: --every is a number of seconds above nothing", file=sys.stderr)
        return 1
    if asked.feature and not asked.tokens:
        print(
            "relay: --feature is for the tokens view: `relay watch --tokens --feature F1`",
            file=sys.stderr,
        )
        return 1
    async with _opened() as (pool, _):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            view = "events" if asked.events else "tokens" if asked.tokens else "board"
            stop = _until_told_to_stop()
            await watching.watch(
                pool,
                project,
                view,
                once=asked.once,
                every=asked.every,
                as_json=asked.json,
                feature_id=asked.feature,
                stop=stop,
            )
        except (NoProject, LookupError) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    return 0


async def _behaviour_selected(
    pool: Pool, project: str, behaviour: str | None, version: int | None
) -> dict[str, Any]:
    """The behaviour a session is opened for, of the version it was selected from: both
    named, and the behaviour in that version's content (I-9, C-7)."""
    if behaviour is None or version is None:
        raise LookupError("a session for a behaviour names both --behaviour and --version")
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT theory_id, content FROM ingest_theories WHERE project_id = %s "
                "AND version = %s",
                (project, version),
            )
        ).fetchone()
    if row is None:
        raise LookupError(f"{project} has no theory version {version}")
    if not any(each["behaviour"] == behaviour for each in row["content"]["behaviours"]):
        raise LookupError(f"theory version {version} has no behaviour {behaviour}")
    return {"project": project, "version": version, "behaviour": behaviour,
            "theory_id": row["theory_id"]}  # fmt: skip


async def _explain(asked: argparse.Namespace) -> int:
    """`relay explain`: one question, answered by the Interpreter from the accepted theory,
    checked against what Relay included before anything of it is shown (I-9, C-5)."""
    import tempfile

    from relay.application.redaction import known_secrets
    from relay.ingest import explain

    async with _opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            if asked.history or asked.show:
                if asked.question or asked.scope:
                    raise LookupError("--history and --show take no question and no --scope")
                kept = await explain.history(pool, project, asked.show)
                if asked.show and not kept:
                    raise LookupError(f"{project} has no explanation {asked.show}")
                if asked.json:
                    print(json.dumps({"explanations": kept}, indent=2, default=str))
                else:
                    for each in kept:
                        print(_explained(each))
                return 0
            if not (asked.question or "").strip():
                raise LookupError('say what you want explained: `relay explain "How does …?"`')
            relay = await assemble(pool, broker)
            async with pool.connection() as connection:
                if await stated_policy(connection) is None:
                    raise host.NotLaunched(
                        "no statement of this host's remote policy has been made, and without "
                        "one no call is launched: state it with `relay policy state`"
                    )
            profile = profile_of(relay.settings, "interpreter")
            launch = host.Launch(
                binary=str(relay.settings.get("cli", "claude")),
                model=profile.model,
                budget_usd=profile.budget_usd or DEFAULT_BUDGET_USD,
                timeout=profile.timeout,
                server=host.server_command(project),
                server_environment=host.for_the_server(os.environ, Path.cwd()),
                workdir=journal.journal_file().parent / "session",
            )
            secrets = known_secrets(os.environ)
            if not asked.json:
                terminal.say(
                    "relay explain: one call to the Interpreter, through your Claude login, "
                    "which reads the accepted theory and nothing else. Nothing is shown until "
                    "its answer has been checked.\n"
                )

            async def call(brief: str, conversation: Any) -> tuple[str | None, str, str | None]:
                launch.workdir.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="relay-explain-") as scratch:
                    config = Path(scratch) / "servers.json"
                    config.write_text(json.dumps({"mcpServers": {SERVER_NAME: {
                        **host.servers(launch)["mcpServers"][SERVER_NAME],
                        "args": [*launch.server[1:], "--conversation", str(conversation)],
                    }}}))  # fmt: skip
                    ran = await host.turn(
                        pool, launch, config, conversation, project, asked.question,
                        lambda _: None, briefing=brief,
                        kept=lambda _: explain.KEPT_AS,
                    )  # fmt: skip
                text = ran.terminal.text if ran.terminal is not None and ran.accepted else None
                return text, ran.state, ran.reason

            done = await explain.ask(
                pool, project, asked.question, list(asked.scope), call, secrets
            )
        except explain.NeedsApproval as needed:
            print(f"relay: {needed}", file=sys.stderr)
            return 3
        except (
            NoProject,
            NotConfigured,
            host.NotLaunched,
            LookupError,
            explain.ExplainRefused,
        ) as no:
            print(f"relay: {no}", file=sys.stderr)
            return 2
    if asked.json:
        print(json.dumps(done, indent=2, default=str))
    else:
        print(_explained(done))
    return 0 if done["state"] == "checked" else 4


def _explained(said: dict[str, Any]) -> str:
    """An explanation for a terminal: each sentence with its claims and their labels,
    every word of it shown as nothing that could move the cursor."""
    lines = [
        f"explanation {said['explanation']}"
        + (f", of theory version {said['version']}" if "version" in said else "")
        + (f", components {', '.join(said['components'])}" if said.get("components") else "")
        + f": {said['state']}"
    ]
    if "result" in said:
        lines.append(f"  {said['result']}")
    for each in said.get("answer", []):
        lines.append("  " + terminal.visible(each["text"]))
        lines.append(f"    ({each['label']})")
        for claim in each["claims"]:
            lines.append(f"    claim {terminal.visible(claim['claim'])}: {claim['label']}")
    for each in said.get("not_known", []):
        lines.append("  not known: " + terminal.visible(each))
    if "unchecked" in said:
        lines.append("  " + terminal.visible(said["unchecked"]["text"]))
        lines.append(f"  ({said['note']})")
    if said.get("tools_refused"):
        lines.append(f"  tools refused: {', '.join(said['tools_refused'])}")
    lines.append("  " + (said.get("not_evidence") or "An explanation is not evidence."))
    return "\n".join(lines)


async def _session(asked: argparse.Namespace) -> int:
    """The Product Owner's conversation with Relay (PO-3), hosted by Relay: a line from the
    person at their terminal, one call with Relay's own server and no other tool, and so
    on until they end it. The session reads and prepares. It decides nothing."""
    async with _opened() as (pool, broker):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            relay = await assemble(pool, broker)
            profile = profile_of(relay.settings, "interpreter")
            launch = host.Launch(
                binary=str(relay.settings.get("cli", "claude")),
                model=asked.model or profile.model,
                budget_usd=profile.budget_usd or DEFAULT_BUDGET_USD,
                timeout=profile.timeout,
                server=host.server_command(project),
                server_environment=host.for_the_server(os.environ, Path.cwd()),
                workdir=journal.journal_file().parent / "session",
            )
            subject = None
            if asked.behaviour is not None or asked.version is not None:
                subject = await _behaviour_selected(pool, project, asked.behaviour, asked.version)
            terminal.say(
                f"relay session: {project}. The Interpreter reads Relay's record and can "
                "prepare an action for you to confirm; it decides nothing. End with Ctrl-D "
                "or /quit.\n"
            )
            turns = await host.converse(
                pool,
                project,
                launch,
                listen=lambda: terminal.read_line("you: "),
                # What a model wrote, shown a line at a time with nothing in it that
                # could move the cursor or rewrite what is above.
                say=lambda text: print(
                    "\n".join(terminal.visible(line) for line in text.splitlines()), flush=True
                ),
                subject=subject,
            )
        except (NoProject, NotConfigured, host.NotLaunched, terminal.NoTerminal, LookupError) as no:
            print(f"relay: {no}", file=sys.stderr)
            return 1
        except BrokenPipeError:
            # Whatever was reading what the session says has gone. The turn that was
            # being made is on record as one nobody knows the end of.
            with contextlib.suppress(OSError, ValueError):
                # Nothing more can be said there, and nothing more is tried at exit.
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            print("relay: the session's output was closed: the session is ended", file=sys.stderr)
            return 1
    print(f"relay session: ended after {turns} turn(s). `relay costs` has what they used.")
    return 0


async def _session_server(asked: argparse.Namespace) -> int:
    """The server a session's calls are given: started by the CLI, for one project and
    one conversation, speaking the protocol on standard input and output."""
    async with _opened() as (pool, broker):
        relay = await assemble(pool, broker)
        await serve(Server(relay, asked.project, uuid.UUID(asked.conversation)))
    return 0


async def _read(asked: argparse.Namespace) -> int:
    """What may be read by anyone: no terminal, no passphrase, and nothing changed."""
    async with _opened() as (pool, _):
        try:
            project = await select_project(pool, asked.project, os.environ, Path.cwd())
            facts: object
            if asked.command == "status":
                facts = await reading.status(pool, project)
                said = reading.status_text(facts)
            elif asked.command == "inbox":
                items = await Inbox(pool).items(project)
                facts, said = (
                    [reading.item_facts(each) for each in items],
                    reading.inbox_text(items),
                )
            elif asked.command == "show":
                item = await Inbox(pool).item(project, asked.target)
                # Or any gate of the project, decided ones too, by its whole identity,
                # as the ledger gives it (S6-3.6).
                decided = None if item else await reading.gate(pool, project, asked.target)
                if item is None and decided is None:
                    raise LookupError(
                        f"nothing waiting in {project} is {asked.target!r}, and no gate of "
                        "it has that identity: see `relay inbox`, or `relay ledger` for a "
                        "gate that was decided"
                    )
                if item is not None:
                    facts, said = reading.item_facts(item), reading.item_text(item)
                else:
                    assert decided is not None
                    facts, said = decided, reading.gate_text(decided)
            elif asked.command == "roadmap":
                facts = await reading.roadmap(pool, project, asked.feature)
                said = reading.roadmap_text(facts)
            else:
                facts = await reading.ledger(pool, project, asked.subject, asked.since)
                said = reading.ledger_text(facts)
        except (NoProject, LookupError) as refused:
            print(f"relay: {refused}", file=sys.stderr)
            return 1
    print(json.dumps(facts, indent=2, default=str) if asked.json else said)
    return 0


def _requests() -> int:
    for request in journal.read(journal.journal_file()):
        project = f" [{request.project}]" if request.project else ""
        print(f"{request.request_id}  {request.at}{project}  relay {' '.join(request.command)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Every command of `relay`, as `relay --help` shows it. The documentation's command
    reference is generated from this, so that it cannot say what the CLI does not take."""
    parser = argparse.ArgumentParser(prog="relay")
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="run the control plane")
    up.add_argument("--every", type=float, default=processes.EVERY, help=argparse.SUPPRESS)
    worker = commands.add_parser("worker", help="run a worker")
    of_worker = worker.add_subparsers(dest="doing", required=True)
    start = of_worker.add_parser("start", help="serve one role")
    start.add_argument("--role", required=True, choices=WORKER_ROLES, help="the role it serves")
    init = commands.add_parser(
        "init", help="set the installation up, register this checkout's project, set the passphrase"
    )
    init.add_argument("--project", help="the project's id (default: the checkout's name)")
    init.add_argument("--repository", help="the repository's address (default: the one remote)")
    init.add_argument("--trunk", help="the trunk branch (default: the branch checked out)")
    init.add_argument("--workspaces", help="where runs work (outside the home directory)")
    init.add_argument("--mirrors", help="where Relay keeps its copies of repositories")
    init.add_argument("--image", help=f"the oracle's container image (default {DEFAULT_IMAGE})")
    init.add_argument("--definitions", action="append", help="a directory of agent definitions")
    repeat = "repeat a request: what it did is returned, and nothing more is done"
    commands.add_parser("passphrase", help="change the Product Owner's passphrase").add_argument(
        "--request-id", help=repeat
    )
    policy = commands.add_parser("policy", help="the operator's statement of remote policy")
    of_policy = policy.add_subparsers(dest="doing", required=True)
    stating = of_policy.add_parser("state", help="state it, with the passphrase")
    stating.add_argument("statement", help="what remote policy applies to this host, in words")
    stating.add_argument("--request-id", help=repeat)
    on_this_host = (
        "for this host as a counterpart, by its identity: no other host's statement serves"
    )
    stating.add_argument("--counterpart-host", action="store_true", help=on_this_host)
    showing = of_policy.add_parser("show", help="show the statement in force")
    showing.add_argument("--counterpart-host", action="store_true", help=on_this_host)
    counterpart = commands.add_parser(
        "counterpart", help="the counterpart's review of roadmaps: show it, or set it"
    )
    of_counterpart = counterpart.add_subparsers(dest="doing", required=True)
    showing_it = of_counterpart.add_parser("show", help="as it is set, and each review under way")
    showing_it.add_argument("--json", action="store_true", help="the same facts, as JSON")
    setting = of_counterpart.add_parser(
        "set", help="set it for reviews that start later, with the passphrase"
    )
    setting.add_argument(
        "--policy",
        choices=("required", "best_effort", "disabled"),
        help="what happens when no counterpart can be had: wait, go on without, or never ask",
    )
    setting.add_argument(
        "--provider", choices=authority.COUNTERPART_PROVIDERS, help="the counterpart's provider"
    )
    setting.add_argument("--model", help="the model asked for")
    setting.add_argument("--effort", choices=exchanges.EFFORTS, help="how hard it reasons")
    setting.add_argument("--calls", type=int, help="the most calls one review may make (D-16)")
    setting.add_argument("--rounds", type=int, help="the most rounds one review may have")
    setting.add_argument(
        "--patience", type=int, help="seconds a round waits for a counterpart worker (D-18)"
    )
    setting.add_argument("--request-id", help=repeat)
    extending = of_counterpart.add_parser(
        "extend", help="allow a feature's roadmap review more calls (as `relay extend`)"
    )
    extending.set_defaults(verb="extend", reason=None)
    extending.add_argument("target", metavar="FEATURE", help="the feature, such as F1")
    extending.add_argument("text", metavar="CALLS", help="how many more calls")
    extending.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    extending.add_argument("--request-id", help=repeat)
    commands.add_parser("requests", help="the requests made from this machine, to repeat one")
    tailing = commands.add_parser(
        "logs",
        help="what this project's calls are doing, while you have its log tail turned on",
    )
    tailing.add_argument(
        "doing",
        nargs="?",
        choices=("on", "off", "status"),
        help="turn the tail on or off, or say how it stands (default: read its lines)",
    )
    tailing.add_argument(
        "--level",
        choices=("activity", "text"),
        default="activity",
        help="on: what happens (activity, the default), or also what is written (text)",
    )
    tailing.add_argument("--minutes", default="30", help="on: for how long (default: 30)")
    tailing.add_argument("--follow", action="store_true", help="stay, and print new lines")
    tailing.add_argument("--role", help="only this role's lines")
    tailing.add_argument("--worker", help="only this worker's lines")
    tailing.add_argument("--call", help="only this call's lines")
    tailing.add_argument("--search", metavar="TEXT", help="only lines containing this")
    tailing.add_argument(
        "--export",
        metavar="FILE",
        help="write the lines kept now to a new file that only you can read",
    )
    tailing.add_argument("--json", action="store_true", help="each line as JSON")
    tailing.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    tailing.add_argument(
        "--request-id", help="repeat a request: what it did is returned, nothing is done again"
    )
    tailing.set_defaults(verb="logs", reason=None, target="logs")
    showing_all = commands.add_parser(
        "dashboard",
        help="serve this project's roadmap and ledger to a browser (reads; decides nothing)",
    )
    showing_all.add_argument(
        "--port", type=int, default=8787, help="the port to listen on (default: 8787)"
    )
    showing_all.add_argument("--bind", help="the address to listen on (default: 127.0.0.1)")
    showing_all.add_argument(
        "--public-origin",
        metavar="https://HOST",
        help="where a TLS proxy publishes it: then a token is required, and requests are "
        "taken from that proxy alone",
    )
    showing_all.add_argument(
        "--trusted-proxy",
        action="append",
        default=[],
        metavar="ADDRESS",
        help="a proxy, other than one on this machine, that requests may come from",
    )
    showing_all.add_argument(
        "--require-token",
        action="store_true",
        help="ask for the token on a local dashboard too (RELAY_DASHBOARD_TOKEN)",
    )
    showing_all.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    governing = commands.add_parser(
        "autonomy", help="let Relay approve a feature's story gates without you, within limits"
    )
    of_autonomy = governing.add_subparsers(dest="doing", required=True)
    showing_autonomy = of_autonomy.add_parser("show", help="each feature's policy as it stands")
    showing_autonomy.add_argument("feature", nargs="?", help="one feature (default: every one)")
    showing_autonomy.add_argument("--json", action="store_true", help="the same facts, as JSON")
    turning_on = of_autonomy.add_parser(
        "on", help="approve up to N of a feature's story gates whose assessment's verdict is met"
    )
    turning_on.add_argument("target", metavar="FEATURE", help="the feature, such as F1")
    turning_on.add_argument("--stories", required=True, help="how many story gates, at most")
    turning_on.add_argument("--hours", help="for how long, by the clock, from now")
    turning_on.add_argument(
        "--cost", help="up to this cost, in US dollars at API prices (use, not a bill)"
    )
    turning_on.add_argument("--retries", help="until this many calls have given nothing")
    turning_on.add_argument("--findings", help="until this many findings have been raised")
    turning_off = of_autonomy.add_parser("off", help="every story gate waits for you again")
    turning_off.add_argument("target", metavar="FEATURE", help="the feature, such as F1")
    for each in (showing_autonomy, turning_on, turning_off):
        each.add_argument(
            "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
        )
    for each in (turning_on, turning_off):
        each.set_defaults(verb="autonomy", reason=None)
        each.add_argument(
            "--request-id", help="repeat a request: what it did is returned, nothing is done again"
        )
    budgeting = commands.add_parser(
        "budget", help="what a project, a feature or a story may use, and what it has used"
    )
    of_budget = budgeting.add_subparsers(dest="doing", required=True)
    showing_budgets = of_budget.add_parser("show", help="every budget as it stands")
    showing_budgets.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    showing_budgets.add_argument("--json", action="store_true", help="the same facts, as JSON")
    setting_budget = of_budget.add_parser(
        "set",
        help="set a scope's budget, or change its limits: what was used stays used",
    )
    setting_budget.set_defaults(verb="budget", reason=None)
    whose = setting_budget.add_mutually_exclusive_group(required=True)
    whose.add_argument("--whole-project", action="store_true", help="the project's own budget")
    whose.add_argument("--feature", metavar="FEATURE", help="a feature's budget")
    whose.add_argument("--story", metavar="STORY", help="a story's budget")
    raising_budget = of_budget.add_parser(
        "raise",
        help="change the limits of a budget that is used up, from its item in `relay inbox`",
    )
    raising_budget.set_defaults(verb="raise", reason=None)
    raising_budget.add_argument(
        "target", metavar="ITEM", help="the item, as `relay inbox` names it"
    )
    for each in (setting_budget, raising_budget):
        each.add_argument(
            "--calls", help="the most calls: every budget has this. Not named, it stays as it is"
        )
        each.add_argument(
            "--cost",
            help="the most cost, in US dollars at API prices (use, not a bill); `none` for no "
            "such limit. Not named, it stays as it is",
        )
        each.add_argument(
            "--tokens", help="the most tokens; `none` for no such limit. Not named, it stays"
        )
        if each is raising_budget:
            each.add_argument(
                "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
            )
            each.add_argument(
                "--request-id",
                help="repeat a request: what it did is returned, nothing is done again",
            )
    setting_budget.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    setting_budget.add_argument(
        "--request-id", help="repeat a request: what it did is returned, nothing is done again"
    )
    doctoring = commands.add_parser(
        "doctor", help="what would stop Relay working here, and what to do about each"
    )
    doctoring.add_argument("--json", action="store_true", help="the same facts, as JSON")
    doctoring.add_argument(
        "--boundary",
        action="store_true",
        help="run the boundary suite where no fresh pass is on record (paid calls)",
    )
    doctoring.add_argument(
        "--retry", metavar="ATTEMPT", help="buy another run for an uncertain one"
    )
    doctoring.add_argument(
        "--counterpart",
        action="store_true",
        help="with --boundary: try the counterpart's bounds on this host (paid calls)",
    )
    doctoring.add_argument(
        "--calls", type=int, help="with --counterpart: the most calls the suite may make (D-16)"
    )
    doctoring.add_argument(
        "--review",
        metavar="FEATURE",
        help="with --counterpart: try the profile of this feature's review under way",
    )
    doctoring.add_argument(
        "--exchange",
        help="with --review: the review it must be, refused if another has replaced it",
    )
    doctoring.add_argument(
        "--project", help="the project meant (default: RELAY_PROJECT, or this checkout's)"
    )
    doctoring.add_argument(
        "--request-id", help="repeat a request: what it did is returned, nothing is run again"
    )
    which = "the project meant (default: RELAY_PROJECT, or this checkout's)"
    # What anyone may read.
    for name, about in (
        ("status", "where each feature, story and behaviour stands, and what is owed"),
        ("inbox", "everything waiting for the Product Owner"),
        ("show", "one item of the inbox in full, as it will be decided on"),
        ("roadmap", "a feature's roadmap, and whether a proposal is waiting"),
        ("ledger", "the events of the project, in order"),
    ):
        looking = commands.add_parser(name, help=about)
        looking.add_argument("--project", help=which)
        looking.add_argument("--json", action="store_true", help="the same facts, as JSON")
        if name == "show":
            looking.add_argument(
                "target", metavar="ITEM", help="the item, by its handle in `relay inbox`"
            )
        if name == "roadmap":
            looking.add_argument(
                "feature", nargs="?", help="the feature, such as F1 (default: every one)"
            )
        if name == "ledger":
            looking.add_argument("--subject", help="only the events about this")
            looking.add_argument(
                "--since", type=int, default=0, help="only events after this one, by its number"
            )
    # What only the Product Owner may do: each asks for the passphrase at the terminal.
    for verb, about, takes in (
        ("approve", "approve what is put to you at a gate", ("ITEM",)),
        ("request-changes", "send a proposal back, saying why", ("ITEM", "--reason")),
        ("reject", "reject a story, at its gate or at work, saying why", ("ITEM", "--reason")),
        (
            "retry",
            "allow another try: a call, a refused push, a final check",
            ("ITEM", "--reason?"),
        ),
        ("set-aside", "leave work stopped and take its question out of the inbox", ("ITEM",)),
        ("answer", "answer a question a role asked", ("ITEM", "TEXT")),
        ("replace-decision", "replace a decision in force with another", ("ITEM", "TEXT")),
        ("pause", "pause a feature, saying why", ("ITEM", "--reason")),
        ("resume", "resume a paused feature", ("ITEM",)),
        ("cancel", "cancel a feature for good, saying why", ("ITEM", "--reason")),
        ("waive", "go on without the counterpart's review a roadmap is waiting for", ("ITEM",)),
        (
            "extend",
            "allow a feature's roadmap review more counterpart calls",
            ("ITEM", "TEXT"),
        ),
    ):
        acting = commands.add_parser(verb, help=about)
        acting.set_defaults(verb=verb)
        acting.add_argument("--project", help=which)
        acting.add_argument("--request-id", help=repeat)
        of_a_feature = verb in ("pause", "resume", "cancel", "extend")
        if "ITEM" in takes:
            acting.add_argument(
                "target",
                metavar="FEATURE" if of_a_feature else "ITEM",
                help="the feature, such as F1"
                if of_a_feature
                else "the item, by its handle in `relay inbox`",
            )
        if "TEXT" in takes:
            acting.add_argument(
                "text",
                metavar="CALLS" if verb == "extend" else "TEXT",
                help="how many more calls"
                if verb == "extend"
                else "your answer"
                if verb == "answer"
                else "the decision that replaces it",
            )
        if "--reason" in takes or "--reason?" in takes:
            acting.add_argument(
                "--reason", required="--reason" in takes, help="why, in words, kept on record"
            )
    challenging = commands.add_parser(
        "challenge", help="challenge a claim of the theory, investigate it, or resolve it"
    )
    challenging.add_argument(
        "words", nargs="+", help="CLAIM; or investigate CHALLENGE; or resolve CHALLENGE"
    )
    challenging.add_argument("--because", help="why you challenge it")
    challenging.add_argument(
        "--cite", action="append", default=[], help="counterevidence, as PATH:FIRST-LAST"
    )
    challenging.add_argument("--investigate", dest="investigate_text", help="what to look into")
    challenging.add_argument("--settled-by", help="what would settle it")
    challenging.add_argument(
        "--provider", choices=("codex", "claude"), help="the counterpart that investigates it"
    )
    challenging.add_argument("--run", help="a run's claim, instead of the accepted theory's")
    challenging.add_argument(
        "--version", dest="theory_version", type=int,
        help="the claim as a theory version shows it, as a dashboard page selected it",
    )  # fmt: skip
    for kind in ("uphold", "dismiss", "acknowledge"):
        challenging.add_argument(f"--{kind}", action="store_true", help=f"for resolve: {kind} it")
    challenging.add_argument("--text", dest="answer_text", help="for resolve: why")
    challenging.add_argument("--project", help=which)
    challenging.add_argument("--request-id", help=repeat)
    challenging.add_argument("--json", action="store_true", help="the same facts, as JSON")
    listing = commands.add_parser("challenges", help="the Product Owner's challenges")
    listing.add_argument("--open", action="store_true", help="only those still open")
    listing.add_argument("--project", help=which)
    listing.add_argument("--json", action="store_true", help="the same facts, as JSON")
    costing = commands.add_parser("costs", help="what calls have used, as known now")
    costing.add_argument("feature", nargs="?", help="one feature's (default: the project's)")
    costing.add_argument(
        "--story", metavar="STORY", help="one story's, with its feature's own work apart"
    )
    costing.add_argument(
        "--summary", action="store_true", help="beside it, a completed feature's summary"
    )
    costing.add_argument("--project", help=which)
    costing.add_argument("--json", action="store_true", help="the same facts, as JSON")
    watcher = commands.add_parser("watch", help="watch the agents at work (reads; never writes)")
    views = watcher.add_mutually_exclusive_group()
    views.add_argument("--events", action="store_true", help="the ledger as it grows")
    views.add_argument("--tokens", action="store_true", help="what calls have used")
    watcher.add_argument("--feature", help="with --tokens: one feature's account")
    watcher.add_argument("--once", action="store_true", help="show it once and leave")
    watcher.add_argument(
        "--every", type=float, default=watching.EVERY, help="seconds between readings"
    )
    watcher.add_argument("--project", help=which)
    watcher.add_argument("--json", action="store_true", help="the same facts, as JSON")
    preparing = commands.add_parser(
        "prepare", help="propose an action for the Product Owner to confirm (decides nothing)"
    )
    preparing.add_argument(
        "verb",
        choices=[each for each in deciding.VERBS if each != "start"],
        help="the action, as its own command is named",
    )
    preparing.add_argument(
        "target", metavar="ITEM", help="what it acts on, as its command takes it"
    )
    preparing.add_argument(
        "text", metavar="TEXT", nargs="?", help="the text its command takes, if it takes one"
    )
    preparing.add_argument("--reason", help="the reason the action itself carries")
    preparing.add_argument("--why", required=True, help="why this is proposed")
    preparing.add_argument("--project", help=which)
    confirming = commands.add_parser("confirm", help="take a prepared action, with the passphrase")
    confirming.add_argument("code", help="the code `relay prepare` or a session gave")
    confirming.add_argument("--project", help=which)
    talking = commands.add_parser(
        "session", help="talk to Relay: a conversation that reads and prepares, and decides nothing"
    )
    talking.add_argument("--project")
    talking.add_argument("--model", help="the model for this session, instead of the profile's")
    talking.add_argument(
        "--behaviour", help="a behaviour of the theory to start from, by its identity"
    )
    talking.add_argument("--version", type=int, help="with --behaviour: the theory version")
    explaining = commands.add_parser(
        "explain", help="ask how something in the project works, answered from its theory"
    )
    explaining.add_argument("question", nargs="?", help="what you want explained")
    explaining.add_argument(
        "--scope", action="append", default=[], help="a component to read (repeatable)"
    )
    explaining.add_argument("--history", action="store_true", help="the explanations so far")
    explaining.add_argument("--show", metavar="EXPLANATION", help="one explanation, as kept")
    explaining.add_argument("--project", help=which)
    explaining.add_argument("--json", action="store_true", help="the same facts, as JSON")
    # Started by a session's own calls, not by a person: it speaks a protocol.
    serving = commands.add_parser(
        "session-server", help="internal: the tools of a session, started by `relay session`"
    )
    serving.add_argument("--project", required=True, help="the session's project")
    serving.add_argument("--conversation", required=True, help="the session's conversation")
    feature = commands.add_parser("feature", help="a feature")
    of_feature = feature.add_subparsers(dest="doing", required=True)
    starting = of_feature.add_parser("start", help="start a feature from a stated problem")
    starting.set_defaults(verb="start")
    starting.add_argument(
        "text", metavar="PROBLEM", nargs="?", help="the problem, in your own words"
    )
    starting.add_argument(
        "--analysis",
        type=int,
        metavar="VERSION",
        help="start from this version of the Interpreter's analysis, instead of a stated problem",
    )
    starting.add_argument("--project", help=which)
    starting.add_argument("--request-id", help=repeat)
    ingesting.add_parser(commands, which)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    given = list(sys.argv[1:] if argv is None else argv)
    # `relay ingest verify propose ... -- PROGRAM ARGUMENT...`: what follows `--` is the
    # command proposed, word for word, and is read by nothing here: an argument of the
    # project's command that looks like an option of Relay's is not one (I-5).
    proposed: list[str] | None = None
    if given[:3] == ["ingest", "verify", "propose"] and "--" in given:
        cut = given.index("--")
        given, proposed = given[:cut], given[cut + 1 :]
    try:
        asked = parser.parse_args(given)
        if proposed is not None:
            asked.words = [*asked.words, *proposed]
    except SystemExit as wrong:
        # An invocation that cannot be read is answered in the form that was asked for
        # (I-1-B1.8).
        if given[:1] == ["ingest"] and "--json" in given and wrong.code:
            status = {"schema": ingesting.SCHEMA, "status": "refused", "exit": 2,
                      "message": "the command could not be read: see `relay ingest --help`"}  # fmt: skip
            print(json.dumps(status, indent=2))
            return 2
        raise
    try:
        if asked.command == "ingest" and (
            asked.words[:1] in (["allow"], ["disallow"], ["limit"], ["release"])
            or asked.words[:2] in (["verify", "allow"], ["verify", "disallow"])
            or asked.words[:1] == ["answer"]
        ):
            # The Product Owner's decisions about ingestion: shown, confirmed with the
            # passphrase, and answered with a receipt, as every decision is (D-34).
            try:
                decided = ingesting.as_a_decision(asked)
            except ValueError as wrong:
                print(f"relay: {wrong}", file=sys.stderr)
                return 2
            asked.verb, asked.target, asked.text, asked.reason = "ingest", "", decided, None
            return asyncio.run(_decide(asked, given))
        if asked.command == "ingest":
            try:
                return asyncio.run(ingesting.run(asked, _opened))
            except NotConfigured as missing:
                if asked.json:
                    status = {"schema": ingesting.SCHEMA, "status": "refused", "exit": 2,
                              "message": str(missing)}  # fmt: skip
                    print(json.dumps(status, indent=2))
                    return 2
                raise
        if asked.command == "up":
            return asyncio.run(_up(asked.every))
        if asked.command == "init":
            return asyncio.run(_init(asked, given))
        if asked.command == "passphrase":
            return asyncio.run(_passphrase(asked, given))
        if asked.command == "policy":
            return asyncio.run(_policy(asked, given))
        if asked.command == "logs" and asked.doing in ("on", "off"):
            asked.text = (
                "off" if asked.doing == "off" else f"on|{asked.level}|{asked.minutes.strip()}"
            )
            return asyncio.run(_decide(asked, given))
        if asked.command == "logs":
            return asyncio.run(_logs(asked))
        if asked.command == "dashboard":
            return asyncio.run(_dashboard(asked))
        if asked.command == "autonomy" and asked.doing == "show":
            return asyncio.run(_autonomy(asked))
        if asked.command == "autonomy":
            asked.text = (
                "off"
                if asked.doing == "off"
                else "on|"
                + "|".join(
                    "none" if each is None else each.strip()
                    for each in (
                        asked.stories, asked.hours, asked.cost, asked.retries, asked.findings
                    )
                )
            )  # fmt: skip
            return asyncio.run(_decide(asked, given))
        if asked.command == "budget" and asked.doing == "show":
            return asyncio.run(_budgets(asked))
        if asked.command == "budget":
            # A limit that is not named stays as it is; `none` takes one away (S6-S1-1.4).
            asked.text = "|".join(
                "keep" if each is None else each.strip()
                for each in (asked.calls, asked.cost, asked.tokens)
            )
        if asked.command == "budget" and asked.doing == "raise":
            return asyncio.run(_decide(asked, given))
        if asked.command == "budget":
            # A scope has a type as well as a name: a feature and a story may share one
            # (S6-2.7).
            asked.target = (
                "project"
                if asked.whole_project
                else f"feature:{asked.feature}"
                if asked.feature
                else f"story:{asked.story}"
            )
            return asyncio.run(_decide(asked, given))
        if asked.command == "counterpart" and asked.doing == "extend":
            # The contract's name for `relay extend` (S4-3.6, S4-S3B-1.13).
            return asyncio.run(_decide(asked, given))
        if asked.command == "counterpart":
            return asyncio.run(_counterpart(asked, given))
        if asked.command == "requests":
            return _requests()
        if asked.command == "doctor":
            return asyncio.run(_doctor(asked, given))
        if asked.command in ("status", "inbox", "show", "roadmap", "ledger"):
            return asyncio.run(_read(asked))
        if asked.command == "challenge" and asked.words[0] != "investigate":
            # The Product Owner's: shown, confirmed with the passphrase, and answered with
            # a receipt, as every decision is (I-9, C-6).
            try:
                decided = ingesting.as_a_challenge(asked)
            except ValueError as wrong:
                print(f"relay: {wrong}", file=sys.stderr)
                return 2
            asked.verb, asked.target, asked.text, asked.reason = "ingest", "", decided, None
            return asyncio.run(_decide(asked, given))
        if asked.command in ("challenge", "challenges"):
            return asyncio.run(ingesting.challenging(asked, _opened))
        if asked.command == "costs":
            return asyncio.run(_costs(asked))
        if asked.command == "watch":
            return asyncio.run(_watch(asked))
        if asked.command == "prepare":
            return asyncio.run(_prepare(asked))
        if asked.command == "session":
            return asyncio.run(_session(asked))
        if asked.command == "explain":
            return asyncio.run(_explain(asked))
        if asked.command == "session-server":
            return asyncio.run(_session_server(asked))
        if asked.command == "confirm":
            return asyncio.run(_confirm(asked, given))
        if getattr(asked, "verb", None):
            return asyncio.run(_decide(asked, given))
        return asyncio.run(_worker(asked.role))
    except NotConfigured as missing:
        print(f"relay: {missing}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
