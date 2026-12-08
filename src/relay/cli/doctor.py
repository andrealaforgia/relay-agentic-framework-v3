"""`relay doctor`: what would stop Relay working here, each with what to do about it.

It reads, and changes nothing. With `--boundary` it also runs the boundary suite for the
bounds nobody has lately seen hold, which is paid for: it says so first, and each run is
a request on record (`boundary_runs`).
"""

from __future__ import annotations

import asyncio
import shlex
import shutil
import subprocess
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import redis.asyncio as redis

from relay.application import authority
from relay.application.boundaries import Boundaries
from relay.application.boundary_runs import Attempt, BoundaryRuns, RunRefused
from relay.application.dead_letters import DeadLetters
from relay.application.faults import Faults
from relay.application.invocations import CONTROL_PLANE
from relay.application.leadership import installation_of, lock_key
from relay.application.workers import DETECTION, is_alive
from relay.cli.terminal import visible
from relay.git.checkout import resolve_ref
from relay.persistence.database import Pool, schema_state
from relay.processes import EVERY
from relay.providers.boundary_suite import runtime_now
from relay.providers.claude import _ALWAYS_PASSED, ClaudeAdapter, resolved
from relay.providers.confinement import boundary_digest, confinement_for
from relay.providers.definitions import DEFAULT_DEFINITIONS, find_definition
from relay.runtime import ROLES, settings_of

NEEDED = ("workspaces", "mirrors", "image")
# How long the database is waited for before it is said not to answer.
DATABASE_WITHIN = 8.0


@dataclass(frozen=True)
class Finding:
    what: str
    ok: bool
    saw: str
    # What to do about it, if it is not as it should be.
    do: str = ""


async def _ingest_left(pool: Any) -> list[Finding]:
    """What ingestion left that a command, or the Product Owner, is owed: calls whose
    provider's end is not known, the replies written after their call was lost, refresh
    runs whose carry did not commit, and discoveries asked for and not done. Reported,
    each with what moves it, and nothing done (C-9)."""
    from relay.ingest.calls import HOST

    async with pool.connection() as connection:
        calls = await (
            await connection.execute(
                "SELECT c.call_id, c.project_id, c.state, c.process_host FROM ingest_calls c "
                "JOIN ingestion_runs r ON r.run_id = c.run_id WHERE r.abandoned_at IS NULL "
                "AND c.released_at IS NULL AND (c.state IN ('intended', 'returned') OR "
                "c.provider_ended_at IS NULL) ORDER BY c.project_id, c.started_at"
            )
        ).fetchall()
        late = await (
            await connection.execute(
                "SELECT c.call_id, c.project_id, count(*) AS n FROM ingest_call_late_results l "
                "JOIN ingest_calls c ON c.call_id = l.call_id "
                "GROUP BY c.call_id, c.project_id ORDER BY c.project_id, c.call_id"
            )
        ).fetchall()
        pinned = await (
            await connection.execute(
                "SELECT run_id, project_id FROM ingestion_runs WHERE refresh_state = 'pinned' "
                "AND abandoned_at IS NULL ORDER BY project_id, run_order"
            )
        ).fetchall()
        owed = await (
            await connection.execute(
                # A kept attempt a refresh plan asked for is the plan's to retry, and is
                # reported with it (I-10-B2.15). One made before I-10 whose end is
                # uncertain holds its operation bound until it is retried (I-10-B1.13).
                "SELECT o.run_id, o.project_id, o.key, o.state, o.attempt, o.selection, "
                "c.state = 'uncertain' AS stranded FROM ingest_operations o "
                "LEFT JOIN ingest_calls c ON c.call_id = o.attempt "
                "WHERE (o.state IN ('requested', 'owed', 'kept') OR (o.state = 'bound' "
                "AND c.state = 'uncertain' AND (c.provider_ended_at IS NOT NULL "
                "OR c.released_at IS NOT NULL))) AND NOT EXISTS (SELECT 1 FROM "
                # The plan's earlier attempts are its own too (I-10-B3.13).
                "ingest_refresh_operations p WHERE (p.call_id = o.attempt OR p.attempts @> "
                "jsonb_build_array(jsonb_build_object('call', o.attempt::text))) "
                "AND o.state = 'kept') "
                "ORDER BY o.project_id, o.made_at"
            )
        ).fetchall()
        # A refresh's plan, where it stopped: an operation that gave nothing, or one not
        # yet done, of a refresh run neither published nor abandoned (I-10-B1.14).
        planned = await (
            await connection.execute(
                "SELECT o.run_id, r.project_id, o.operation_id, o.kind, o.state "
                "FROM ingest_refresh_operations o JOIN ingestion_runs r ON r.run_id = o.run_id "
                "WHERE r.abandoned_at IS NULL AND o.plan_id = r.refresh_plan "
                "AND o.state IN ('planned', 'consumed_no_result') AND NOT EXISTS (SELECT 1 FROM "
                "ingest_refresh_operations p WHERE p.plan_id = o.plan_id AND p.kind = 'publish' "
                "AND p.state = 'done') ORDER BY r.project_id, o.run_id, o.position"
            )
        ).fetchall()

    def where(call: Mapping[str, Any]) -> str:
        host = call["process_host"]
        return "" if host in (None, HOST) else f", on {host}, which this host cannot look at"

    def standing(call: Mapping[str, Any]) -> str:
        if call["state"] == "returned":
            return "returned, its reply recorded and not yet applied"
        return f"{call['state']}, its provider's end not known{where(call)}"

    def retried(each: Mapping[str, Any]) -> str:
        # Everything that names the operation, so that the command acts on this row
        # (I-10-B1.14).
        stage = each["key"].split(":", 1)[0]
        scopes = "".join(f" --scope {shlex.quote(scope)}" for scope in each["selection"])
        return (
            f"relay ingest discover --run {each['run_id']} --stage {stage}{scopes} "
            f"--retry {each['attempt']} --project {each['project_id']}"
        )

    def moves(call: Mapping[str, Any]) -> str:
        # D-43: expiry says nothing of a provider on another host. Its own host looks
        # again; if that host is gone for good, only the Product Owner's word releases it.
        if call["state"] == "returned" or call["process_host"] in (None, HOST):
            return f"relay ingest discover --finish --project {call['project_id']}"
        return (
            f"on {call['process_host']}, relay ingest discover --finish --project "
            f"{call['project_id']}; if that host is gone for good, relay ingest release "
            f"{call['call_id']} --project {call['project_id']}, with the passphrase, records "
            "that you say its provider has ended (D-43)"
        )

    return [
        Finding(
            "ingest calls",
            not calls,
            "every call's provider is known to have ended, and every reply is applied"
            if not calls
            else "; ".join(
                f"call {each['call_id']} of {each['project_id']}: {standing(each)}"
                for each in calls
            ),
            "; ".join(moves(each) for each in calls),
        ),
        Finding(
            "late results",
            True,
            "none was written"
            if not late
            else "; ".join(
                f"call {each['call_id']} of {each['project_id']}: {each['n']} reply(s) written "
                "after the call was lost, kept and of no effect"
                for each in late
            ),
        ),
        Finding(
            "refresh runs",
            not pinned,
            "none is left pinned"
            if not pinned
            else "; ".join(
                f"run {each['run_id']} of {each['project_id']} is pinned and not carried"
                for each in pinned
            ),
            "; ".join(f"relay ingest refresh --resume {each['run_id']}" for each in pinned),
        ),
        Finding(
            "owed discovery",
            not owed,
            "nothing asked for is owed"
            if not owed
            else "; ".join(
                f"discovery {each['key']} of run {each['run_id']} ({each['project_id']}): "
                + (
                    "its attempt from before this version of Relay ended uncertain"
                    if each["state"] == "bound"
                    else each["state"]
                )
                for each in owed
            ),
            "; ".join(
                retried(each)
                if each["state"] in ("kept", "bound")
                else f"relay ingest resume {each['run_id']}"
                for each in owed
            ),
        ),
        Finding(
            "refresh plans",
            not planned,
            "no refresh is stopped with work owed"
            if not planned
            else "; ".join(
                f"{each['kind']} {each['operation_id']} of refresh run {each['run_id']} "
                f"({each['project_id']}): "
                + ("gave nothing usable" if each["state"] == "consumed_no_result" else "not done")
                for each in planned
            ),
            "; ".join(
                f"relay ingest refresh --resume {each['run_id']} --retry {each['operation_id']}"
                if each["state"] == "consumed_no_result"
                else f"relay ingest refresh --resume {each['run_id']}"
                for each in planned
            ),
        ),
    ]


def _runs(*command: str, within: float = 20.0) -> tuple[bool, str]:
    """Whether a command ran and succeeded, and the first line of what it said."""
    try:
        done = subprocess.run(
            list(command), capture_output=True, text=True, timeout=within, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as failed:
        return False, str(failed)
    said = (done.stdout or done.stderr).strip().splitlines()
    return done.returncode == 0, said[0] if said else ""


def boundaries_of(settings: Mapping[str, Any], runtime: Mapping[str, str]) -> dict[str, str]:
    """Each role's boundary on this runtime, by role. Two roles with the same bounds have
    the same one."""
    workspace = Path(settings["workspaces"]) / "run" / "tree"
    return {
        role: boundary_digest(
            confinement_for(
                role, workspace, withheld=[Path(settings["mirrors"])] if role == "builder" else []
            ),
            runtime,
        )
        for role in ROLES
    }


async def examine(pool: Pool, broker: redis.Redis) -> list[Finding]:
    """Look, and change nothing: not a migration, not a row."""
    try:
        pending, drifted = await asyncio.wait_for(schema_state(pool), DATABASE_WITHIN)
    except Exception as unreachable:  # noqa: BLE001 - whatever it is, it is the finding
        return [
            Finding(
                "the database",
                False,
                f"cannot be reached: {unreachable!r}"[:300],
                "start it (`docker compose up -d`) and check RELAY_DATABASE_URL",
            )
        ]
    if drifted:
        return [
            Finding(
                "the database",
                False,
                f"its schema was made by another build of Relay: {', '.join(drifted)} differ",
                "use the build that made it, or a database of this build's own",
            )
        ]
    if pending:
        return [
            Finding(
                "the database",
                False,
                "reached; it has never been set up for Relay"
                if len(pending) > 1 and pending[0].startswith("0001")
                else f"reached; its schema is behind this build by {', '.join(pending)}",
                "run `relay init` in the project's checkout (or `relay up`, which brings an "
                "installation's schema up to date)",
            )
        ]
    found = [Finding("the database", True, "reached, and its schema is current")]
    # Reported, and nothing more: what a verification's caller left is put right by
    # `relay ingest verify recover`, never by looking (I-5-R2.5).
    async with pool.connection() as connection:
        left = await (
            await connection.execute(
                "SELECT project_id, run_id, count(*) AS n, count(*) FILTER (WHERE cleanup_owed) "
                "AS owed FROM ingest_verifications WHERE state <> 'ended' OR cleanup_owed "
                "GROUP BY project_id, run_id ORDER BY project_id, run_id"
            )
        ).fetchall()
    # Each run that has something left, with the command that recovers that run: a
    # command that named only the project would recover its latest run (I-5-B2.7).
    found.append(
        Finding(
            "verification runs",
            not left,
            "none is unfinished"
            if not left
            else f"{sum(each['n'] for each in left)} not settled or with something left "
            f"behind, {sum(each['owed'] for each in left)} of them with cleanup owed, in "
            f"{len(left)} run(s)",
            "; ".join(
                f"relay ingest verify recover --project {each['project_id']} --run {each['run_id']}"
                for each in left
            ),
        )
    )
    # The Product Owner's challenges whose investigation is owed or under way: reported,
    # each with the command that moves it, and nothing done (I-9, C-6).
    from relay.ingest import challenges

    async with pool.connection() as connection:
        named = await (
            await connection.execute(
                "SELECT * FROM ingest_challenges WHERE state = 'open' AND provider IS NOT NULL "
                "ORDER BY project_id, made_at"
            )
        ).fetchall()
        waiting = [
            (dict(each), await challenges.investigation_of(connection, dict(each)))
            for each in named
        ]
    waiting = [(row, now) for row, now in waiting if now["state"] in ("owed", "bound")]
    found.append(
        Finding(
            "challenge investigations",
            not any(now["state"] == "owed" for _, now in waiting),
            "none is owed or under way"
            if not waiting
            else "; ".join(
                f"challenge {row['challenge_id']} of {row['project_id']}: {now['state']}"
                + (f" ({now['why']})" if now.get("why") else "")
                for row, now in waiting
            ),
            "; ".join(
                f"relay challenge investigate {row['challenge_id']} --project {row['project_id']}"
                if now["state"] == "owed" or "end is not known" not in str(now.get("why"))
                else f"relay ingest discover --finish --project {row['project_id']}"
                for row, now in waiting
            ),
        )
    )
    found.extend(await _ingest_left(pool))
    settings = await settings_of(pool)
    async with pool.connection() as connection:
        installation = await installation_of(connection)

    # Redis, and whether it is the one the control plane uses.
    async with pool.connection() as connection:
        row = await (await connection.execute("SELECT term FROM installation")).fetchone()
        term = int(row["term"]) if row else 0
        led = await (
            await connection.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
                "WHERE d.datname = current_database() AND l.locktype = 'advisory' AND l.granted "
                "AND l.objsubid = 2 AND l.classid = %s::bigint::oid AND l.objid = 1) AS led",
                (lock_key(installation),),
            )
        ).fetchone()
        workers = await (
            await connection.execute("SELECT worker_id, role FROM workers ORDER BY role")
        ).fetchall()
        alive = sorted(
            [str(each["role"]) for each in workers if await is_alive(connection, each["worker_id"])]
        )
        projects = await (
            await connection.execute("SELECT project_id, repository, trunk FROM projects")
        ).fetchall()
    try:
        marked = await broker.get(f"{installation}:control")
        if marked is None:
            found.append(
                Finding(
                    "Redis",
                    term == 0 or not (led and led["led"]),
                    "reached; the control plane has left no mark in it",
                    "if `relay up` is running, it was given another Redis than this: give "
                    "both the same RELAY_REDIS_URL",
                )
            )
        elif int(marked) < term:
            found.append(
                Finding(
                    "Redis",
                    False,
                    f"marked by the control plane of term {int(marked)}; the installation is "
                    f"at term {term}",
                    "the control plane now running uses another Redis: give this the same "
                    "RELAY_REDIS_URL",
                )
            )
        else:
            found.append(Finding("Redis", True, "reached, and it is the control plane's"))
    except (redis.RedisError, OSError) as unreachable:
        found.append(
            Finding(
                "Redis",
                False,
                f"cannot be reached: {unreachable}",
                "start it: `docker compose up -d`",
            )
        )

    # The processes.
    found.append(
        Finding(
            "the control plane",
            bool(led and led["led"]),
            "running" if led and led["led"] else "not running",
            "start it: `relay up`",
        )
    )
    for role in ROLES:
        found.append(
            Finding(
                f"a worker for the {role}",
                role in alive,
                f"{alive.count(role)} running" if role in alive else "none running",
                f"start one: `relay worker start --role {role}`",
            )
        )
    found += await counterpart_findings(pool, alive)
    found.append(await _dead_letters(pool))
    found += await _faults(pool)
    found += await _detection(pool)

    # What the installation has been told.
    missing = [name for name in NEEDED if not settings.get(name)]
    found.append(
        Finding(
            "the installation's settings",
            not missing,
            "set" if not missing else f"not set: {', '.join(missing)}",
            "run `relay init` in the project's checkout",
        )
    )
    found.append(
        Finding(
            "a project",
            bool(projects),
            ", ".join(f"{each['project_id']} ({each['trunk']})" for each in projects) or "none",
            "run `relay init` in the project's checkout",
        )
    )
    found.append(
        Finding(
            "the Product Owner's passphrase",
            await authority.is_set(pool),
            "set" if await authority.is_set(pool) else "not set",
            "run `relay init`",
        )
    )
    policy = await authority.policy_of(pool)
    found.append(
        Finding(
            "the operator's statement of remote policy",
            policy is not None,
            f"revision {policy.revision}, by {policy.stated_by}" if policy else "not made",
            'workers launch nothing without it: `relay policy state "<what applies to this host>"`',
        )
    )

    # What Relay runs.
    git_ok, git_saw = _runs("git", "--version")
    found.append(Finding("Git", git_ok, git_saw, "install Git"))
    docker_ok, docker_saw = _runs("docker", "version", "--format", "{{.Server.Version}}")
    found.append(
        Finding(
            "Docker",
            docker_ok,
            f"server {docker_saw}" if docker_ok else docker_saw or "not answering",
            "start Docker: the oracle observes every red, green and check in a container",
        )
    )
    if settings.get("image"):
        there, _ = _runs("docker", "image", "inspect", str(settings["image"]), "--format", "ok")
        found.append(
            Finding(
                "the oracle's image",
                there,
                str(settings["image"]) if there else f"{settings['image']} is not on this host",
                f"pull it: `docker pull {settings['image']}`",
            )
        )
    for project in projects:
        trunk = f"refs/heads/{project['trunk']}"
        try:
            # The lookup the workflow itself makes: the exact ref, and not whatever
            # else in the repository has a name that ends the same way.
            head = await resolve_ref(str(project["repository"]), trunk, timeout=20.0)
            there, saw = (
                head is not None,
                (f"branch {project['trunk']} is there" if head else f"there is no {trunk}"),
            )
        except Exception as unreachable:  # noqa: BLE001 - whatever it is, it is said
            there, saw = False, str(unreachable)[:200]
        found.append(
            Finding(
                f"the repository of {project['project_id']}",
                there,
                saw,
                "check the address, the branch, and that Git here has access to it",
            )
        )

    # The provider's CLI.
    binary = str(settings.get("cli", "claude"))
    if shutil.which(binary) is None and not Path(binary).is_file():
        found.append(
            Finding(
                "the Claude CLI",
                False,
                f"{binary} is not installed",
                "install Claude Code and sign in",
            )
        )
        return found
    try:
        capabilities = await ClaudeAdapter(binary).capabilities()
        lacking = [
            flag for flag in (*_ALWAYS_PASSED, "--max-budget-usd") if flag not in capabilities.flags
        ]
        found.append(
            Finding(
                "the Claude CLI",
                not lacking,
                f"{capabilities.version} at {resolved(binary)}"
                if not lacking
                else f"{capabilities.version} does not offer {', '.join(lacking)}",
                "update Claude Code: Relay asks for nothing it cannot be sure was asked for",
            )
        )
    except Exception as unusable:  # noqa: BLE001 - whatever it is, it is said
        found.append(
            Finding("the Claude CLI", False, str(unusable), "install Claude Code and sign in")
        )
        return found
    directories = [Path(each) for each in settings.get("definitions", [])]
    for role in ROLES:
        try:
            definition = find_definition(DEFAULT_DEFINITIONS[role], directories)
            found.append(Finding(f"the {role}'s definition", True, str(definition.path)))
        except LookupError:
            found.append(
                Finding(
                    f"the {role}'s definition",
                    False,
                    f"{DEFAULT_DEFINITIONS[role]}.md is in none of the places searched",
                    f"install it in one of: {', '.join(map(str, directories)) or '(none set)'}",
                )
            )

    # The bounds of a run, seen to hold on this runtime.
    if missing or policy is None:
        return found
    runtime = runtime_now(policy.statement, binary)
    boundaries = Boundaries(pool)
    for role, digest in boundaries_of(settings, runtime).items():
        async with pool.connection() as connection:
            last = await (
                await connection.execute(
                    "SELECT passed, observed_at, now() - observed_at AS age FROM boundary_passes "
                    "WHERE digest = %s ORDER BY observed_at DESC, pass_id DESC LIMIT 1",
                    (digest,),
                )
            ).fetchone()
        holds = await boundaries.holds(digest)
        if last is None:
            saw = "never seen to hold on this runtime"
        elif not last["passed"]:
            saw = f"did not hold when last tried, {_ago(last['age'])} ago"
        else:
            saw = f"held {_ago(last['age'])} ago" + ("" if holds else ", which is too long ago")
        found.append(
            Finding(
                f"the bounds of a {role}",
                holds,
                saw,
                "run the suite, which makes paid calls: `relay doctor --boundary`",
            )
        )
    return found


def _ago(age: Any) -> str:
    seconds = int(age.total_seconds())
    if seconds < 120:
        return f"{seconds} seconds"
    if seconds < 7200:
        return f"{seconds // 60} minutes"
    return f"{seconds // 3600} hours"


def report(found: list[Finding]) -> str:
    lines = []
    for each in found:
        # Made safe for a terminal here, where it is put in front of a person: the
        # finding itself, and so its JSON, keeps what was found (S5-S2B-2.9).
        lines.append(f"{'ok ' if each.ok else 'NOT'}  {visible(each.what)}: {visible(each.saw)}")
        if not each.ok and each.do:
            lines.append(f"       {visible(each.do)}")
    wrong = sum(1 for each in found if not each.ok)
    lines.append("")
    lines.append("nothing stands in the way" if not wrong else f"{wrong} to put right")
    return "\n".join(lines)


SUITE_MODEL = "claude-haiku-5-5"
A_RUN_COSTS_AT_MOST = "0.25"


async def owed_runs(
    pool: Pool, settings: Mapping[str, Any], runtime: Mapping[str, str]
) -> dict[str, str]:
    """The roles whose bounds nobody has lately seen hold on this runtime, with their
    boundary: one role for each boundary, since it is the bounds that are tried."""
    boundaries, owed, seen = Boundaries(pool), {}, set()
    for role, digest in boundaries_of(settings, runtime).items():
        if digest in seen or await boundaries.holds(digest):
            continue
        seen.add(digest)
        owed[role] = digest
    return owed


async def run_boundaries(
    pool: Pool,
    runs: BoundaryRuns,
    settings: Mapping[str, Any],
    runtime: Mapping[str, str],
    request_id: str,
    installation: str,
    retry: uuid.UUID | None = None,
    before_launching: Callable[[list[str]], None] | None = None,
) -> list[Attempt | RunRefused]:
    """Make the runs this request asks for. The request is put on record first, with the
    whole of what it asks to have tried, which may be nothing: every boundary with no
    fresh pass, or the one retry it names. Sent again, it asks for what it asked for
    then. `before_launching` is told which roles may still be bought a run, before any
    is: that is where the cost is said."""

    async def work_out() -> Mapping[str, str]:
        if retry is None:
            return await owed_runs(pool, settings, runtime)
        async with pool.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT role FROM boundary_runs WHERE attempt_id = %s", (retry,)
                )
            ).fetchone()
        if row is None:
            raise RunRefused(f"there is no attempt {retry} to retry")
        # The bounds as they are on the runtime about to be exercised, not as they were
        # when the attempt was made: that is what the run will be a run of.
        role = str(row["role"])
        return {role: boundaries_of(settings, runtime)[role]}

    try:
        asked = await runs.open_request(request_id, installation, retry, work_out)
    except RunRefused as refused:
        return [refused]
    buying = await runs.to_launch(request_id, asked)
    if buying and before_launching is not None:
        before_launching(buying)
    made: list[Attempt | RunRefused] = []
    today = boundaries_of(settings, runtime)
    for role, digest in asked.items():
        try:
            made.append(
                await runs.run(
                    request_id, role, digest, runtime, retry=retry, exercising=today.get(role)
                )
            )
        except RunRefused as refused:
            made.append(refused)
    return made


async def counterpart_findings(pool: Pool, alive: list[str]) -> list[Finding]:
    """What would stop the counterpart's review of roadmaps, where one is set: nothing if
    none is. What can be seen from here is this host's side of it: whether it has its own
    statement of policy and a fresh pass, as a counterpart host."""
    from relay.application.exchanges import policy_in
    from relay.providers.codex_suite import HostIdentityDamaged, host_identity
    from relay.runtime import COUNTERPART, state_directory

    async with pool.connection() as connection:
        review = await policy_in(connection)
    if review.disabled:
        return []
    found = [
        Finding(
            "a worker for the counterpart",
            COUNTERPART in alive,
            f"{alive.count(COUNTERPART)} running" if COUNTERPART in alive else "none running",
            "start one on a host with Codex: `relay worker start --role counterpart`"
            + ("; meanwhile a required review waits" if review.policy == "required" else ""),
        ),
        Finding(
            "the calls a review may make",
            review.calls > 0,
            f"{review.calls} each" if review.calls else "none set: no review is made (D-16)",
            "`relay counterpart set --calls N`",
        ),
        Finding(
            "the model the counterpart is asked for",
            bool(review.model),
            f"{review.provider} {review.model} at effort {review.effort}"
            if review.model
            else "none set",
            "`relay counterpart set --model <model>`",
        ),
    ]
    try:
        host = host_identity(state_directory())
    except (HostIdentityDamaged, OSError) as cannot:
        found.append(Finding("this host's identity", False, str(cannot), "see what it says"))
        return found
    statement = await authority.policy_of(pool, host)
    found.append(
        Finding(
            "this host's statement of remote policy, as a counterpart",
            statement is not None,
            f"revision {statement.revision}, by {statement.stated_by}" if statement else "not made",
            'only if this host is to serve as one: `relay policy state "<statement>" '
            "--counterpart-host`",
        )
    )
    # As admission asks it: of the runtime here now, the latest run of exactly that, fresh
    # and passed (S4-S3B-1.11). A later failure, another executable or another statement
    # is another answer.
    if statement is None:
        holds, saw = False, "no statement for this host, so no pass can be used here"
    else:
        from relay.providers.codex import CodexAdapter
        from relay.providers.codex_suite import codex_boundary_digest, codex_runtime_now

        settings = await settings_of(pool)
        runtime = await codex_runtime_now(
            CodexAdapter(str(settings.get("codex_cli", "codex"))),
            host,
            statement.statement,
            review.model,
            review.effort,
        )
        holds = await Boundaries(pool).holds(codex_boundary_digest(runtime))
        saw = (
            "held lately, on this host's runtime now"
            if holds
            else f"not shown to hold on this host's runtime now ({runtime.get('cli')})"
        )
    found.append(
        Finding(
            "the counterpart's bounds on this host",
            holds,
            saw,
            "only if this host is to serve as one: `relay doctor --boundary --counterpart "
            "--calls 1`, which makes a paid call",
        )
    )
    return found


async def _dead_letters(pool: Pool) -> Finding:
    """What the roles' streams could not carry in the last day. Each entry is kept with
    its fields as Redis held them, and what it announced is still owed: it is announced
    again. One that keeps coming back says, in the latest, why."""
    buried = await DeadLetters(pool).recent()
    if not buried:
        return Finding("dead letters", True, "none in the last day")
    latest = buried[0]
    return Finding(
        "dead letters",
        False,
        # Whatever an entry held is put in front of a person at a terminal: every
        # control character shown as what it is (S5-S1-1.7).
        visible(
            f"{len(buried)} in the last day; the latest, on {latest['stream']} for "
            f"{latest['project_id']}: {latest['why']} ({latest['fields']})"
        )[:400],
        "what each announced is still owed, and is announced again; if they keep coming, "
        "put right what the latest names (each is kept in the `dead_letters` table)",
    )


async def _faults(pool: Pool) -> list[Finding]:
    """What stopped a worker launching, per runtime, as each worker last found it: open,
    with when it was seen and last checked, whether that worker is still alive, and what
    puts it right; or cleared in the last day (S5-3.5). A worker that has gone holds no
    work, and its last observation is shown as history (S5-S2B-1.5). Names that came from
    elsewhere are made safe where they are shown, at the terminal (S5-S2B-1.11, 2.9)."""
    found = []
    for each in await Faults(pool).seen():
        what = f"the {each['role']} worker on {each['host']}, launching {each['executable']}"
        if each["cleared_at"] is not None:
            found.append(
                Finding(
                    what,
                    True,
                    f"could not launch ({each['kind']}) until "
                    f"{each['cleared_at']:%Y-%m-%d %H:%M:%S %Z}, cleared since",
                )
            )
            continue
        seen = (
            f"({each['kind']}): {each['why']}; seen "
            f"{each['observed_at']:%Y-%m-%d %H:%M:%S %Z}, last checked "
            f"{each['checked_at']:%Y-%m-%d %H:%M:%S %Z}"
        )
        found.append(
            Finding(what, False, f"cannot launch {seen}", each["remedy"])
            if each["alive"]
            # What is known is that its lock is not held, as the board says it.
            else Finding(
                what,
                True,
                f"could not launch {seen}; that worker's lock is not held: gone to Relay",
            )
        )
    return found


async def _detection(pool: Pool) -> list[Finding]:
    """How soon a worker cut off from the database would be noticed, as each live worker
    found it on the connection its lock is on (S5-2.8). A configured target and not a
    proven bound: it governs the direct TCP connection to the worker's peer. What then
    takes the worker's work back is the control plane's pass, on its own interval, said
    apart. Each value in force is held to the value asked for, and a live worker with
    nothing on record, one started by a build before this was kept, is unknown and said
    so (S5-S3-1.4)."""
    found = []
    async with pool.connection() as connection:
        workers = await (
            await connection.execute(
                "SELECT worker_id, role, host, detection FROM workers ORDER BY role, started_at"
            )
        ).fetchall()
        live = [each for each in workers if await is_alive(connection, each["worker_id"])]
    after = (
        f"After the server gives the connection up, the control plane's next pass takes its "
        f"work back: every {EVERY:.0f}s by default"
    )
    for each in live:
        what = f"how soon a lost {each['role']} worker on {each['host']} is noticed"
        seen = each["detection"]
        if seen is None:
            found.append(
                Finding(
                    what,
                    False,
                    "unknown: this worker was started before Relay recorded it",
                    # The control plane's own carrier is started by `relay up`, and by
                    # nothing else (S5-S3-2.6).
                    "restart the control plane: stop `relay up` and start it again"
                    if each["role"] == CONTROL_PLANE
                    else f"start the worker again: `relay worker start --role {each['role']}`",
                )
            )
            continue
        missed = {
            name: str(seen.get(name))
            for name, asked in DETECTION.items()
            if str(seen.get(name)) != asked
        }
        asked_for = (
            f"probed after {DETECTION['tcp_keepalives_idle']}s idle, every "
            f"{DETECTION['tcp_keepalives_interval']}s, given up after "
            f"{DETECTION['tcp_keepalives_count']} unanswered or "
            f"{DETECTION['tcp_user_timeout']}ms unacknowledged"
        )
        found.append(
            Finding(
                what,
                not missed,
                f"its lock's connection is {asked_for}: a target for a direct TCP connection, "
                f"not a proven bound. {after}"
                if not missed
                else f"the target ({asked_for}) is not what is in force on its lock's "
                f"connection: {', '.join(f'{name} is {value}' for name, value in missed.items())}"
                f". The server's own timeouts decide. {after}",
                "connect it to PostgreSQL over TCP, directly, on a platform that honours "
                "these settings, and start it again"
                + (" (it is `relay up`'s own)" if each["role"] == CONTROL_PLANE else ""),
            )
        )
    return found
