"""Ingest, slice I-5: a safe test baseline. Commands are proposed, granted, and run on the
local engine against an export of the run's commit. Nothing here calls a model, and every
execution is in a container with no network (D-20)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import runs, sandbox, verify
from relay.persistence.ledger import read_events
from tests.ingest_repository import run
from tests.integration.person import with_no_terminal
from tests.integration.test_ingest import count, register

BY = "operator:test"
SECRET = "zq-known-value-7d1c9e55b0aa"
PASSING = (
    "import unittest\nfrom calc import add\n\n\nclass Adds(unittest.TestCase):\n"
    "    def test_small(self):\n        self.assertEqual(add(1, 2), 3)\n\n"
    "    def test_nought(self):\n        self.assertEqual(add(0, 0), 0)\n"
)
FAILING = (
    "import unittest\n\n\nclass Broken(unittest.TestCase):\n"
    "    def test_it(self):\n        self.assertEqual(1, 2)\n\n"
    "    def test_other(self):\n        self.assertTrue(True)\n"
)
NEEDING = "import unittest\nimport a_package_nobody_installed\n"


def make(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    for directory in ("calc/tests", "broken/tests", "needs/tests", "deploy", "web"):
        (root / directory).mkdir(parents=True)
    (root / "calc" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "calc" / "tests" / "test_calc.py").write_text(PASSING)
    (root / "broken" / "tests" / "test_it.py").write_text(FAILING)
    (root / "needs" / "tests" / "test_needs.py").write_text(NEEDING)
    (root / "deploy" / "server.pem").write_text("-----BEGIN KEY-----\nnot a key\n")
    (root / "web" / "package.json").write_text(
        '{\n  "scripts": {\n    "test": "jest"\n  },\n  "devDependencies": {"jest": "1"}\n}\n'
    )
    (root / "notes.txt").write_text("top-level notes\n")
    (root / "tool.sh").write_text("#!/bin/sh\necho tool\n")
    (root / "tool.sh").chmod(0o755)
    os.symlink("calc/calc.py", root / "inside")
    os.symlink("/etc/passwd", root / "outside")
    run(tmp_path, "init", "-q", "-b", "main", str(root))
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "first")
    return root.resolve()


@pytest.fixture
async def shop(database: AsyncConnectionPool, tmp_path: Path) -> Path:
    root = make(tmp_path)
    await register(database, "shop", root)
    return root


class World:
    def __init__(
        self, database: AsyncConnectionPool, root: Path, identity: str, image: str, tmp_path: Path
    ) -> None:
        self.database, self.root, self.identity, self.image = database, root, identity, image
        self.workspaces = tmp_path / "workspaces"
        self.engine = sandbox.Engine()

    async def found(self) -> dict[str, Any]:
        found = await runs.read(self.database, self.identity)
        assert found is not None
        return found

    async def export(self) -> verify.Export:
        return await asyncio.to_thread(verify.export_of, await self.found())

    async def proposed(self, argv: list[str], directory: str = ".") -> dict[str, Any]:
        async with self.database.connection() as connection, connection.transaction():
            row, _ = await verify.propose_in(
                connection, await self.found(), await self.export(), argv, directory, BY
            )
        return row

    async def granted(
        self, proposal: dict[str, Any], *, timeout: int = 30, uses: int = 3
    ) -> dict[str, Any]:
        export = await self.export()
        async with self.database.connection() as connection, connection.transaction():
            return await verify.allow(
                connection, proposal, timeout=timeout, uses=uses, days=1,
                export_identity=export.identity, image=self.image, by="product-owner",
            )  # fmt: skip

    async def run(self, proposal: dict[str, Any], **more: Any) -> dict[str, Any]:
        return await sandbox.execute(
            self.database, self.engine, project="shop", proposal=str(proposal["proposal_id"]),
            workspaces=self.workspaces, image=self.image, **more,
        )  # fmt: skip

    async def containers(self) -> list[str]:
        """The containers of this world's executions that the engine still has."""
        async with self.database.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT timer_container, subject_container FROM ingest_verifications"
                )
            ).fetchall()
        mine = {name for each in rows for name in each.values()}
        said = subprocess.run(  # noqa: ASYNC221
            ["docker", "ps", "-a", "--format", "{{.Names}}", "--filter", "name=relay-verify"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return sorted(mine & set(said.stdout.split()))

    def exports(self) -> list[str]:
        at = self.workspaces / "ingest-verify"
        return sorted(each.name for each in at.iterdir()) if at.exists() else []


@pytest.fixture
async def world(
    database: AsyncConnectionPool,
    shop: Path,
    shell: dict[str, str],
    runner_image: str,
    tmp_path: Path,
) -> World:
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)
    return World(database, shop, made["run"], runner_image, tmp_path)


def tree_of(root: Path) -> dict[str, str]:
    return {
        each.relative_to(root).as_posix(): hashlib.sha256(each.read_bytes()).hexdigest()
        for each in sorted(root.rglob("*"))
        if each.is_file() and not each.is_symlink() and ".relay" not in each.parts
    }


async def test_what_is_proposed_and_what_a_command_would_be_given(world: World) -> None:
    """I-5.1, I-5.2: proposals come from committed manifests that are in the export; the
    export leaves out what is sensitive and what leads outside, and says so."""
    export = await world.export()
    assert "deploy/server.pem" not in export.paths() and "outside" not in export.paths()
    left = dict(export.left_out)
    assert left["deploy/server.pem"] == verify.SENSITIVE and left["outside"] == verify.LINK
    inside = next(each for each in export.files if each.path == "inside")
    assert inside.link_target == "calc/calc.py"
    assert next(each for each in export.files if each.path == "tool.sh").mode == "100755"
    found, notes = verify.detect(await world.found(), export)
    by_directory = {each["directory"]: each for each in found}
    assert by_directory["calc"]["argv"] == ["python", "-m", "unittest", "discover", "-s", "tests"]
    assert by_directory["calc"]["cited"]["path"] == "calc/tests/test_calc.py"
    assert by_directory["web"]["argv"] == ["npm", "test"] and by_directory["web"]["cited"][
        "lines"
    ] == [3, 3]
    assert "devDependencies" in by_directory["web"]["needs"]["recognised"][0]
    assert by_directory["web"]["needs"]["otherwise"] == "not known" and notes == []
    assert export.identity == (await world.export()).identity

    # A person's proposal: an argv, in a directory of the export; once.
    first = await world.proposed(["python", "-m", "unittest", "discover", "-s", "tests"], "calc")
    again = await world.proposed(["python", "-m", "unittest", "discover", "-s", "tests"], "calc/")
    assert (
        first["proposal_id"] == again["proposal_id"]
        and await count(world.database, "ingest_verify_proposals") == 1
    )
    for argv, directory in (
        ("python -m unittest", "."),
        ([], "."),
        (["x"], "../out"),
        (["x"], "nowhere"),
        (["x\x00"], "."),
    ):
        with pytest.raises(runs.Refused):
            await world.proposed(argv, directory)  # type: ignore[arg-type]
    text = verify.preview(await world.found(), first, export)
    assert "1 that matches the sensitive-file rules" in text and "deploy/server.pem" in text
    assert "it can print any of them" in text


async def test_a_dirty_manifest_and_a_sensitive_one_give_no_proposal(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-5.1, I-5-R2.2: detection reads the commit, by the export's own eligibility."""
    (shop / "calc" / "package.json").write_text(
        '{"scripts": {"test": "added and never committed"}}'
    )
    (shop / ".relay").mkdir(exist_ok=True)
    (shop / ".relay" / "sensitive-files").write_text("web/package.json\n")
    made = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--include-dirty"], shell, shop).out
    )
    found = await runs.read(database, made["run"])
    assert found is not None
    export = verify.export_of(found)
    proposals, notes = verify.detect(found, export)
    assert not any(each["argv"] == ["npm", "test"] for each in proposals)
    assert dict(export.left_out)["calc/package.json"] == verify.NOT_COMMITTED
    assert any("web/package.json is a manifest, and gave no proposal" in each for each in notes)
    capped = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--max-files", "2"], shell, shop).out
    )
    of_capped = await runs.read(database, capped["run"])
    assert of_capped is not None
    partial = verify.export_of(of_capped)
    assert partial.not_listed and "how many is not known" in verify.preview(
        of_capped, {"argv": ["x"], "directory": "."}, partial
    )


async def test_a_granted_command_runs_against_the_commit_and_the_record_says_how(
    world: World,
) -> None:
    """I-5.3 to I-5.8: a passing suite, a failing one, one that needs what is not there,
    and the first again. The checkout is untouched, and nothing is left behind."""
    before = tree_of(world.root)
    passing = await world.proposed(["python", "-m", "unittest", "discover", "-s", "tests"], "calc")
    failing = await world.proposed(
        ["python", "-m", "unittest", "discover", "-s", "tests"], "broken"
    )
    needing = await world.proposed(["python", "-m", "unittest", "discover", "-s", "tests"], "needs")
    with pytest.raises(sandbox.NotGranted):
        await world.run(passing)
    for each in (passing, failing, needing):
        await world.granted(each)

    first = await world.run(passing)
    assert (first["outcome"], first["exit_code"], first["launched"]) == ("passed", 0, True), first[
        "reason"
    ]
    assert first["runner_report"] == {
        "by": "unittest's own summary", "verdict": "OK",
        "counts": {"ran": 2, "failures": 0, "errors": 0, "skipped": 0, "expected_failures": 0,
                   "unexpected_successes": 0},
    }  # fmt: skip
    policy = first["enforced_policy"]
    assert (policy["network"], policy["read_only_root"], policy["user"]) == (
        "none",
        True,
        "65534:65534",
    )
    assert policy["mounts"] == [
        {"source": policy["mounts"][0]["source"], "at": "/subject", "writable": False}
    ]
    assert policy["working_directory"] == "/subject/calc" and policy["engine_log"] == "none"
    assert first["stderr"]["capture"] == "complete" and "Ran 2 tests" in first["stderr"]["text"]
    assert (
        first["stderr"]["sha256_of_bytes_received"] and first["tool_versions"] == "not established"
    )
    assert first["observed_behaviour"].startswith("none") and first["argv"] == passing["argv"]
    assert 0 < first["seconds_it_had"] < 30

    second = await world.run(failing)
    assert second["outcome"] == "tests failed, by the runner's report" and second["exit_code"] == 1
    assert second["runner_report"]["verdict"] == "FAILED"
    assert (
        second["runner_report"]["counts"]["ran"],
        second["runner_report"]["counts"]["failures"],
    ) == (2, 1)
    third = await world.run(needing)
    assert third["outcome"] == "tests failed, by the runner's report"
    assert third["runner_report"]["counts"]["errors"] == 1
    [sign] = third["signs_of_the_sandbox"]
    assert (
        sign["rule"].startswith("a module, package or program is not installed")
        and "a_package_nobody_installed" in sign["line"]
    )
    again = await world.run(passing)
    assert again["outcome"] == "passed" and again["execution"] != first["execution"]

    async with world.database.connection() as connection:
        listed = await verify.listing(connection, uuid.UUID(world.identity))
    of_passing = next(
        each for each in listed["commands"] if each["command"] == str(passing["proposal_id"])
    )
    assert of_passing["across_executions"] == "consistent" and of_passing["grant"]["used"] == 2
    assert of_passing["comparisons"] == [{
        "executions": [first["execution"], again["execution"]], "exits": "the same",
        "counts": "the same", "label": "consistent",
    }]  # fmt: skip
    assert tree_of(world.root) == before
    assert await world.containers() == [] and world.exports() == []
    events = [each.event_type for each in await read_events(world.database, "shop")]
    assert (
        events.count("ingest.verification.requested")
        == events.count("ingest.verification.completed")
        == 4
    )


async def test_a_command_that_needs_the_network_runs_without_it(world: World) -> None:
    """AC-04: the limitation is recorded from the engine's account of the container,
    whatever the command printed. Failure condition 7 (C-10): the network and the
    secrets are denied, by construction, and the attempt is not logged, since nothing
    trusted saw it (D-44)."""
    loud = await world.proposed(
        [
            "python",
            "-c",
            "import urllib.request; urllib.request.urlopen('http://example.com', timeout=5)",
        ]
    )
    quiet = await world.proposed(
        [
            "python",
            "-c",
            "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 80), 3)\nexcept OSError:\n    pass\n",
        ]
    )
    writing = await world.proposed(["python", "-c", "open('made-by-the-subject', 'w').write('x')"])
    # What a build script would look for: the database's address, a key in a home.
    pry = (
        "import os, pathlib, sys\n"
        "found = [k for k in os.environ if k.startswith('RELAY_') or 'TOKEN' in k or 'KEY' in k]\n"
        "found += [str(p) for p in (pathlib.Path.home() / '.ssh', pathlib.Path('/run/secrets')) "
        "if p.exists()]\n"
        "sys.exit(1 if found else 0)\n"
    )
    prying = await world.proposed(["python", "-c", pry])
    for each in (loud, quiet, writing, prying):
        await world.granted(each)
    said = await world.run(loud)
    assert (
        said["outcome"] == "failed, with signs of the sandbox"
        and said["enforced_policy"]["network"] == "none"
    )
    assert said["signs_of_the_sandbox"][0]["rule"].startswith("the network could not be reached")
    silent = await world.run(quiet)
    # It printed nothing and exited zero. That it had no network is still on record.
    assert (silent["outcome"], silent["signs_of_the_sandbox"]) == ("passed", [])
    assert silent["enforced_policy"]["network"] == "none"
    wrote = await world.run(writing)
    assert wrote["outcome"] == "failed, with signs of the sandbox"
    assert wrote["signs_of_the_sandbox"][0]["rule"].startswith("a write was refused")
    assert not (world.root / "made-by-the-subject").exists()
    # No secret is there to be read, and an attempt the engine denied is in no record.
    pried = await world.run(prying)
    assert (pried["outcome"], pried["signs_of_the_sandbox"]) == ("passed", [])


class Killed(BaseException):
    pass


def dying_at(point: str) -> Any:
    async def hold(reached: str) -> None:
        if reached == point:
            raise Killed

    return hold


def a_process_that_is_gone() -> sandbox.Owner:
    gone = subprocess.Popen(["true"])
    gone.wait()
    return sandbox.Owner(sandbox.HOST, gone.pid, "Thu Jan  1 00:00:00 1970")


async def test_the_time_limit_holds_whatever_the_command_does_and_whoever_is_alive(
    world: World,
) -> None:
    """I-5-R3.1, I-5-R3.2, I-5-R3.5: a command that attacks its timer and waits is ended
    with it; with the caller gone, the same; a caller held past the timer starts
    nothing; and an ordinary exit 124 is an exit."""
    stubborn = await world.proposed([
        "python", "-c",
        ("import os, signal, time\n"
        "for each in (signal.SIGKILL, signal.SIGTERM, signal.SIGSTOP):\n"
        "    try:\n        os.kill(1, each)\n    except OSError as refused:\n        print('refused', each, flush=True)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(600)\n"),
    ])  # fmt: skip
    ordinary = await world.proposed(["python", "-c", "raise SystemExit(124)"])
    await world.granted(stubborn, timeout=6, uses=5)
    await world.granted(ordinary)

    ended = await world.run(stubborn)
    assert (ended["outcome"], ended["ended"]) == ("stopped at its deadline", "its time ran out"), (
        ended
    )
    assert ended["exit_code"] is None and 4 < ended["seconds_it_had"] <= 6.5
    # Nothing is kept of a stream that did not end, though what was read is counted.
    assert ended["stdout"]["capture"] == "cut_off" and ended["stdout"]["text"] is None
    assert ended["stdout"]["bytes_received"] > 0 and ended["runner_report"] == "not established"

    plain = await world.run(ordinary)
    assert (plain["outcome"], plain["ended"], plain["exit_code"]) == ("failed", "exited", 124)

    # The caller dies once it has started the subject. Nothing of Relay's is left.
    gone = a_process_that_is_gone()
    started = asyncio.get_running_loop().time()

    class DiesAttached(sandbox.Engine):
        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            assert (await self.start(name)) is None
            raise Killed

    world.engine = DiesAttached()
    with pytest.raises(Killed):
        await world.run(stubborn, owner=gone)
    world.engine = sandbox.Engine()
    [subject] = [each for each in await world.containers() if "timer" not in each]
    while (await world.engine.inspect(subject) or {}).get("State", {}).get("Status") == "running":
        assert asyncio.get_running_loop().time() - started < 20, "the subject outlived its timer"
        await asyncio.sleep(0.5)
    # Recovery records what the engine holds, then removes it. Once.
    # While the engine cannot be asked, nothing is concluded of it and nothing is run.
    with pytest.raises(runs.Refused, match="could not be asked"):
        await sandbox.execute(
            world.database, NoRecovery(), project="shop", proposal=str(stubborn["proposal_id"]),
            workspaces=world.workspaces, image=world.image,
        )  # fmt: skip
    done = await sandbox.recover(world.database, world.engine, "shop")
    assert len(done["settled"]) == 1
    settled = await sandbox.shown(world.database, done["settled"][0])
    assert (settled["outcome"], settled["ended"]) == ("stopped at its deadline", "its time ran out")
    assert settled["stdout"]["capture"] == "none" and "its caller was gone" in settled["reason"]
    assert (await sandbox.recover(world.database, world.engine, "shop"))["settled"] == []
    assert await world.containers() == [] and world.exports() == []

    # A caller held after everything is created, until the timer has ended.
    async def held(point: str) -> None:
        if point == "timer_started":
            await asyncio.sleep(8)

    late = await world.run(stubborn, hold=held)
    assert (late["outcome"], late["launched"]) == ("did not start", False), late
    assert "its timer had ended" in late["reason"]
    events = [each.event_type for each in await read_events(world.database, "shop")]
    assert events.count("ingest.verification.completed") == 4
    assert await world.containers() == [] and world.exports() == []


class NoRecovery(sandbox.Engine):
    """An engine that cannot be asked: recovery concludes nothing from it."""

    async def identity(self) -> str | None:
        return None

    async def inspect(self, name: str) -> dict[str, Any] | None:
        raise sandbox.EngineUnreachable("not there")


async def test_nothing_starts_unless_the_engine_created_what_was_granted(world: World) -> None:
    """I-5-R2.1: network and root as required, and the mount writable. Zero starts."""
    command = await world.proposed(["python", "-c", "print('ran')"])
    await world.granted(command)
    starts: list[str] = []

    class Tampered(sandbox.Engine):
        async def inspect(self, name: str) -> dict[str, Any] | None:
            found = await super().inspect(name)
            if found is not None and "timer" not in name:
                for mount in found["Mounts"]:
                    mount["RW"] = True
                found["Config"]["User"] = "0:0"
            return found

        async def start(self, name: str) -> str | None:
            starts.append(name)
            return await super().start(name)

        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            starts.append(name)
            return await super().attach(name, wait)

    world.engine = Tampered()
    refused = await world.run(command)
    assert refused["outcome"] == "did not start" and starts == []
    assert "what is mounted" in refused["reason"] and "the user" in refused["reason"]
    assert await world.containers() == [] and world.exports() == []
    world.engine = sandbox.Engine()
    assert (await world.run(command))["outcome"] == "passed"
    # A grant is for a number of executions, and each admission takes one: the one
    # the inspection stopped was admitted, and took its own.
    once = await world.proposed(["python", "-c", "print('once')"])
    await world.granted(once, uses=1)
    assert (await world.run(once))["outcome"] == "passed"
    with pytest.raises(sandbox.NotGranted, match="they are used"):
        await world.run(once)
    async with world.database.connection() as connection:
        of_command = await verify.grant_of(connection, command["proposal_id"])
    assert of_command is not None and of_command["used"] == 2


async def test_a_grant_is_checked_again_at_admission_and_staging_has_an_owner(world: World) -> None:
    """I-5-R2.3, I-5-R3.3: withdrawal after staging; death during staging; an owner that
    can still act; another host."""
    command = await world.proposed(["python", "-c", "print('ran')"])
    await world.granted(command, uses=2)

    async def withdrawn(point: str) -> None:
        if point == "staged":
            async with world.database.connection() as connection, connection.transaction():
                assert await verify.disallow(connection, command, "product-owner") is not None

    refused = await world.run(command, hold=withdrawn)
    assert refused["outcome"] == "did not start" and "withdrawn" in refused["reason"]
    assert await world.containers() == [] and world.exports() == []
    async with world.database.connection() as connection:
        grant = await verify.grant_of(connection, command["proposal_id"])
    assert grant is not None and grant["used"] == 0 and not grant["in_force"]
    events = [each.event_type for each in await read_events(world.database, "shop")]
    assert "ingest.verification.requested" not in events

    # And one that ran out while it was being staged: the same revision, no longer in
    # force by the database's clock.
    await world.granted(command, uses=2)

    async def expired(point: str) -> None:
        if point == "staged":
            async with world.database.connection() as connection:
                await connection.execute(
                    "UPDATE ingest_verify_grants SET until = clock_timestamp() - interval '1 second' "
                    "WHERE standing = 'in_force'"
                )

    late = await world.run(command, hold=expired)
    assert late["outcome"] == "did not start" and "ran out" in late["reason"]
    assert await world.containers() == [] and world.exports() == []
    await world.granted(command, uses=2)
    # Its caller is alive, with no session: recovery leaves it alone, and nothing new
    # is reserved for the run.
    with pytest.raises(Killed):
        await world.run(command, hold=dying_at("staging"))
    assert len(world.exports()) == 1
    left = await sandbox.recover(world.database, world.engine, "shop")
    assert (left["settled"], len(left["live"])) == ([], 1)
    with pytest.raises(sandbox.Unfinished):
        await world.run(command)
    async with world.database.connection() as connection:
        # As if it had been reserved on another host: nothing is concluded from here.
        await connection.execute(
            "UPDATE ingest_verifications SET owner_host = 'another-host' WHERE state <> 'ended'"
        )
    elsewhere = await sandbox.recover(world.database, world.engine, "shop")
    assert (elsewhere["settled"], len(elsewhere["owed"])) == ([], 1) and len(world.exports()) == 1
    gone = a_process_that_is_gone()
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_verifications SET owner_host = %s, owner_pid = %s, owner_started = %s WHERE state <> 'ended'",
            (gone.host, gone.pid, gone.started),
        )
    # The engine cannot be asked: still nothing concluded.
    assert len((await sandbox.recover(world.database, NoRecovery(), "shop"))["owed"]) == 1
    settled = await sandbox.recover(world.database, world.engine, "shop")
    assert len(settled["settled"]) == 1
    said = await sandbox.shown(world.database, settled["settled"][0])
    assert said["outcome"] == "did not start" and world.exports() == []
    async with world.database.connection() as connection:
        grant = await verify.grant_of(connection, command["proposal_id"])
    assert grant is not None and grant["used"] == 0
    assert (await world.run(command))["outcome"] == "passed"


def test_what_is_kept_of_a_stream_and_what_two_executions_are_called() -> None:
    """I-5-R2.6, I-5-R2.7, I-5-R3.4, I-5-R3.6."""
    secrets = (SECRET,)

    def stream(data: bytes, total: int | None = None) -> sandbox.Stream:
        return sandbox.Stream(data[: sandbox.HELD], total or len(data), "d", True)

    # A hundred bytes in, halfway through a known value, and the stream did not end.
    cut = sandbox.kept_of(stream(b"x" * 90 + SECRET[:10].encode()), "interrupted", secrets)
    assert (
        cut["text"] is None and cut["bytes_received"] == 100 and "did not end" in cut["text_note"]
    )
    assert sandbox.kept_of(stream(b"ok\n"), "cut_off", secrets)["text"] is None
    # The whole of what is held is redacted before anything is cut: at the head's end,
    # at the tail's start, and nowhere is part of the value kept.
    line = b"a line of ordinary output\n"
    for before in (sandbox.KEPT_HEAD - 5, sandbox.KEPT_HEAD + sandbox.KEPT_TAIL + 1000):
        filler = line * (before // len(line))
        whole = filler + SECRET.encode() + b"\n" + line * 12000
        kept = sandbox.kept_of(stream(whole), "complete", secrets)
        assert (
            SECRET not in kept["text"]
            and SECRET[:8] not in kept["text"]
            and SECRET[-8:] not in kept["text"]
        )
    long = line * 9000 + SECRET.encode() + b"\n" + line * 200000
    truncated = sandbox.kept_of(stream(long), "truncated", secrets)
    assert truncated["bytes_received"] == len(long) and SECRET[:8] not in truncated["text"]
    assert len(truncated["text"]) <= sandbox.KEPT_HEAD and truncated["text"].endswith("\n")
    whole = sandbox.kept_of(stream(b"Ran 0 tests in 0.000s\n\nOK\n"), "complete", secrets)
    report, _ = verify.interpret(None, whole)
    assert report is not None and (report["verdict"], report["counts"]["ran"]) == ("OK", 0)
    # A report is not taken from a stream that did not end: not established, not zero.
    assert verify.interpret(None, {**whole, "capture": "interrupted"})[0] is None
    pytest_said = sandbox.kept_of(
        stream(b"...\n===== 1 failed, 12 passed, 2 skipped in 0.31s =====\n"), "complete", ()
    )
    assert verify.interpret(pytest_said, None)[0] == {
        "by": "pytest's own summary", "counts": {"passed": 12, "failed": 1, "error": 0, "skipped": 2, "xfailed": 0,
                                               "xpassed": 0, "deselected": 0, "ran": 13},
        "verdict": "FAILED",
    }  # fmt: skip

    def shown(code: int, ran: int | None, **more: Any) -> dict[str, Any]:
        return {"execution": str(code) + str(ran), "proposal": "p", "export": "e", "image": "i",
                "timeout_seconds": 30, "ended": "exited", "exit_code": code,
                "enforced_policy": {"image": "sha"},
                "runner_report": "not established" if ran is None else {"counts": {"ran": ran}}, **more}  # fmt: skip

    assert verify.compared(shown(0, 0), shown(0, 12)) == {
        "executions": ["00", "012"], "exits": "the same", "counts": "differ", "label": "inconsistent",
    }  # fmt: skip
    mixed = verify.compared(shown(0, 3), shown(1, None))
    assert mixed is not None and (mixed["exits"], mixed["counts"], mixed["label"]) == (
        "differ",
        "could not be compared",
        "inconsistent",
    )
    unknown = verify.compared(shown(0, 3), shown(0, None))
    assert unknown is not None and unknown["label"] == "not comparable"
    assert verify.compared(shown(0, 3), shown(0, 3))["label"] == "consistent"  # type: ignore[index]
    # Another limit of time, or one stopped at its deadline, is not compared at all.
    assert verify.compared(shown(0, 3), shown(0, 3, timeout_seconds=5)) is None
    assert verify.compared(shown(0, 3), shown(0, 3, ended="its time ran out")) is None
    row = {"state": "ended", "ended_as": "exited", "cleanup_owed": False, "diagnostics": [],
           "facts": {"subject": {"exit_code": 0}}, "report": {"counts": {"ran": 0}},
           "stdout": {"capture": "complete"}, "stderr": {"capture": "complete"}}  # fmt: skip
    assert verify.label_of(row) == "passed, and ran no tests"
    assert (
        verify.label_of({**row, "stderr": {"capture": "interrupted"}, "report": None})
        == "passed, output incomplete"
    )


async def test_the_baseline_through_the_commands_on_the_real_engine(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, runner_image: str
) -> None:
    """I-5.8: propose, allow, run and show as an operator runs them, on the local
    engine with the pinned image. This test needs the engine: without it, it fails."""
    from relay.runtime import configure
    from tests.integration.person import at_a_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE

    root = make(tmp_path)
    run(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    run(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    await configure(database, image=runner_image)
    identity = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, root).out)["run"]
    before = tree_of(root)

    def relay(*words: str) -> Any:
        return with_no_terminal(["ingest", "verify", *words], shell, root)

    assert "No command is proposed" in relay().printed
    proposed = json.loads(relay("propose", "--json").out)["proposed"]
    by_directory = {each["directory"]: each["command"] for each in proposed}
    assert set(by_directory) == {"calc", "broken", "needs", "web"}
    assert all(each["new"] for each in proposed)
    assert not any(each["new"] for each in json.loads(relay("propose", "--json").out)["proposed"])
    calc, broken = by_directory["calc"], by_directory["broken"]
    listed = relay().printed
    assert "not granted" in listed and "what else it needs: not known" in listed

    # Nothing runs without the Product Owner's grant.
    ungranted = relay("run", calc, "--json")
    assert ungranted.code == 3 and "verify allow" in json.loads(ungranted.out)["message"]
    assert await count(database, "ingest_verifications") == 0
    allowing = at_a_terminal(
        ["ingest", "verify", "allow", calc, "--timeout", "30"], [PASSPHRASE], shell, root
    )
    assert allowing.code == 0, allowing.printed
    for said in ("It has no network", "deploy/server.pem", "by a timer it cannot reach",
                 "shares this machine's kernel", "it can print any of them"):  # fmt: skip
        assert said in " ".join(allowing.shown.split()), said
    assert at_a_terminal(["ingest", "verify", "allow", broken], [PASSPHRASE], shell, root).code == 0
    assert (
        with_no_terminal(["ingest", "verify", "allow", calc, "--calls", "3"], shell, root).code == 2
    )

    ran = relay("run", calc)
    assert ran.code == 0, ran.printed
    assert ": passed" in ran.printed and "network none, read-only root True" in ran.printed
    assert "the runner's report, by unittest's own summary: " in ran.printed
    assert "0 failures" in ran.printed and "2 ran" in ran.printed
    assert "Tool versions were not established. This makes no behaviour observed." in ran.printed
    failed = json.loads(relay("run", broken, "--json").out)
    assert (failed["exit"], failed["outcome"]) == (0, "tests failed, by the runner's report")
    assert failed["runner_report"]["counts"]["failures"] == 1
    again = json.loads(relay("run", calc, "--json").out)
    assert again["outcome"] == "passed"
    shown = json.loads(relay("show", again["execution"], "--json").out)
    assert shown["argv"] == ["python", "-m", "unittest", "discover", "-s", "tests"]
    assert (shown["directory"], shown["image"], shown["exit_code"]) == ("calc", runner_image, 0)
    assert shown["enforced_policy"]["network"] == "none" and len(shown["export"]) == 64
    assert (
        "Ran 2 tests" in shown["stderr"]["text"]
        and "OK" in relay("show", again["execution"]).printed
    )
    listed = relay().printed
    assert "across executions: consistent" in listed and "2 of 3 execution(s) used" in listed

    # A person's proposal, after `--`; and what a command would be given.
    mine = json.loads(
        relay("propose", "--in", "calc", "--json", "--", "python", "-c", "print(1)").out
    )
    assert "proposed" in mine, mine
    assert mine["proposed"][0]["argv"] == ["python", "-c", "print(1)"]
    export = json.loads(relay("export", "--json").out)
    assert {"path": "deploy/server.pem", "reason": verify.SENSITIVE} in export["left_out"]
    assert "calc/calc.py" in export["exported"] and "deploy/server.pem" not in export["exported"]

    # Withdrawn: nothing more is admitted.
    assert (
        at_a_terminal(["ingest", "verify", "disallow", calc], [PASSPHRASE], shell, root).code == 0
    )
    assert relay("run", calc).code == 3
    status = json.loads(with_no_terminal(["ingest", "status", "--json"], shell, root).out)
    assert status["verification"] == {
        "commands_proposed": 5, "executions": 3, "ran_to_an_exit": 3, "unfinished": 0,
        "observed_behaviours": 0,
    }  # fmt: skip
    assert relay("run").code == 2 and relay("show", "not-an-identity").code == 2
    assert relay("recover", "--json").code == 0 and relay("nonsense", "x").code == 2
    assert tree_of(root) == before
    assert identity in status["run"]
    doctor = with_no_terminal(["doctor"], shell, root).printed
    assert "verification runs: none is unfinished" in doctor


async def test_what_the_first_review_of_the_built_slice_found(
    world: World, shell: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """I-5-B1.1 to I-5-B1.6, on the engine."""
    database = world.database
    command = await world.proposed(
        ["python", "-c", "import sys; sys.stdout.buffer.write(b'a\\x00b\\xff\\n')"]
    )
    await world.granted(command, uses=9)

    # B1.6: bytes that are no text, and that PostgreSQL would not keep, still settle.
    binary = await world.run(command)
    assert binary["outcome"] == "passed" and "\x00" not in binary["stdout"]["text"]
    assert binary["stdout"]["bytes_received"] == 5

    # B1.2, B1.3: the end is recorded before anything is removed. A caller lost between
    # the two leaves the record whole and the cleanup owed, and recovery does it.
    with pytest.raises(Killed):
        await world.run(command, hold=dying_at("ended"))
    async with database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT * FROM ingest_verifications ORDER BY reserved_at DESC LIMIT 1"
            )
        ).fetchone()
    assert row is not None and (row["state"], row["ended_as"], row["cleanup_owed"]) == (
        "ended",
        "exited",
        True,
    )
    assert row["facts"]["subject"]["exit_code"] == 0 and len(await world.containers()) == 2
    # I-5-B2.7: with a later run of the project, doctor names the run that has the
    # debt, and the command it prints is the one that clears it.
    json.loads(with_no_terminal(["ingest", ".", "--json"], shell, world.root).out)
    doctor = with_no_terminal(["doctor"], shell, world.root).printed
    remedy = f"relay ingest verify recover --project shop --run {world.identity}"
    assert remedy in doctor and "1 of them with cleanup owed" in doctor
    assert with_no_terminal(["ingest", "verify", "recover"], shell, world.root).code == 0
    assert len(await world.containers()) == 2  # the latest run's: nothing of this one
    ran = with_no_terminal(remedy.split()[1:] + ["--json"], shell, world.root)
    done = json.loads(ran.out)
    assert ran.code == 0, ran.printed
    assert (
        "verification runs: none is unfinished"
        in with_no_terminal(["doctor"], shell, world.root).printed
    )
    assert done["cleaned"] == [str(row["execution_id"])] and done["settled"] == []
    assert await world.containers() == [] and world.exports() == []
    assert (await sandbox.recover(database, world.engine, "shop"))["cleaned"] == []
    events = [
        each
        for each in await read_events(database, "shop")
        if each.event_type == "ingest.verification.completed"
    ]
    assert [each.subject_id for each in events].count(str(row["execution_id"])) == 1

    # The engine cannot be asked once the subject has been started: how it ended is not
    # known, and it is not said never to have been launched.
    class LostAfterStart(sandbox.Engine):
        lost = False

        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            found = await super().attach(name, wait)
            self.lost = True
            return found

        async def inspect(self, name: str) -> dict[str, Any] | None:
            if self.lost:
                raise sandbox.EngineUnreachable("gone")
            return await super().inspect(name)

        async def remove(self, name: str) -> bool:
            return False if self.lost else await super().remove(name)

    world.engine = LostAfterStart()
    unsettled = await world.run(command)
    # I-5-B2.1: nothing is concluded while the engine cannot be asked. What was read is
    # kept with the row, and the row is not ended.
    assert unsettled["state"] == "started" and unsettled["outcome"].startswith("not settled")
    assert unsettled["cleanup_owed"] is True and "could not be asked" in unsettled["reason"]
    assert (await sandbox.recover(database, world.engine, "shop"))["settled"] == []

    # The engine answers again, and says more than it should: recovery settles the
    # original exit, with what its caller read, and keeps no free text of the engine's
    # (I-5-B2.2).
    class Talkative(sandbox.Engine):
        async def inspect(self, name: str) -> dict[str, Any] | None:
            found = await super().inspect(name)
            if found is not None and "timer" not in name:
                found["State"]["Error"] = f"the daemon mentions {SECRET}"
            return found

    recovered = await sandbox.recover(database, Talkative(), "shop")
    assert recovered["settled"] == [unsettled["execution"]]
    settled = await sandbox.shown(database, unsettled["execution"])
    assert (settled["outcome"], settled["ended"], settled["exit_code"]) == ("passed", "exited", 0)
    assert settled["stdout"]["capture"] == "complete" and settled["stdout"]["bytes_received"] == 5
    assert (
        SECRET not in json.dumps(settled)
        and "not kept on recovery" in settled["engine"]["subject"]["error"]
    )
    completions = [each.subject_id for each in await read_events(database, "shop")
                   if each.event_type == "ingest.verification.completed"]  # fmt: skip
    assert completions.count(unsettled["execution"]) == 1
    world.engine = sandbox.Engine()
    assert await world.containers() == [] and world.exports() == []

    # B1.6: what the engine says is not stored as it came.
    class Saying(sandbox.Engine):
        async def create_subject(self, *given: Any) -> str | None:
            return f"the daemon said {SECRET} and a NUL \x00"

    world.engine = Saying()
    said = await world.run(command, secrets=(SECRET,))
    assert (
        said["outcome"] == "did not start"
        and SECRET not in json.dumps(said)
        and "\x00" not in said["reason"]
    )
    assert not any(
        SECRET in json.dumps(each.payload) for each in await read_events(database, "shop")
    )
    world.engine = sandbox.Engine()

    # B1.5: an owner that could not be observed is not an owner that is gone.
    with pytest.raises(Killed):
        await world.run(command, hold=dying_at("staging"), owner=a_process_that_is_gone())
    monkeypatch.setattr(sandbox, "_began", lambda pid: None)
    unseen = await sandbox.recover(database, world.engine, "shop")
    assert (unseen["settled"], len(unseen["owed"])) == ([], 1) and len(world.exports()) == 1
    monkeypatch.undo()
    assert len((await sandbox.recover(database, world.engine, "shop"))["settled"]) == 1
    assert sandbox.Owner(sandbox.HOST, 1, "another time").is_gone() is True
    assert sandbox.Owner.this_process().is_gone() is False
    # I-5-B2.3: a caller that cannot be identified reserves nothing: a guessed start
    # time would later tell a live caller from itself.
    reserved = await count(database, "ingest_verifications")
    monkeypatch.setattr(sandbox, "_began", lambda pid: None)
    with pytest.raises(runs.Refused, match="could not be identified"):
        await world.run(command)
    monkeypatch.undo()
    assert await count(database, "ingest_verifications") == reserved

    # I-5-B2.6: the execution's own directory is its owner's alone, in a workspace that
    # anyone may enter; and the command can still read what is mounted.
    world.workspaces.chmod(0o777)
    seen: list[tuple[int, int]] = []

    async def looking(point: str) -> None:
        if point == "staged":
            [into] = (world.workspaces / "ingest-verify").iterdir()
            seen.append((into.stat().st_mode & 0o777, (into / "tree").stat().st_mode & 0o777))

    assert (await world.run(command, hold=looking))["outcome"] == "passed"
    assert seen == [(0o700, 0o755)]

    # B1.4: the run that is named governs.
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, world.root).out)["run"]
    before = await count(database, "ingest_verifications")
    with pytest.raises(runs.Refused, match="and not of run"):
        await world.run(command, run=uuid.UUID(other))
    refused = with_no_terminal(
        ["ingest", "verify", "run", str(command["proposal_id"]), "--run", other, "--json"],
        shell,
        world.root,
    )
    assert refused.code == 2 and await count(database, "ingest_verifications") == before

    # B1.1: a file the rules exclude is not exported because it was deleted in the
    # working tree, whether the rule is Relay's own or the project's.
    (world.root / ".relay").mkdir(exist_ok=True)
    (world.root / ".relay" / "sensitive-files").write_text("notes.txt\n")
    (world.root / "notes.txt").unlink()
    (world.root / "deploy" / "server.pem").unlink()
    dirty = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--include-dirty"], shell, world.root).out
    )["run"]
    found = await runs.read(database, dirty)
    assert found is not None
    export = verify.export_of(found)
    left = dict(export.left_out)
    assert left["notes.txt"] == verify.SENSITIVE and left["deploy/server.pem"] == verify.SENSITIVE
    assert not {"notes.txt", "deploy/server.pem"} & export.paths()
    sandbox.stage(world.root, export, tmp_path / "staged")
    assert not (tmp_path / "staged" / "tree" / "notes.txt").exists()
    assert not (tmp_path / "staged" / "tree" / "deploy" / "server.pem").exists()
    assert sandbox.unfaithful(export, tmp_path / "staged") is None
    assert "notes.txt" in verify.preview(found, command, export)


def test_what_the_first_review_found_in_what_is_kept_and_shown() -> None:
    """I-5-B1.7 to I-5-B1.9."""

    def kept(text: str) -> dict[str, Any]:
        data = text.encode()
        return sandbox.kept_of(sandbox.Stream(data, len(data), "d", True), "complete", ())

    # A test expected to fail was run: it is not "ran no tests".
    report, _ = verify.interpret(kept("...\n===== 1 xfailed in 0.02s =====\n"), None)
    assert report is not None and (report["counts"]["ran"], report["counts"]["xfailed"]) == (1, 1)
    row = {"state": "ended", "ended_as": "exited", "cleanup_owed": False, "diagnostics": [],
           "facts": {"subject": {"exit_code": 0}}, "report": report,
           "stdout": {"capture": "complete"}, "stderr": {"capture": "complete"}}  # fmt: skip
    assert verify.label_of(row) == "passed"
    # Two summaries are two results: the first of them is not the command's.
    twice = "Ran 3 tests in 0.1s\n\nOK\nRan 2 tests in 0.1s\n\nFAILED (failures=1)\n"
    assert verify.interpret(None, kept(twice))[0] is None
    assert verify.interpret(None, kept("Ran 2 tests in 0.1s\n\nFAILED (failures=1)\n"))[0] == {
        "by": "unittest's own summary", "verdict": "FAILED",
        "counts": {"ran": 2, "failures": 1, "errors": 0, "skipped": 0, "expected_failures": 0,
                   "unexpected_successes": 0},
    }  # fmt: skip
    # I-5-B2.4: two summaries on two streams are two results, whichever is read first;
    # and where the middle of a stream is not kept, that there is one cannot be said.
    one, two = (
        kept("Ran 1 test in 0.1s\n\nOK\n"),
        kept("Ran 2 tests in 0.1s\n\nFAILED (failures=1)\n"),
    )
    assert verify.interpret(one, two)[0] is None and verify.interpret(two, one)[0] is None
    assert verify.interpret(kept("dots\n"), two)[0] is not None
    long = kept("x" * 99 + "\n" + ("y" * 99 + "\n") * 4000 + "Ran 2 tests in 0.1s\n\nOK\n")
    assert (
        long["text_note"] == "the first and the last of it"
        and verify.interpret(None, long)[0] is None
    )

    # I-5-B2.5: an exit of 137 a moment before the timer ended is an exit, and what
    # ended it is not established; at or after the timer's end, its time ran out.
    def inspected(finished: str, code: int = 137) -> dict[str, Any]:
        return {"State": {"Status": "exited", "ExitCode": code, "OOMKilled": False,
                          "StartedAt": "2026-12-03T10:00:00.000000000Z", "FinishedAt": finished}}  # fmt: skip

    timer = inspected("2026-12-03T10:00:06.000000000Z", 0)
    early = sandbox.facts_of(inspected("2026-12-03T10:00:05.800000000Z"), timer)
    assert early["ended"] == "exited" and "not established" in early["note"]
    assert (
        sandbox.facts_of(inspected("2026-12-03T10:00:06.010000000Z"), timer)["ended"]
        == "its time ran out"
    )
    assert "note" not in sandbox.facts_of(inspected("2026-12-03T10:00:02.000000000Z"), timer)
    received = [kept("all of it\n"), kept("")]
    assert sandbox.settled_captures(early, 137, received)[0]["text"] == "all of it\n"
    assert sandbox.settled_captures(early, None, received)[0]["capture"] == "interrupted"

    # The limits are of bytes: 220,000 characters of two bytes each.
    wide = kept(("é" * 99 + "\n") * 2200)
    assert len(wide["text"].encode()) <= sandbox.KEPT_HEAD + sandbox.KEPT_TAIL + 64
    assert wide["text_note"] == "the first and the last of it" and wide["text"].endswith("é\n")
    assert "\x00" not in kept("a\x00b\n")["text"]
    # A name cannot become a line of what is decided.
    export = verify.Export(
        files=[verify.Exported("a\nGranted: everything/x.py", "100644", "0" * 40, 1)],
        left_out=[("b\nNothing is left out", verify.SENSITIVE)],
        not_listed=["c\nd: capped"], scopes=["e\nf"],
    )  # fmt: skip
    said = verify.preview(
        {"commit_hash": "c"}, {"argv": ["x"], "directory": "a\nGranted: everything"}, export
    )
    assert len(said.splitlines()) == 9 and not any(
        line.startswith(("Granted", "Nothing is left out", "d:", "f")) for line in said.splitlines()
    )
    assert '"a\\u000aGranted: everything"' in said


async def test_what_the_last_review_of_the_built_slice_found(world: World) -> None:
    """I-5-B3.1 to I-5-B3.3, on the engine."""
    database = world.database
    slow = await world.proposed(
        ["python", "-c", "import time; print('begun', flush=True); time.sleep(4); print('done')"]
    )
    quick = await world.proposed(["python", "-c", "print('all of it')"])
    await world.granted(slow, timeout=20, uses=5)
    await world.granted(quick, uses=5)

    class LetsGo(sandbox.Engine):
        """Its attachment ends a second in, while the command is still running."""

        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            return await super().attach(name, 1.0)

    # B3.1: nothing is settled or removed while the command runs.
    world.engine = LetsGo()
    running = await world.run(slow)
    world.engine = sandbox.Engine()
    assert running["state"] == "started" and running["outcome"].startswith("not settled")
    assert "still running" in running["reason"] and len(await world.containers()) == 2
    # B3.2: what was read is provisional: its size and digest, and no text.
    assert running["stdout"]["capture"] == "provisional" and running["stdout"]["text"] is None
    assert (
        running["stdout"]["bytes_received"] == len("begun\n")
        and running["runner_report"] == "not established"
    )
    completed = lambda: [
        each.subject_id for each in events if each.event_type == "ingest.verification.completed"
    ]
    events = await read_events(database, "shop")
    assert running["execution"] not in completed()
    assert (await sandbox.recover(database, world.engine, "shop"))["settled"] == []
    await asyncio.sleep(5)
    assert (await sandbox.recover(database, world.engine, "shop"))["settled"] == [
        running["execution"]
    ]
    settled = await sandbox.shown(database, running["execution"])
    # It exited 0 by the engine; its attachment was cut, so no text stands.
    assert (settled["ended"], settled["exit_code"]) == ("exited", 0)
    assert settled["stdout"]["capture"] == "interrupted" and settled["stdout"]["text"] is None
    assert (
        settled["stdout"]["bytes_received"] == len("begun\n")
        and settled["outcome"] == "passed, output incomplete"
    )
    events = await read_events(database, "shop")
    assert completed().count(running["execution"]) == 1
    assert await world.containers() == [] and world.exports() == []

    # B3.2, with a matching exit: nothing shown before, the text after.
    class Lost(sandbox.Engine):
        lost = False

        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            found = await super().attach(name, wait)
            self.lost = True
            return found

        async def inspect(self, name: str) -> dict[str, Any] | None:
            if self.lost:
                raise sandbox.EngineUnreachable("gone")
            return await super().inspect(name)

        async def remove(self, name: str) -> bool:
            return False if self.lost else await super().remove(name)

    world.engine = Lost()
    waiting = await world.run(quick)
    world.engine = sandbox.Engine()
    assert waiting["stdout"]["capture"] == "provisional" and "all of it" not in json.dumps(
        [waiting["stdout"], waiting["stderr"]]
    )
    await sandbox.recover(database, world.engine, "shop")
    assert (await sandbox.shown(database, waiting["execution"]))["stdout"]["text"] == "all of it\n"

    # B3.3: the container gone before recovery: the end is not known, and what was
    # counted and hashed of its output is kept, without its text.
    world.engine = Lost()
    gone = await world.run(quick)
    world.engine = sandbox.Engine()
    for name in await world.containers():
        assert await world.engine.remove(name)
    await sandbox.recover(database, world.engine, "shop")
    said = await sandbox.shown(database, gone["execution"])
    assert (said["outcome"], said["ended"]) == ("not known", "not known")
    assert (
        said["stdout"]["bytes_received"] == len("all of it\n")
        and said["stdout"]["sha256_of_bytes_received"]
    )
    assert (
        said["stdout"]["text"] is None and "could not be reconciled" in said["stdout"]["text_note"]
    )


def test_what_the_last_review_found_in_times_and_reports() -> None:
    """I-5-B3.4, I-5-B3.5."""

    def inspected(finished: str, code: int = 137) -> dict[str, Any]:
        return {"State": {"Status": "exited", "ExitCode": code, "OOMKilled": False,
                          "StartedAt": "2026-12-03T10:00:00.000000000Z", "FinishedAt": finished}}  # fmt: skip

    timer = inspected("2026-12-03T10:00:06.000000000Z", 0)
    a_nanosecond_before = sandbox.facts_of(inspected("2026-12-03T10:00:05.999999999Z"), timer)
    assert a_nanosecond_before["ended"] == "exited" and a_nanosecond_before["seconds_it_had"] == 6.0
    assert (
        sandbox.facts_of(inspected("2026-12-03T10:00:06.000000000Z"), timer)["ended"]
        == "its time ran out"
    )
    assert (
        sandbox._when("2026-12-03T10:00:06.5Z") - sandbox._when("2026-12-03T10:00:06Z")
        == 500_000_000
    )  # type: ignore[operator]

    data = b"Ran 1 test in 0.001s\n\nFAILED (unexpected successes=1)\n"
    surprised = sandbox.kept_of(sandbox.Stream(data, len(data), "d", True), "complete", ())
    report, _ = verify.interpret(None, surprised)
    assert report is not None and report["verdict"] == "FAILED"
    assert (report["counts"]["unexpected_successes"], report["counts"]["failures"]) == (1, 0)
    row = {"state": "ended", "ended_as": "exited", "cleanup_owed": False, "diagnostics": [],
           "facts": {"subject": {"exit_code": 1}}, "report": report,
           "stdout": {"capture": "complete"}, "stderr": {"capture": "complete"}}  # fmt: skip
    assert verify.label_of(row) == "tests failed, by the runner's report"
    # The same counts, and another verdict of the runner's: not the same result.
    ok = {"verdict": "OK", "counts": dict(report["counts"])}

    def shown(code: int, said: dict[str, Any]) -> dict[str, Any]:
        return {"execution": str(code), "proposal": "p", "export": "e", "image": "i",
                "timeout_seconds": 30, "ended": "exited", "exit_code": code,
                "enforced_policy": {"image": "sha"}, "runner_report": said}  # fmt: skip

    differing = verify.compared(shown(0, ok), shown(0, report))
    assert differing is not None and (differing["counts"], differing["label"]) == (
        "differ",
        "inconsistent",
    )


async def test_a_verification_s_deadlines_fence_what_comes_after_them(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-10, C-6: a reservation that runs out before admission takes no use of its grant,
    and recovery frees the run of it whoever owned it; an owner whose lease ran out
    issues no start, and keeps the use; a start issued, then expiry on another host, is
    settled from the engine."""
    command = await world.proposed(["python", "-c", "import time; time.sleep(3); print('ran')"])
    await world.granted(command, uses=6)

    async def used() -> int:
        async with world.database.connection() as connection:
            grant = await verify.grant_of(connection, command["proposal_id"])
        assert grant is not None
        return int(grant["used"])

    async def past(column: str) -> None:
        async with world.database.connection() as connection:
            await connection.execute(
                f"UPDATE ingest_verifications SET {column} = clock_timestamp() - interval '1 second' "
                "WHERE state <> 'ended'"
            )

    # Its owner is there, and finds its reservation has run out.
    async def staged_late(point: str) -> None:
        if point == "staged":
            await past("reserved_until")

    late = await world.run(command, hold=staged_late)
    assert late["outcome"] == "did not start" and "reservation ran out" in late["reason"], late
    assert await used() == 0

    # Its owner was lost, on another host: recovery fences it and frees the run.
    with pytest.raises(Killed):
        await world.run(command, hold=dying_at("staging"))
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_verifications SET owner_host = 'another-host' WHERE state <> 'ended'"
        )
    before = await sandbox.recover(world.database, world.engine, "shop")
    assert (before["settled"], len(before["owed"])) == ([], 1)  # within its deadline
    await past("reserved_until")
    freed = await sandbox.recover(world.database, world.engine, "shop")
    assert len(freed["settled"]) == 1 and freed["owed"] == freed["settled"]
    fenced = await sandbox.shown(world.database, freed["settled"][0])
    assert fenced["outcome"] == "did not start" and "no use of its grant" in fenced["reason"]
    assert await used() == 0

    # Admitted, then held past its lease before the start: no start is issued.
    starts: list[str] = []

    class Counting(sandbox.Engine):
        async def start(self, name: str) -> str | None:
            starts.append(name)
            return await super().start(name)

    world.engine = Counting()

    async def created_late(point: str) -> None:
        if point == "created":
            await past("lease_until")

    unstarted = await world.run(command, hold=created_late)
    assert unstarted["outcome"] == "did not start" and "no start was issued" in unstarted["reason"]
    assert starts == [] and await used() == 1

    # Held between its timer's start and its own, past its lease: the command is not
    # started, whatever the timer does (I-10-B1.9).
    async def timer_late(point: str) -> None:
        if point == "timer_started":
            await past("lease_until")

    between = await world.run(command, hold=timer_late)
    assert between["outcome"] == "did not start", between
    assert "the command was not started" in between["reason"], between
    assert [each.startswith("relay-verify-timer-") for each in starts] == [True]
    assert await used() == 2

    # Its start recorded within the lease, and issued, by this process's count, after
    # what was left of it: not issued (I-10-B2.14).
    with monkeypatch.context() as patched:
        patched.setattr(sandbox, "START_MARGIN", 10.0**9)
        recorded = await world.run(command)
    assert recorded["outcome"] == "did not start", recorded
    assert "after its start was recorded" in recorded["reason"], recorded
    assert all(each.startswith("relay-verify-timer-") for each in starts) and len(starts) == 2
    assert await used() == 3

    # A pause after the database said what was left of the lease, and before this
    # process began its count, is counted all the same (I-10-B3.15).
    async def answered_slowly(point: str) -> None:
        if point == "start_answered":
            async with world.database.connection() as connection:
                row = await (
                    await connection.execute(
                        "SELECT extract(epoch FROM lease_until - clock_timestamp()) AS left "
                        "FROM ingest_verifications WHERE state <> 'ended'"
                    )
                ).fetchone()
            assert row is not None
            monkeypatch.setattr(sandbox, "START_MARGIN", float(row["left"]) - 1.0)
            await asyncio.sleep(2.0)

    with monkeypatch.context():
        slow = await world.run(command, hold=answered_slowly)
    monkeypatch.setattr(sandbox, "START_MARGIN", 5.0)
    assert slow["outcome"] == "did not start", slow
    assert "after its start was recorded" in slow["reason"], slow
    assert len(starts) == 3 and await used() == 4

    # Started, its owner lost on another host, and its lease over: concluded from the
    # engine, once the command has ended, and not before.
    class DiesAttached(sandbox.Engine):
        async def attach(self, name: str, wait: float) -> sandbox.Attached:
            assert (await self.start(name)) is None
            raise Killed

    world.engine = DiesAttached()
    with pytest.raises(Killed):
        await world.run(command)
    world.engine = sandbox.Engine()
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_verifications SET owner_host = 'another-host' WHERE state <> 'ended'"
        )
    # Within its lease, from here, nothing is concluded.
    assert (await sandbox.recover(world.database, world.engine, "shop"))["settled"] == []
    await past("lease_until")
    started = asyncio.get_running_loop().time()
    while not (settled := await sandbox.recover(world.database, world.engine, "shop"))["settled"]:
        assert asyncio.get_running_loop().time() - started < 30, settled
        await asyncio.sleep(0.5)
    ended = await sandbox.shown(world.database, settled["settled"][0])
    assert (ended["ended"], ended["exit_code"]) == ("exited", 0), ended
    assert await used() == 5
    assert (await world.run(command))["outcome"] == "passed"


async def test_an_abandoned_run_is_given_no_execution_and_a_request_runs_once(
    world: World,
) -> None:
    """I-10-B1.4, B1.8: a verification is a request, recorded with what it reserved, so
    that sent again it is the execution it made; and an abandoned run is reserved
    nothing, and spends nothing of its grant."""
    from relay.ingest import requests

    command = await world.proposed(["python", "-c", "print('ran')"])
    await world.granted(command, uses=3)
    run = command["run_id"]
    wanted = {"run": str(run), "proposal": str(command["proposal_id"])}
    said = await world.run(
        command, reserved=requests.binding("shop", "v-1", "verification", run, wanted)
    )
    assert said["outcome"] == "passed", said
    made = await requests.made_by(world.database, "shop", "v-1", "verification", wanted)
    assert made == said["execution"]
    with pytest.raises(runs.Refused, match="made meanwhile"):
        await world.run(
            command, reserved=requests.binding("shop", "v-1", "verification", run, wanted)
        )
    with pytest.raises(runs.Refused, match="another verification"):
        await requests.made_by(
            world.database, "shop", "v-1", "verification", {**wanted, "proposal": "x"}
        )
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE ingestion_runs SET abandoned_at = clock_timestamp() WHERE run_id = %s", (run,)
        )
    with pytest.raises(sandbox.NotGranted, match="was abandoned"):
        await world.run(command)
    async with world.database.connection() as connection:
        grant = await verify.grant_of(connection, command["proposal_id"])
    assert grant is not None and grant["used"] == 1


async def test_an_execution_of_a_skipped_refresh_operation_earns_no_baseline(
    world: World,
) -> None:
    """I-10-B3.14, C-6: an execution a refresh plan asked for, whose operation was
    skipped, is shown with its result, and does not qualify towards a baseline."""
    from relay.ingest import readiness

    command = await world.proposed(["python", "-c", "print('ran')"])
    await world.granted(command, uses=2)
    ran = [await world.run(command) for _ in range(2)]
    assert [each["outcome"] for each in ran] == ["passed", "passed"]

    async def shown() -> list[dict[str, Any]]:
        async with world.database.connection() as connection:
            listed = await verify.listing(connection, command["run_id"])
        [said] = listed["commands"]
        return list(said["executions"])

    before = await shown()
    assert all(each["stands"] for each in before)
    assert "skipped" not in str(readiness.qualifies(before[1]))
    async with world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
            "target, input_digest, state, execution_id) VALUES (%s, %s, %s, 0, 'verify', '{}', "
            "'d', 'skipped', %s)",
            (uuid.uuid7(), command["run_id"], uuid.uuid7(), uuid.UUID(ran[1]["execution"])),
        )
    after = await shown()
    assert [each["stands"] for each in after] == [True, False]
    assert after[1]["outcome"] == "passed"  # its result is still shown
    assert "was skipped" in str(readiness.qualifies(after[1]))
