"""Ingest, slice I-3, step 2: the package a model is given. What is in it, what is not and
why, that it keeps the lines of what it masks, and that what is written is what was meant."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import package, runs
from tests.ingest_repository import ENVIRONMENT, make_repository, run
from tests.integration.person import with_no_terminal
from tests.integration.test_ingest import register

KEY = (
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\nq1w2e3r4t5y6\n-----END RSA PRIVATE KEY-----"
)
KNOWN = "first-half-of-it\nsecond-half-of-it"  # a known value that runs over a line break
MARKER = "zq-marker-9f3a71"


def plumbed(root: Path, path: bytes, content: bytes) -> None:
    """A path put in the index by Git's plumbing: one this file system could not hold
    beside another that differs only by case."""
    blob = subprocess.run(
        ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
        input=content, env=ENVIRONMENT, check=True, capture_output=True,
    ).stdout.strip()  # fmt: skip
    subprocess.run(
        [b"git", b"-C", os.fsencode(root), b"update-index", b"--add", b"--cacheinfo",
         b"100644," + blob + b"," + path],
        env=ENVIRONMENT, check=True,
    )  # fmt: skip


@pytest.fixture
async def shop(database: AsyncConnectionPool, tmp_path: Path) -> Path:
    root = make_repository(tmp_path).resolve()
    (root / "keys.py").write_text(f"A = 1\nKEY = '''{KEY}'''\nDECLARED_BELOW_THE_KEY = 2\n")
    (root / "config.py").write_text(
        f"B = 1\nVALUE = '''{KNOWN}'''\nDECLARED_BELOW_THE_VALUE = 3\ntoken = 'sk-ant-abcdefghijklmnop'\n"
    )
    (root / "half.py").write_text("C = 1\n-----BEGIN RSA PRIVATE KEY-----\nnever ended\n")
    (root / f"notes-{MARKER}.py").write_text("NAMED = 1\n")
    (root / "deploy").mkdir()
    (root / "deploy" / ".env.production").write_text("TOKEN=committed\n")
    (root / "large.txt").write_bytes(b"x\n" * 600_000)
    (root / "latin.txt").write_bytes(b"caf\xe9\n")
    run(root, "add", "-A", "-f")
    plumbed(root, b"lib/Store.py", b"UPPER = 1\n")
    plumbed(root, b"lib/store.py", b"LOWER = 1\n")
    plumbed(root, b"API/reader.py", b"READER = 1\n")
    plumbed(root, b"api/writer.py", b"WRITER = 1\n")
    plumbed(root, b"lib/alone.py", b"ALONE = 1\n")
    run(root, "commit", "-q", "-m", "more to give and to withhold")
    run(root, "reset", "-q", "--hard")
    await register(database, "shop", root)
    return root


async def a_run(
    database: AsyncConnectionPool, shell: dict[str, str], root: Path, *more: str
) -> dict[str, Any]:
    made = with_no_terminal(["ingest", ".", "--json", *more], shell, root)
    assert made.code == 0, made.printed
    found = await runs.read(database, json.loads(made.out)["run"])
    assert found is not None
    return found


async def test_a_package_holds_only_what_the_run_may_show_and_keeps_its_lines(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-3.4, I-3.5, I-3-R2.4, I-3-R2.5, I-3-R3.3."""
    found = await a_run(database, shell, shop)
    async with database.connection() as connection:
        made = await package.assemble(connection, found, secrets=(KNOWN, MARKER))

    given = {each.path: each for each in made.files}
    why = dict(made.left_out)
    assert why["deploy/.env.production"] == package.SENSITIVE
    assert why["escape"] == package.LINK and why["logo.png"] == package.NOT_TEXT
    assert why["large.txt"] == package.TOO_LARGE and why["latin.txt"] == package.NOT_TEXT
    assert why["half.py"] == package.UNREDACTABLE
    assert why[f"notes-{MARKER}.py"] == package.NAMED
    # Two names that are one on some file systems, files and directories alike.
    for path in ("lib/Store.py", "lib/store.py", "API/reader.py", "api/writer.py"):
        assert why[path] == package.ONE_NAME
    assert "lib/alone.py" in given and "billing/vat.py" in given
    assert not set(given) & set(why)

    # What is masked keeps its lines: a declaration below a key, and below a value that
    # runs over a line break, is on the line it is on in the original.
    for path, declared in (
        ("keys.py", "DECLARED_BELOW_THE_KEY"),
        ("config.py", "DECLARED_BELOW_THE_VALUE"),
    ):
        original = (shop / path).read_text().split("\n")
        masked = given[path].data.decode().split("\n")
        assert given[path].redacted and len(masked) == len(original)
        line = next(n for n, each in enumerate(masked) if declared in each)
        assert declared in original[line]
    everything = b"\n".join(each.data for each in made.files).decode()
    for secret in (
        "MIIEpAIBAAKCAQEA",
        "q1w2e3r4t5y6",
        "first-half-of-it",
        "second-half-of-it",
        "sk-ant-abcdefghijklmnop",
    ):
        assert secret not in everything
    assert not given["billing/vat.py"].redacted
    assert (
        given["billing/vat.py"].digest
        == hashlib.sha256((shop / "billing/vat.py").read_bytes()).hexdigest()
    )
    # What a model may be told of what was left out: reasons and counts, and no path.
    counts = made.counts()
    assert counts[package.ONE_NAME] == 4 and counts[package.SENSITIVE] == 1
    assert MARKER not in json.dumps(counts) and ".env" not in json.dumps(counts)
    assert MARKER not in " ".join(given)

    # Written, and read back: the names and structure on disk are the manifest's.
    root = tmp_path / "packages"
    written = package.write(made, root, "call-1")
    on_disk = sorted(
        each.relative_to(written.directory).as_posix()
        for each in written.directory.rglob("*")
        if each.is_file()
    )
    assert on_disk == sorted(given) and package.unfaithful(made, written.directory) is None
    assert sorted(each.name for each in root.iterdir()) == [
        "call-1",
        "call-1.lock",
    ]  # the lock is beside it
    (written.directory / "billing/vat.py").write_text("tampered\n")
    assert "not the bytes" in (package.unfaithful(made, written.directory) or "")
    (written.directory / "extra.py").write_text("x\n")
    assert "names on disk" in (package.unfaithful(made, written.directory) or "")
    written.remove()
    assert list(root.iterdir()) == []


async def test_scope_bounds_and_uncommitted_source(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-3.2, I-3.5: what is asked for, how much, and whether working versions go."""
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 9\n")
    (shop / "fresh.py").write_text("FRESH = 1\n")
    found = await a_run(database, shell, shop, "--include-dirty")
    async with database.connection() as connection:
        without = await package.assemble(connection, found)
        with_it = await package.assemble(connection, found, with_uncommitted=True)
        scoped = await package.assemble(
            connection, found, scopes=("billing",), with_uncommitted=True
        )
        few = await package.assemble(connection, found, most_files=2)
        small = await package.assemble(connection, found, most_bytes=60)

    assert dict(without.left_out)["billing/vat.py"] == package.UNCOMMITTED
    assert dict(without.left_out)["fresh.py"] == package.UNCOMMITTED
    assert not {"billing/vat.py", "fresh.py"} & without.paths()
    assert {"billing/vat.py", "fresh.py"} <= with_it.paths()
    assert next(each for each in with_it.files if each.path == "billing/vat.py").data.endswith(
        b"* 9\n"
    )
    assert scoped.paths() == {"billing/vat.py", "billing/tests/test_vat.py"}
    assert all(path.startswith("billing/") for path, _ in scoped.left_out)
    assert len(few.files) == 2 and package.BEYOND in few.counts()
    assert small.size <= 60 and small.counts()[package.BEYOND] > 0
    # The same run, the same package: its digest is of what is given.
    async with database.connection() as connection:
        again = await package.assemble(connection, found, with_uncommitted=True)
    assert again.digest == with_it.digest != without.digest


async def test_a_package_is_its_writers_until_the_writer_is_gone(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-3.6, I-3-R2.2: a sweep removes what has no live owner and no writer, partly
    written or whole, and leaves a live writer's alone whatever its call's row says."""
    found = await a_run(database, shell, shop)
    async with database.connection() as connection:
        made = await package.assemble(connection, found, scopes=("billing",))
    root = tmp_path / "packages"
    live = package.write(made, root, "live")
    owned = package.write(made, root, "owned")
    # A writer that was killed: its directory is there, half made, and its lock is free.
    (root / "killed" / "billing").mkdir(parents=True)
    (root / "killed" / "billing" / "vat.py").write_text("half")
    (root / "killed.lock").write_text("")
    # And one whose lock file is all that is left.
    (root / "empty.lock").write_text("")

    removed = package.sweep(root, lambda call: call == "owned")

    assert removed == ["empty", "killed"]
    assert live.directory.is_dir() and owned.directory.is_dir()  # one has a writer, one an owner
    assert not (root / "killed").exists() and not (root / "killed.lock").exists()
    # The owner's row is gone, and its writer still holds the lock: left.
    assert package.sweep(root, lambda call: False) == []
    # A second writer for the same call is refused while the first holds it.
    with pytest.raises(package.NotFaithful, match="another writer"):
        package.write(made, root, "live")
    live.remove()
    owned.remove()
    assert package.sweep(root, lambda call: False) == [] and list(root.iterdir()) == []
    # The lock is a real one: held by another descriptor, it stops a sweep.
    (root / "held").mkdir()
    holder = os.open(root / "held.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(holder, fcntl.LOCK_EX)
    assert package.sweep(root, lambda call: False) == [] and (root / "held").is_dir()
    os.close(holder)
    assert package.sweep(root, lambda call: False) == ["held"]


async def test_the_second_guards_of_a_package(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """What stands behind the first guard, each shown to hold by itself."""
    found = await a_run(database, shell, shop)
    # A redaction that lost a line would move every line below it: such a file is not given.
    real = package.redact_text
    monkeypatch.setattr(
        package, "redact_text",
        lambda text, secrets=(), **more: real(text, secrets, **more).replace("\n", "", 1) if "DECLARED" in text else real(text, secrets, **more),
    )  # fmt: skip
    async with database.connection() as connection:
        made = await package.assemble(connection, found, scopes=("keys.py", "billing"))
    assert (
        dict(made.left_out)["keys.py"] == package.UNREDACTABLE and "billing/vat.py" in made.paths()
    )
    monkeypatch.setattr(package, "redact_text", real)

    # The bound is of the bytes given: a file that masking made longer than it was.
    raw = (shop / "config.py").stat().st_size
    async with database.connection() as connection:
        fits = await package.assemble(
            connection, found, scopes=("config.py",), secrets=(KNOWN,), most_bytes=raw + 200
        )
        over = await package.assemble(
            connection, found, scopes=("config.py",), secrets=(KNOWN,), most_bytes=raw
        )
    assert fits.size > raw and fits.paths() == {"config.py"}
    assert over.files == [] and dict(over.left_out)["config.py"] == package.BEYOND

    # What is written is read back, and a difference stops it with nothing left on disk.
    root = tmp_path / "packages"
    monkeypatch.setattr(package, "unfaithful", lambda made, directory: "two names became one")
    with pytest.raises(package.NotFaithful, match="two names became one"):
        package.write(fits, root, "call-2")
    assert list(root.iterdir()) == []
    monkeypatch.undo()

    # A call with a live owner keeps its package even while no writer holds its lock.
    (root / "owned").mkdir()
    (root / "owned.lock").write_text("")
    assert package.sweep(root, lambda call: call == "owned") == [] and (root / "owned").is_dir()
    assert package.sweep(root, lambda call: False) == ["owned"]
