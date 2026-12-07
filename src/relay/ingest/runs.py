"""An ingestion run (slice I-1): of one checkout of one registered project (D-29). It
pins a snapshot, takes its inventory, records both whole in one transaction, and then
publishes what is recorded. Nothing here calls a provider, and nothing of the repository
is executed."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.git.checkout import canonical_repository
from relay.ingest import classify, git, inventory, projections
from relay.ingest.inventory import Limits
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event

# How many times a pin is begun again when `HEAD` moves while it is being taken (I-3.1).
PINS = 3
VERIFY = ("none", "safe", "approved")
COLLABORATION = ("auto", "claude", "claude,codex")
DEPTH = ("quick", "standard", "deep")


class Refused(Exception):
    """The command is not carried out, and nothing was written. `code` is its exit."""

    code = 2


class BoundaryRefused(Refused):
    code = 5


class Conflict(Refused):
    """The source, or the configuration, is not what the run is of."""

    code = 7


@dataclass(frozen=True)
class Asked:
    path: Path
    scopes: tuple[str, ...] = ()
    include_dirty: bool = False
    verify: str = "none"
    collaboration: str = "auto"
    depth: str = "standard"
    budget: str | None = None
    project: str | None = None
    at_this_commit: bool = False
    limits: Limits = field(default_factory=Limits)
    sensitive: tuple[str, ...] = inventory.SENSITIVE


@dataclass(frozen=True)
class Source:
    """A checkout, and whose it is."""

    root: Path
    project: str
    on_trunk: bool
    scopes: tuple[str, ...]
    # The branch the project was chosen by: a snapshot is pinned on that branch or not
    # at all (I-1-B1.5).
    branch: str | None = None
    # Which directory the root was when it was resolved (I-1-B1.6).
    identity: tuple[int, int] | None = None
    sensitive: tuple[str, ...] = inventory.SENSITIVE


@dataclass
class Outcome:
    run: str
    state: str
    notes: list[str]
    summary: dict[str, Any]


def _scope(root: Path, written: str) -> str:
    """A scope as a path from the checkout's root, which is what it is written from, or
    a glob. Never one that leaves the checkout."""
    if any(mark in written for mark in "*?["):
        if written.startswith("/") or ".." in written.split("/"):
            raise Refused(f"the scope {written!r} leaves the checkout")
        return written
    try:
        inside = (root / written).resolve().relative_to(root)
    except ValueError:
        raise Refused(f"the scope {written!r} is outside the checkout at {root}") from None
    return inside.as_posix()


async def source_of(pool: Pool, asked: Asked, environ_project: str | None = None) -> Source:
    """The checkout at the path given, and the one project it is of. The path decides:
    a project named another way must be that one, or the command is refused (I-1.1)."""
    if asked.verify not in VERIFY or asked.collaboration not in COLLABORATION:
        raise Refused("--verify or --collaboration was given a value it does not take")
    if asked.depth not in DEPTH:
        raise Refused(f"--depth takes one of {', '.join(DEPTH)}")
    if asked.verify != "none":
        raise Refused(
            f"--verify {asked.verify} is not built: this slice takes an inventory, and runs "
            "nothing. Use --verify none"
        )
    path = asked.path
    if not path.exists():
        raise Refused(f"{path} does not exist")
    try:
        root = await asyncio.to_thread(git.root_of, path.resolve())
        head = await asyncio.to_thread(git.head, root)
        addresses = await asyncio.to_thread(git.remotes, root)
    except git.NotARepository:
        raise Refused(f"{path} is not inside a Git checkout") from None
    except git.GitFailed as failed:
        raise Refused(f"{path}: Git could not say what is checked out there: {failed}") from None
    root = root.resolve()
    identity = inventory.identity_of(root)
    known = {str(root)}
    for address in addresses:
        if "://" not in address and ":" not in address.split("/", 1)[0]:
            address = str((root / address).resolve())
        known.add(address)
    canonical = set()
    for address in known:
        try:
            canonical.add(canonical_repository(address))
        except Exception:  # noqa: BLE001, S112 - an address that cannot be used matches nothing
            continue
    async with pool.connection() as connection:
        projects = await (
            await connection.execute(
                "SELECT project_id, repository, trunk FROM projects ORDER BY project_id"
            )
        ).fetchall()
    of_this = {row["project_id"]: row for row in projects if row["repository"] in canonical}
    if not of_this:
        raise Refused(
            f"the checkout at {root} is of no registered project. Register it first, with "
            "`relay init`, from inside it"
        )
    named, how = (
        (asked.project, "--project") if asked.project else (environ_project, "RELAY_PROJECT")
    )
    described = ", ".join(f"{each} (trunk {row['trunk']})" for each, row in of_this.items())
    if named and named not in of_this:
        raise Refused(
            f"{how} names {named!r}, and the checkout at {root} is not that project's: it is "
            f"of {described}. A run is of the checkout at the path given"
        )
    on_trunk = [each for each, row in of_this.items() if row["trunk"] == head.branch]
    where = f"branch {head.branch}" if head.branch else "no branch (a detached HEAD)"
    if named:
        if of_this[named]["trunk"] == head.branch:
            project, trunk = named, True
        elif asked.at_this_commit:
            project, trunk = named, False
        else:
            raise Refused(
                f"the checkout at {root} is on {where}, which is not the trunk of {named} "
                f"({of_this[named]['trunk']}). To take an inventory of this commit all the "
                f"same, for {named} and marked as not of its trunk, add --at-this-commit"
            )
    elif len(on_trunk) == 1:
        project, trunk = on_trunk[0], True
    else:
        raise Refused(
            f"the checkout at {root} is on {where}, which is the trunk of "
            f"{'no' if not on_trunk else 'more than one'} registered project. Of this "
            f"repository: {described}. Say which with --project P"
            + ("" if on_trunk else " --at-this-commit")
        )
    scopes = {_scope(root, each) for each in asked.scopes}
    resolved = path.resolve()
    if resolved != root:
        scopes.add(resolved.relative_to(root).as_posix())
    scopes.discard(".")
    try:
        rules = tuple(dict.fromkeys((*asked.sensitive, *inventory.project_rules(root))))
    except inventory.RulesUnusable as unusable:
        raise BoundaryRefused(str(unusable)) from None
    return Source(root, project, trunk, tuple(sorted(scopes)), head.branch, identity, rules)


def configuration_of(asked: Asked, source: Source) -> dict[str, Any]:
    return {
        "scopes": list(source.scopes),
        "include_dirty": asked.include_dirty,
        "verify": asked.verify,
        "collaboration": asked.collaboration,
        "depth": asked.depth,
        "budget": asked.budget,
        "limits": asdict(asked.limits),
        "sensitive": list(source.sensitive),
    }


def _hash(configuration: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()


def pin(asked: Asked, source: Source) -> tuple[git.Head, inventory.Taken]:
    """A snapshot as one observation: what `HEAD` names, the inventory of that commit
    with Git's status of the working tree, and `HEAD` again. If it moved, the status
    was not of that commit, and the pin is begun again (I-3.1)."""
    for _ in range(PINS):
        before = git.head(source.root)
        if before.branch != source.branch:
            raise Conflict(
                f"the checkout at {source.root} was on {source.branch or 'no branch'} when its "
                f"project was told, and is now on {before.branch or 'no branch'}: nothing was "
                "recorded"
            )
        try:
            taken = inventory.take(
                source.root,
                before.commit,
                scopes=source.scopes,
                limits=asked.limits,
                include_dirty=asked.include_dirty,
                sensitive=source.sensitive,
                identity=source.identity,
            )
        except inventory.Moved as moved:
            raise Conflict(f"{moved}: nothing was recorded") from None
        if git.head(source.root) == before:
            return before, taken
    raise Conflict(
        f"HEAD of {source.root} moved {PINS} times while its snapshot was being pinned: "
        "nothing was recorded. Run it again when the checkout is still"
    )


def summary_of(head: git.Head, taken: inventory.Taken, source: Source) -> dict[str, Any]:
    states: dict[str, int] = {}
    for row in taken.rows:
        states[row.state] = states.get(row.state, 0) + 1
    return {
        "project": source.project,
        "root": str(source.root),
        "commit": head.commit,
        "branch": head.branch,
        "of_the_projects_trunk": source.on_trunk,
        "scopes": list(source.scopes),
        "paths": len(taken.rows),
        "coverage": dict(sorted(states.items())),
        "working_tree_entries": len(taken.dirty),
        "not_listed": len(taken.gaps),
        "bytes_kept": sum(len(each) for each in taken.kept.values()),
        "provider_calls": 0,
        "commands_of_the_repository": 0,
        "readiness": "not assessed",
    }


async def _lock(connection: Connection, project: str) -> None:
    await connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"relay ingest of {project}",)
    )


async def _lock_kept(connection: Connection) -> None:
    """Kept bytes are shared between runs by their hash: keeping and forgetting take turns."""
    await connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('relay ingest kept bytes', 0))"
    )


async def record(
    pool: Pool, asked: Asked, source: Source, head: git.Head, taken: inventory.Taken,
    within: Callable[[Connection, uuid.UUID], Awaitable[None]] | None = None,
) -> str:  # fmt: skip
    """The run, its snapshot and its inventory, whole, in one transaction; with whatever
    `within` records of it in that transaction (I-8-B2.11)."""
    run = uuid.uuid7()
    configuration = configuration_of(asked, source)
    inventory_digest = inventory.digest_of(taken.rows)
    async with pool.connection() as connection, connection.transaction():
        await _lock(connection, source.project)
        await connection.execute(
            "INSERT INTO ingestion_runs (run_id, project_id, state, root, commit_hash, branch, "
            "tree, on_trunk, include_dirty, configuration, configuration_hash, "
            "classifier_version, inventory_digest, effort, generated_at, projection_format) VALUES "
            "(%s, %s, 'inventoried', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "date_trunc('second', clock_timestamp()), 2)",
            (
                run, source.project, str(source.root), head.commit, head.branch, head.tree,
                source.on_trunk, asked.include_dirty, Jsonb(configuration), _hash(configuration),
                classify.VERSION, inventory_digest,
                Jsonb({"directories_listed": taken.directories_listed, "bytes_read": taken.read}),
            ),
        )  # fmt: skip
        async with connection.cursor() as cursor:
            await cursor.executemany(
                "INSERT INTO ingest_inventory (run_id, path, version, state, reason, kind, "
                "language, decided_by, size, content, link_target) VALUES (%s, %s, %s, %s, %s, "
                "%s, %s, %s, %s, %s, %s)",
                [
                    (run, row.path, row.version, row.state, row.reason, row.kind, row.language,
                     row.decided_by, row.size, row.content, row.link_target)
                    for row in taken.rows
                ],
            )  # fmt: skip
            await cursor.executemany(
                "INSERT INTO ingest_dirty (run_id, path, change, how, head_oid, index_oid, "
                "working) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [
                    (run, each.path, each.change, each.how, each.head, each.index, each.working)
                    for each in taken.dirty
                ],
            )
            await cursor.executemany(
                "INSERT INTO ingest_gaps (run_id, position, directory, what, reason) "
                "VALUES (%s, %s, %s, %s, %s)",
                [
                    (run, position, each.directory, each.what, each.reason)
                    for position, each in enumerate(taken.gaps)
                ],
            )
            if taken.kept:
                await _lock_kept(connection)
            await cursor.executemany(
                "INSERT INTO ingest_kept (digest, bytes) VALUES (%s, %s) "
                "ON CONFLICT (digest) DO NOTHING",
                sorted(taken.kept.items()),
            )
            await cursor.executemany(
                "INSERT INTO ingest_kept_of (run_id, path, digest) VALUES (%s, %s, %s)",
                [(run, path, digest) for path, digest in sorted(taken.kept_by_path.items())],
            )
        about = {"run": str(run), "snapshot": str(run), "commit": head.commit}
        # Section 9's request: a run is recorded once, in this transaction (C-9).
        await append_event(
            connection, source.project, "ingest.requested", subject_id=str(run),
            payload={"run": str(run), "project": source.project, "scopes": list(asked.scopes),
                     "working_versions_included": asked.include_dirty},
        )  # fmt: skip
        await append_event(
            connection, source.project, "ingest.snapshot_pinned", subject_id=str(run),
            payload={**about, "branch": head.branch, "tree": head.tree,
                     "of_the_projects_trunk": source.on_trunk,
                     "working_versions_included": asked.include_dirty,
                     "working_tree_entries": len(taken.dirty), "files_kept": len(taken.kept_by_path)},
        )  # fmt: skip
        await append_event(
            connection, source.project, "ingest.inventory_completed", subject_id=str(run),
            payload={**about, "inventory_version": 1, "inventory_digest": inventory_digest,
                     "paths": len(taken.rows), "not_listed": len(taken.gaps)},
        )  # fmt: skip
        if within is not None:
            await within(connection, run)
    return str(run)


async def read(pool: Pool, run: str) -> dict[str, Any] | None:
    """A run as it is recorded, with its rows."""
    async with pool.connection() as connection:
        return await read_in(connection, run)


async def read_in(connection: Connection, run: str) -> dict[str, Any] | None:
    """`read`, on the caller's connection and in its transaction."""
    try:
        identity = uuid.UUID(run)
    except ValueError:
        return None
    row = await (
        await connection.execute("SELECT * FROM ingestion_runs WHERE run_id = %s", (identity,))
    ).fetchone()
    if row is None:
        return None
    found = dict(row)
    for name, table, order in (
        ("rows", "ingest_inventory", 'path COLLATE "C"'),
        ("dirty", "ingest_dirty", 'path COLLATE "C"'),
        ("gaps", "ingest_gaps", "position"),
    ):
        found[name] = await (
            await connection.execute(
                f"SELECT * FROM {table} WHERE run_id = %s ORDER BY {order}",
                (identity,),
            )
        ).fetchall()
    return found


async def latest_of(pool: Pool, project: str) -> str | None:
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT run_id FROM ingestion_runs WHERE project_id = %s "
                "ORDER BY run_order DESC LIMIT 1",
                (project,),
            )
        ).fetchone()
    return None if row is None else str(row["run_id"])


async def publish(
    pool: Pool, run: str, root: Path, identity: tuple[int, int] | None = None
) -> Outcome:
    """Publish what is recorded of a run: its own files, then its completion, then the
    project's manifest if this is its latest run. Each step looks at what is there
    first, so that doing it again after an interruption finishes it and repeats nothing
    (I-2.5, I-3.3)."""
    found = await read(pool, run)
    if found is None:
        raise Refused(f"there is no ingestion run {run}")
    # A run's files are under its identity as it is stored, however it was written on
    # the command line: one run, one directory (I-2-B3.5).
    run = str(found["run_id"])
    texts = projections.render(found)
    notes = []
    try:
        place = projections.Place(root, identity)
    except projections.Boundary as refused:
        raise BoundaryRefused(str(refused)) from None
    with place:
        try:
            mine = place.of_run(run)
        except projections.Boundary as refused:
            raise BoundaryRefused(str(refused)) from None
        for name in (projections.MANIFEST, projections.REPORT):
            left = projections.write_own(mine, name, texts[name])
            if left:
                notes.append(f".relay/ingest/runs/{run}/{left}")
        async with pool.connection() as connection, connection.transaction():
            done = await (
                await connection.execute(
                    "UPDATE ingestion_runs SET state = 'published', "
                    "published_at = clock_timestamp() WHERE run_id = %s AND state = 'inventoried' "
                    "RETURNING project_id",
                    (found["run_id"],),
                )
            ).fetchone()
            if done is not None:
                for name in (projections.MANIFEST, projections.REPORT):
                    await connection.execute(
                        "INSERT INTO ingest_projections (run_id, name, digest) VALUES (%s, %s, %s)",
                        (found["run_id"], name, projections.digest(texts[name])),
                    )
                await append_event(
                    connection, found["project_id"], "ingest.completed", subject_id=run,
                    payload={"run": run, "snapshot": run, "commit": found["commit_hash"],
                             "inventory_digest": found["inventory_digest"],
                             "readiness": "not assessed"},
                )  # fmt: skip
        note = await _advance_latest(pool, place.ingest, found, texts[projections.MANIFEST])
        if note:
            notes.append(note)
    return Outcome(run, "published", notes, {})


async def _advance_latest(
    pool: Pool, held: int, run: dict[str, Any], manifest: bytes
) -> str | None:
    """`.relay/ingest/manifest.yaml` is the manifest of the project's latest run: one
    file, under the project's lock, replaced only by a later run than the one it is of,
    and only while it is a manifest Relay published for this project. Which manifests
    those are is durable, so an advance interrupted after the file was written is
    known for Relay's own by whichever run comes next (I-1-B1.7)."""
    mine = projections.digest(manifest)
    async with pool.connection() as connection, connection.transaction():
        await _lock(connection, run["project_id"])
        recorded = await (
            await connection.execute(
                "SELECT run_id, run_order, digest FROM ingest_latest WHERE project_id = %s",
                (run["project_id"],),
            )
        ).fetchone()
        if recorded is not None and recorded["run_order"] > run["run_order"]:
            return None  # a later run is the latest; this one has its own files
        # The file there may be of a later run than the record says, if that run's
        # record of it was lost: the file is that run's, and stays (I-1-B2.6).
        there = projections.existing(held, projections.MANIFEST)
        if isinstance(there, bytes):
            of = await (
                await connection.execute(
                    "SELECT r.run_id, r.run_order FROM ingest_projections p "
                    "JOIN ingestion_runs r USING (run_id) WHERE r.project_id = %s "
                    "AND p.name = %s AND p.digest = %s",
                    (run["project_id"], projections.MANIFEST, projections.digest(there)),
                )
            ).fetchone()
            if of is not None and of["run_order"] > run["run_order"]:
                await connection.execute(
                    "INSERT INTO ingest_latest (project_id, run_id, run_order, digest) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT (project_id) DO UPDATE SET "
                    "run_id = EXCLUDED.run_id, run_order = EXCLUDED.run_order, "
                    "digest = EXCLUDED.digest",
                    (run["project_id"], of["run_id"], of["run_order"], projections.digest(there)),
                )
                return None
        published = await (
            await connection.execute(
                "SELECT p.digest FROM ingest_projections p JOIN ingestion_runs r USING (run_id) "
                "WHERE r.project_id = %s AND p.name = %s",
                (run["project_id"], projections.MANIFEST),
            )
        ).fetchall()
        left = projections.advance(
            held, projections.MANIFEST, manifest, {each["digest"] for each in published} | {mine}
        )
        if left:
            return (
                f".relay/ingest/{left}. This run's own manifest is at "
                f".relay/ingest/runs/{run['run_id']}/manifest.yaml"
            )
        await connection.execute(
            "INSERT INTO ingest_latest (project_id, run_id, run_order, digest) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (project_id) DO UPDATE SET "
            "run_id = EXCLUDED.run_id, run_order = EXCLUDED.run_order, digest = EXCLUDED.digest",
            (run["project_id"], run["run_id"], run["run_order"], mine),
        )
    return None


async def start(pool: Pool, asked: Asked, environ_project: str | None = None) -> Outcome:
    source = await source_of(pool, asked, environ_project)
    try:
        # Before anything is recorded: where the projections go must be inside the checkout.
        projections.Place(source.root, source.identity).close()
    except projections.Boundary as refused:
        raise BoundaryRefused(str(refused)) from None
    try:
        head, taken = await asyncio.to_thread(pin, asked, source)
    except git.GitFailed as failed:
        raise Refused(f"Git could not be asked about {source.root}: {failed}") from None
    run = await record(pool, asked, source, head, taken)
    outcome = await publish(pool, run, source.root, source.identity)
    outcome.summary = summary_of(head, taken, source)
    return outcome


async def plan(pool: Pool, asked: Asked, environ_project: str | None = None) -> dict[str, Any]:
    """What a run would pin and inventory. Nothing is written: no run, no event, no file."""
    source = await source_of(pool, asked, environ_project)
    try:
        head, taken = await asyncio.to_thread(pin, asked, source)
    except git.GitFailed as failed:
        raise Refused(f"Git could not be asked about {source.root}: {failed}") from None
    return {
        **summary_of(head, taken, source),
        "limits": asdict(asked.limits),
        "written": "nothing: no run, no event, no file",
    }


async def resume(pool: Pool, run: str, path: Path) -> Outcome:
    """Go on with a run from what it recorded. The checkout must be the run's project's
    and at the run's commit, and the classifier the one that classified it; otherwise
    nothing is written (I-2.1)."""
    found = await read(pool, run)
    if found is None:
        raise Refused(f"there is no ingestion run {run}")
    run = str(found["run_id"])
    try:
        root = (await asyncio.to_thread(git.root_of, path.resolve())).resolve()
        head = await asyncio.to_thread(git.head, root)
    except git.GitFailed as failed:
        raise Refused(f"{path}: Git could not say what is checked out there: {failed}") from None
    identity = inventory.identity_of(root)
    if str(root) != found["root"]:
        raise Conflict(
            f"run {run} is of the checkout at {found['root']}, and this is {root}: nothing "
            "was written"
        )
    if head.commit != found["commit_hash"]:
        raise Conflict(
            f"run {run} is of commit {found['commit_hash']}, and the checkout is now at "
            f"{head.commit}: nothing was written. `relay ingest report --run {run}` still "
            "gives that run's report; a new `relay ingest` pins the commit that is there now"
        )
    if head.branch != found["branch"]:
        # The same commit on another branch may be another project's trunk (I-1-B1.5).
        raise Conflict(
            f"run {run} is of {found['project_id']} on {found['branch'] or 'no branch'}, and "
            f"the checkout is now on {head.branch or 'no branch'}: nothing was written"
        )
    try:
        # The checkout must still be the run's project's: another registered repository
        # can be at the same path, on the same branch and commit (I-1-B2.7).
        here = await source_of(
            pool, Asked(root, project=found["project_id"], at_this_commit=not found["on_trunk"])
        )
    except Refused as refused:
        raise Conflict(
            f"run {run} cannot be resumed here: {refused}. Nothing was written"
        ) from None
    if here.on_trunk != found["on_trunk"]:
        raise Conflict(
            f"run {run} was {'of' if found['on_trunk'] else 'not of'} the trunk of "
            f"{found['project_id']}, and this checkout is otherwise: nothing was written"
        )
    if found["classifier_version"] != classify.VERSION:
        raise Conflict(
            f"run {run} was classified by version {found['classifier_version']} of the "
            f"classifier, and this is version {classify.VERSION}: nothing was written"
        )
    was = found["state"]
    outcome = await publish(pool, run, root, identity)
    from relay.ingest import claims

    left = await claims.publish(pool, run, root, identity)
    if left:
        outcome.notes.append(left)
    outcome.summary = {"was": was, "commit": found["commit_hash"], "project": found["project_id"]}
    return outcome


async def report(pool: Pool, run: str) -> str:
    """A run's report, from the store, wherever the checkout is now."""
    found = await read(pool, run)
    if found is None:
        raise Refused(f"there is no ingestion run {run}")
    return projections.render(found)[projections.REPORT].decode()


async def status(pool: Pool, run: str, trunk_head: str | None = None) -> dict[str, Any]:
    """How a run stands: its inventory, and what `status.read` says beyond it, in one
    snapshot (I-9, C-4). `trunk_head` is the remote's trunk as the caller observed it."""
    from relay.ingest import status as standing
    from relay.ingest.calls import spent_by

    found = await read(pool, run)
    if found is None:
        raise Refused(f"there is no ingestion run {run}")
    states: dict[str, int] = {}
    for row in found["rows"]:
        states[row["state"]] = states.get(row["state"], 0) + 1
    async with pool.connection() as connection, connection.transaction():
        await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        kept = await (
            await connection.execute(
                "SELECT count(*) AS n FROM ingest_kept_of WHERE run_id = %s", (found["run_id"],)
            )
        ).fetchone()
        assert kept is not None
        # By the rule the project's budget settles by: one account, said the same way.
        spent, unknown = await spent_by(connection, found["run_id"])
        ran = await (
            await connection.execute(
                "SELECT (SELECT count(*) FROM ingest_verify_proposals WHERE run_id = %s) AS "
                "proposed, count(*) AS executions, count(*) FILTER (WHERE state <> 'ended') "
                "AS unfinished, count(*) FILTER (WHERE ended_as = 'exited') AS ran_to_an_exit "
                "FROM ingest_verifications WHERE run_id = %s",
                (found["run_id"], found["run_id"]),
            )
        ).fetchone()
        assert ran is not None
        beyond = await standing.read(connection, found, trunk_head)
    verification = {
        "commands_proposed": ran["proposed"], "executions": ran["executions"],
        "ran_to_an_exit": ran["ran_to_an_exit"], "unfinished": ran["unfinished"],
        "observed_behaviours": 0,
    }  # fmt: skip
    return {
        "run": run,
        "project": found["project_id"],
        "state": found["state"],
        "commit": found["commit_hash"],
        "branch": found["branch"],
        "of_the_projects_trunk": found["on_trunk"],
        "paths": len(found["rows"]),
        "coverage": dict(sorted(states.items())),
        "working_tree_entries": len(found["dirty"]),
        "not_listed": len(found["gaps"]),
        "files_kept": kept["n"],
        "forgotten": found["forgotten_at"] is not None,
        # What the run may spend on calls to a model, and what it has.
        "calls_allowed": found["call_limit"],
        "calls_admitted": found["calls_admitted"],
        "cost_limit_usd": None if found["cost_limit_usd"] is None else str(found["cost_limit_usd"]),
        "spent_usd": str(spent),
        "calls_of_unknown_cost": unknown,
        # What has been run of the project's own commands, in the sandbox (I-5).
        "verification": verification,
        **{name: value for name, value in beyond.items() if name != "state"},
    }


async def abandon(pool: Pool, run: str, by: str) -> dict[str, Any]:
    """End a run that never had an accepted theory, for good: no call is admitted for it
    again, no reply applied and no theory of it accepted; its accounting, recovery and
    cleanup go on. Its one terminal end, and the one `ingest.failed` (I-10, C-9)."""
    try:
        identity = uuid.UUID(run)
    except ValueError:
        raise Refused(f"there is no ingestion run {run}") from None
    async with pool.connection() as connection, connection.transaction():
        whose = await (
            await connection.execute(
                "SELECT project_id FROM ingestion_runs WHERE run_id = %s", (identity,)
            )
        ).fetchone()
        if whose is None:
            raise Refused(f"there is no ingestion run {run}")
        await _lock(connection, whose["project_id"])
        row = await (
            await connection.execute(
                "SELECT abandoned_at FROM ingestion_runs WHERE run_id = %s FOR UPDATE", (identity,)
            )
        ).fetchone()
        assert row is not None
        if row["abandoned_at"] is not None:
            return {"run": run, "already": True, "abandoned_at": row["abandoned_at"].isoformat()}
        accepted = await (
            await connection.execute(
                "SELECT t.version FROM ingest_accepted_theory a JOIN ingest_theories t "
                "USING (theory_id) WHERE a.project_id = %s AND t.run_id = %s",
                (whose["project_id"], identity),
            )
        ).fetchone()
        if accepted is not None:
            raise Refused(
                f"run {run} made theory version {accepted['version']}, which is accepted: it "
                "is not abandoned. `relay ingest refresh` brings that theory up to date"
            )
        ended = await (
            await connection.execute(
                "UPDATE ingestion_runs SET abandoned_at = clock_timestamp(), abandoned_by = %s "
                "WHERE run_id = %s RETURNING abandoned_at",
                (by, identity),
            )
        ).fetchone()
        assert ended is not None
        await connection.execute(
            "UPDATE ingest_operations SET state = 'abandoned', why = 'its run was abandoned', "
            "updated_at = clock_timestamp() WHERE run_id = %s AND state <> 'done'",
            (identity,),
        )
        await append_event(
            connection, whose["project_id"], "ingest.failed", subject_id=str(identity),
            payload={"run": str(identity), "why": "abandoned", "by": by},
        )  # fmt: skip
    return {"run": run, "already": False, "abandoned_at": ended["abandoned_at"].isoformat()}


async def forget(pool: Pool, run: str) -> dict[str, Any]:
    """Remove the bytes one run kept. Bytes another run also kept stay for that run, and
    go when the last run that kept them is forgotten (I-3.4). The caller has already
    been shown to be the Product Owner."""
    try:
        identity = uuid.UUID(run)
    except ValueError:
        raise Refused(f"there is no ingestion run {run}") from None
    async with pool.connection() as connection, connection.transaction():
        whose = await (
            await connection.execute(
                "SELECT project_id FROM ingestion_runs WHERE run_id = %s", (identity,)
            )
        ).fetchone()
        if whose is None:
            raise Refused(f"there is no ingestion run {run}")
        # The lock every change of what a run's claims show takes, and every writer of
        # their file: a forget is wholly before one of those or wholly after (I-2-B1.6).
        await _lock(connection, whose["project_id"])
        row = await (
            await connection.execute(
                "SELECT project_id, forgotten_at FROM ingestion_runs WHERE run_id = %s FOR UPDATE",
                (identity,),
            )
        ).fetchone()
        assert row is not None
        if row["forgotten_at"] is not None:
            return {"run": run, "files": 0, "contents_removed": 0, "already": True}
        await _lock_kept(connection)
        gone = await (
            await connection.execute(
                "DELETE FROM ingest_kept_of WHERE run_id = %s RETURNING digest", (identity,)
            )
        ).fetchall()
        removed = await (
            await connection.execute(
                "DELETE FROM ingest_kept k WHERE k.digest = ANY(%s) AND NOT EXISTS "
                "(SELECT 1 FROM ingest_kept_of o WHERE o.digest = k.digest) RETURNING k.digest",
                ([each["digest"] for each in gone],),
            )
        ).fetchall()
        await connection.execute(
            "UPDATE ingestion_runs SET forgotten_at = clock_timestamp() WHERE run_id = %s",
            (identity,),
        )
        from relay.ingest import claims

        # What the run's claims show has changed: their citations of working files can
        # no longer be checked again (I-2-R2.4).
        revision = await claims.forgotten(connection, identity)
        if revision is not None:
            await append_event(
                connection, row["project_id"], "ingest.claims_availability_changed",
                subject_id=run, payload={"run": run, "claims_revision": revision},
            )  # fmt: skip
        await append_event(
            connection, row["project_id"], "ingest.forgotten", subject_id=run,
            payload={"run": run, "files": len(gone), "contents_removed": len(removed)},
        )  # fmt: skip
    return {"run": run, "files": len(gone), "contents_removed": len(removed), "already": False}
