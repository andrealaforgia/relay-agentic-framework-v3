"""Ingest, slice I-1: a run of a registered project's checkout. What it records, what it
publishes, what it refuses, and what doing it again after an interruption does."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import authority
from relay.git.checkout import canonical_repository
from relay.ingest import git, inventory, projections, runs
from relay.ingest.inventory import Limits
from relay.persistence.ledger import read_events
from tests.ingest_repository import ENVIRONMENT, make_repository, run
from tests.integration.person import at_a_terminal, with_no_terminal

PASSPHRASE = "a passphrase for the ingest tests"


async def register(
    pool: AsyncConnectionPool, project: str, root: Path, trunk: str = "main"
) -> None:
    async with pool.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository, trunk) VALUES (%s, %s, %s)",
            (project, canonical_repository(str(root)), trunk),
        )


@pytest.fixture
async def shop(database: AsyncConnectionPool, tmp_path: Path) -> Path:
    root = make_repository(tmp_path).resolve()
    await register(database, "shop", root)
    return root


async def events(pool: AsyncConnectionPool, project: str = "shop") -> list[str]:
    return [
        each.event_type
        for each in await read_events(pool, project)
        if each.event_type.startswith("ingest.")
    ]


async def count(pool: AsyncConnectionPool, table: str) -> int:
    async with pool.connection() as connection:
        row = await (await connection.execute(f"SELECT count(*) AS n FROM {table}")).fetchone()
    assert row is not None
    return int(row["n"])


def files(root: Path) -> dict[str, bytes]:
    under = root / ".relay"
    return {
        str(each.relative_to(root)): each.read_bytes()
        for each in sorted(under.rglob("*"))
        if each.is_file()
    }


async def test_a_run_records_its_snapshot_and_inventory_and_publishes_what_it_recorded(
    database: AsyncConnectionPool, shop: Path
) -> None:
    commit = git.head(shop).commit

    done = await runs.start(database, runs.Asked(shop))

    assert done.notes == [] and done.summary["commit"] == commit
    assert done.summary["provider_calls"] == 0 and done.summary["readiness"] == "not assessed"
    assert await events(database) == [
        "ingest.requested",
        "ingest.snapshot_pinned",
        "ingest.inventory_completed",
        "ingest.completed",
    ]
    completed = [
        each
        for each in await read_events(database, "shop")
        if each.event_type == "ingest.inventory_completed"
    ]
    found = await runs.read(database, done.run)
    assert found is not None
    assert completed[0].payload["inventory_digest"] == found["inventory_digest"]
    assert (
        completed[0].payload["run"] == done.run and completed[0].payload["inventory_version"] == 1
    )
    written = files(shop)
    assert set(written) == {
        ".relay/ingest/manifest.yaml",
        f".relay/ingest/runs/{done.run}/manifest.yaml",
        f".relay/ingest/runs/{done.run}/report.md",
    }
    report = written[f".relay/ingest/runs/{done.run}/report.md"].decode()
    assert report.index("Readiness has not been assessed") < report.index("## Coverage")
    assert "An inventory is not an understanding" in report and commit in report
    assert projections.STATUS_SENTENCE in report and projections.SENSITIVE_SENTENCE in report
    assert "components have not been discovered yet" in report
    assert (
        written[".relay/ingest/manifest.yaml"]
        == written[f".relay/ingest/runs/{done.run}/manifest.yaml"]
    )
    assert b'readiness: "not assessed"' in written[".relay/ingest/manifest.yaml"]
    status = await runs.status(database, done.run)
    assert (status["state"], status["next"], status["paths"]) == (
        "published",
        None,
        len(found["rows"]),
    )

    # Both can be made again, byte for byte, from what is recorded, and nothing is
    # announced twice (I-1.8).
    for name in (
        f".relay/ingest/runs/{done.run}/manifest.yaml",
        f".relay/ingest/runs/{done.run}/report.md",
    ):
        (shop / name).unlink()
    (shop / ".relay/ingest/manifest.yaml").unlink()
    again = await runs.resume(database, done.run, shop)
    assert again.notes == [] and files(shop) == written
    assert (await events(database)).count("ingest.completed") == 1
    assert await runs.report(database, done.run) == report

    # Relay's own output is no part of the next inventory.
    second = await runs.start(database, runs.Asked(shop))
    rows = (await runs.read(database, second.run) or {})["rows"]
    assert not [each for each in rows if each["path"].startswith(".relay")]
    assert f'run: "{second.run}"' in (shop / ".relay/ingest/manifest.yaml").read_text()


async def test_a_run_is_of_the_checkout_at_the_path_and_of_no_other(
    database: AsyncConnectionPool, shop: Path, tmp_path: Path
) -> None:
    """I-1.1."""
    elsewhere = tmp_path / "b"
    elsewhere.mkdir()
    other = make_repository(elsewhere).resolve()
    await register(database, "other", other)

    with pytest.raises(runs.Refused, match="is not that project's: it is of shop"):
        await runs.start(database, runs.Asked(shop, project="other"))
    with pytest.raises(runs.Refused, match="RELAY_PROJECT names 'other'"):
        await runs.start(database, runs.Asked(shop), "other")
    unregistered = tmp_path / "c"
    unregistered.mkdir()
    with pytest.raises(runs.Refused, match="of no registered project"):
        await runs.start(database, runs.Asked(make_repository(unregistered)))
    with pytest.raises(runs.Refused, match="does not exist"):
        await runs.start(database, runs.Asked(tmp_path / "nowhere"))
    run(shop, "checkout", "-q", "-b", "feature")
    with pytest.raises(runs.Refused, match="trunk of no registered project"):
        await runs.start(database, runs.Asked(shop))
    with pytest.raises(runs.Refused, match="add --at-this-commit"):
        await runs.start(database, runs.Asked(shop, project="shop"))
    assert await count(database, "ingestion_runs") == 0 and not (shop / ".relay").exists()
    assert await events(database) == []

    on_purpose = await runs.start(database, runs.Asked(shop, project="shop", at_this_commit=True))

    assert on_purpose.summary["of_the_projects_trunk"] is False
    assert "**Not the project's trunk**" in await runs.report(database, on_purpose.run)
    run(shop, "checkout", "-q", "--detach")
    with pytest.raises(runs.Refused, match="a detached HEAD"):
        await runs.start(database, runs.Asked(shop))
    # A subdirectory as the path is a scope of it.
    run(shop, "checkout", "-q", "main")
    scoped = await runs.start(
        database, runs.Asked(shop / "billing", scopes=("billing/tests", "billing"))
    )
    assert scoped.summary["scopes"] == ["billing", "billing/tests"] and scoped.summary["paths"] == 2
    with pytest.raises(runs.Refused, match="outside the checkout"):
        await runs.start(database, runs.Asked(shop, scopes=(str(tmp_path),)))
    with pytest.raises(runs.Refused, match="not built"):
        await runs.start(database, runs.Asked(shop, verify="safe"))


async def recorded_only(database: AsyncConnectionPool, root: Path, **asked: Any) -> str:
    """A run as a crash leaves it after its inventory commits and before anything is published."""
    wanted = runs.Asked(root, **asked)
    source = await runs.source_of(database, wanted)
    head, taken = runs.pin(wanted, source)
    return await runs.record(database, wanted, source, head, taken)


async def test_a_resume_checks_where_the_checkout_is_and_a_report_does_not(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-2.1."""
    first = git.head(shop).commit
    interrupted = await recorded_only(database, shop)
    assert (await runs.status(database, interrupted))[
        "next"
    ] == f"relay ingest resume {interrupted} --project shop"
    (shop / "new.py").write_text("n = 1\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "second")

    with pytest.raises(runs.Conflict, match=f"is of commit {first}") as refused:
        await runs.resume(database, interrupted, shop)

    assert refused.value.code == 7 and not (shop / ".relay").exists()
    assert first in await runs.report(database, interrupted)
    assert "ingest.completed" not in await events(database)
    run(shop, "reset", "-q", "--hard", first)
    resumed = await runs.resume(database, interrupted, shop)
    assert resumed.summary["was"] == "inventoried"
    assert (await events(database)).count("ingest.completed") == 1
    with pytest.raises(runs.Refused, match="no ingestion run"):
        await runs.resume(database, "not-a-run", shop)


async def test_head_moving_while_a_snapshot_is_pinned_begins_the_pin_again(
    database: AsyncConnectionPool, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-3.1: Git's status is of the commit `HEAD` named before and after it was asked."""
    real, moves = inventory.take, [1]

    def moving(root: Path, commit: str, **more: Any) -> inventory.Taken:
        taken = real(root, commit, **more)
        if moves:
            moves.pop()
            (root / "moved.py").write_text(f"m = {commit!r}\n")
            run(root, "add", "-A")
            run(root, "commit", "-q", "-m", "moved meanwhile")
        return taken

    monkeypatch.setattr(inventory, "take", moving)
    done = await runs.start(database, runs.Asked(shop))
    found = await runs.read(database, done.run)
    assert found is not None and found["commit_hash"] == git.head(shop).commit
    assert "moved.py" in [each["path"] for each in found["rows"]]

    def always(root: Path, commit: str, **more: Any) -> inventory.Taken:
        moves.append(1)
        return moving(root, commit, **more)

    monkeypatch.setattr(inventory, "take", always)
    before = await count(database, "ingestion_runs")
    with pytest.raises(runs.Conflict, match="moved 3 times"):
        await runs.start(database, runs.Asked(shop))
    assert await count(database, "ingestion_runs") == before


async def test_what_a_person_edited_is_left_and_an_earlier_run_does_not_displace_a_later(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-2.5, I-3.3."""
    earlier = await recorded_only(database, shop)
    later = await runs.start(database, runs.Asked(shop))
    latest = (shop / ".relay/ingest/manifest.yaml").read_bytes()

    resumed = await runs.resume(database, earlier, shop)

    assert resumed.notes == []
    assert (shop / f".relay/ingest/runs/{earlier}/report.md").exists()
    assert (shop / ".relay/ingest/manifest.yaml").read_bytes() == latest
    assert f'run: "{later.run}"' in latest.decode()

    # A report edited, its header left as it was: not replaced.
    report = shop / f".relay/ingest/runs/{later.run}/report.md"
    edited = report.read_text() + "\nMy own notes.\n"
    report.write_text(edited)
    again = await runs.resume(database, later.run, shop)
    assert report.read_text() == edited
    assert [note for note in again.notes if "report.md is not as Relay wrote it" in note]

    # The project's manifest edited: a later run leaves it, and it still says whose it is.
    (shop / ".relay/ingest/manifest.yaml").write_bytes(latest + b"# mine\n")
    third = await runs.start(database, runs.Asked(shop))
    assert (shop / ".relay/ingest/manifest.yaml").read_bytes() == latest + b"# mine\n"
    assert [note for note in third.notes if "does not show this run" in note]
    assert (shop / f".relay/ingest/runs/{third.run}/manifest.yaml").exists()
    async with database.connection() as connection:
        row = await (await connection.execute("SELECT run_id FROM ingest_latest")).fetchone()
    assert row is not None and str(row["run_id"]) == later.run


async def test_an_interrupted_publication_is_finished_once(
    database: AsyncConnectionPool, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-2.5, I-3.3: between the manifest and the report; and after completion, before
    the project's manifest."""
    real = projections.write_own

    def failing(held: int, name: str, data: bytes) -> str | None:
        if name == projections.REPORT:
            raise OSError("the disk is full")
        return real(held, name, data)

    monkeypatch.setattr(projections, "write_own", failing)
    with pytest.raises(OSError, match="disk is full"):
        await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections, "write_own", real)
    identity = await runs.latest_of(database, "shop")
    assert (
        identity is not None and (await runs.status(database, identity))["state"] == "inventoried"
    )
    assert sorted(files(shop)) == [f".relay/ingest/runs/{identity}/manifest.yaml"]
    assert "ingest.completed" not in await events(database)

    await runs.resume(database, identity, shop)

    assert len(files(shop)) == 3 and (await events(database)).count("ingest.completed") == 1

    async def crashing(*_: Any) -> None:
        raise OSError("killed")

    advance = runs._advance_latest
    monkeypatch.setattr(runs, "_advance_latest", crashing)
    with pytest.raises(OSError, match="killed"):
        await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(runs, "_advance_latest", advance)
    second = await runs.latest_of(database, "shop")
    assert second is not None and second != identity
    assert (await runs.status(database, second))["state"] == "published"
    assert f'run: "{identity}"' in (shop / ".relay/ingest/manifest.yaml").read_text()

    await runs.resume(database, second, shop)

    assert f'run: "{second}"' in (shop / ".relay/ingest/manifest.yaml").read_text()
    assert (await events(database)).count("ingest.completed") == 2  # one a run


async def test_two_runs_publishing_at_once_leave_one_whole_manifest_of_the_later(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-3.3."""
    done = await asyncio.gather(*(runs.start(database, runs.Asked(shop)) for _ in range(4)))

    async with database.connection() as connection:
        last = await (
            await connection.execute(
                "SELECT run_id FROM ingestion_runs ORDER BY run_order DESC LIMIT 1"
            )
        ).fetchone()
        latest = await (await connection.execute("SELECT run_id FROM ingest_latest")).fetchone()
    assert last is not None and latest is not None and latest["run_id"] == last["run_id"]
    assert (shop / ".relay/ingest/manifest.yaml").read_bytes() == (
        shop / f".relay/ingest/runs/{last['run_id']}/manifest.yaml"
    ).read_bytes()
    assert all(each.notes == [] for each in done)
    assert (await events(database)).count("ingest.completed") == 4


async def test_nothing_is_written_through_a_link_out_of_the_checkout(
    database: AsyncConnectionPool, shop: Path, tmp_path: Path
) -> None:
    """I-1.4, I-2.6."""
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, shop / ".relay")

    with pytest.raises(runs.BoundaryRefused) as refused:
        await runs.start(database, runs.Asked(shop))

    assert refused.value.code == 5 and list(outside.iterdir()) == []
    assert await count(database, "ingestion_runs") == 0
    (shop / ".relay").unlink()

    # A parent replaced by a link after it was opened: what is written goes where the
    # directory that was opened now is, and nothing goes through the link.
    with projections.Place(shop) as place:
        os.rename(shop / ".relay", shop / "moved-away")
        os.symlink(outside, shop / ".relay")
        mine = place.of_run("a-run")
        assert projections.write_own(mine, "report.md", b"written") is None
    assert list(outside.iterdir()) == []
    assert (shop / "moved-away/ingest/runs/a-run/report.md").read_bytes() == b"written"
    (shop / ".relay").unlink()

    # A link where a run's directory would be, and a link where its file would be.
    (shop / ".relay/ingest/runs").mkdir(parents=True)
    interrupted = await recorded_only(database, shop)
    os.symlink(outside, shop / f".relay/ingest/runs/{interrupted}")
    with pytest.raises(runs.BoundaryRefused):
        await runs.resume(database, interrupted, shop)
    assert list(outside.iterdir()) == []
    (shop / f".relay/ingest/runs/{interrupted}").unlink()
    (shop / f".relay/ingest/runs/{interrupted}").mkdir()
    (outside / "target.md").write_text("a person's file\n")
    os.symlink(outside / "target.md", shop / f".relay/ingest/runs/{interrupted}/report.md")
    resumed = await runs.resume(database, interrupted, shop)
    assert (outside / "target.md").read_text() == "a person's file\n"
    assert [note for note in resumed.notes if "report.md is not as Relay wrote it" in note]


async def test_kept_bytes_are_of_a_run_and_forgetting_one_run_leaves_anothers(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """D-30, I-2.7, I-3.4, I-3.5."""
    (shop / "notes.py").write_text("NOTE = 'uncommitted'\n")
    (shop / ".env.local").write_text("TOKEN=untracked-secret\n")
    (shop / "web" / "service.pem").write_text("-----BEGIN KEY-----\n")
    run(shop, "add", "-N", "web/service.pem")
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")

    one = await runs.start(database, runs.Asked(shop, include_dirty=True))
    two = await runs.start(database, runs.Asked(shop, include_dirty=True))

    async with database.connection() as connection:
        kept = await (await connection.execute("SELECT bytes FROM ingest_kept")).fetchall()
    held = sorted(bytes(each["bytes"]) for each in kept)
    assert held == sorted([b"NOTE = 'uncommitted'\n", b"def vat(net):\n    return net * 1.25\n"])
    assert await count(database, "ingest_kept_of") == 4
    report = await runs.report(database, one.run)
    assert "untracked-secret" not in report and "BEGIN KEY" not in report
    assert "`.env.local`: omitted" in report and "`web/service.pem`: omitted" in report
    assert "The working versions of changed and untracked files were read" in report

    gone = await runs.forget(database, one.run)

    assert (gone["files"], gone["contents_removed"]) == (2, 0)
    assert (
        await count(database, "ingest_kept") == 2 and await count(database, "ingest_kept_of") == 2
    )
    after = await runs.report(database, one.run)
    assert (
        "## Forgotten" in after and "The content of 2 path(s) can no longer be reproduced" in after
    )
    assert "`billing/vat.py`" in after.split("## Forgotten")[1]
    assert "## Forgotten" not in await runs.report(database, two.run)
    assert (await runs.status(database, one.run))["forgotten"] is True
    assert (await runs.forget(database, one.run))["already"] is True
    last = await runs.forget(database, two.run)
    assert last["contents_removed"] == 2 and await count(database, "ingest_kept") == 0
    assert (await events(database)).count("ingest.forgotten") == 2

    # By default nothing of the working tree is kept at all.
    plain = await runs.start(database, runs.Asked(shop))
    assert await count(database, "ingest_kept") == 0
    assert "No working file was read." in await runs.report(database, plain.run)


async def test_a_limit_leaves_what_was_not_listed_said_and_uncounted(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-2.4, I-3.2, in a real run and a dry run."""
    asked = runs.Asked(shop, limits=Limits(files=3))

    planned = await runs.plan(database, asked)

    assert planned["paths"] == 3 and planned["not_listed"] > 0
    assert planned["written"].startswith("nothing") and not (shop / ".relay").exists()
    assert await count(database, "ingestion_runs") == 0 and await events(database) == []
    done = await runs.start(database, asked)
    report = await runs.report(database, done.run)
    assert "## Not listed" in report and "How many files it holds is not known." in report
    assert "the limit of 3 files was reached" in report
    assert 'files: "not known"' in (shop / ".relay/ingest/manifest.yaml").read_text()


async def test_the_command_as_it_is_advertised(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-1.6: the exact command; `--dry-run`; the exits; and `--json` on every one."""
    (shop / "notes.py").write_text("NOTE = 1\n")
    os.utime(shop / "pyproject.toml", (1, 1))
    index = (shop / ".git/index").read_bytes()

    dry = with_no_terminal(["ingest", ".", "--dry-run", "--include-dirty", "--json"], shell, shop)

    planned = json.loads(dry.out)
    assert (dry.code, planned["status"], planned["schema"]) == (
        0,
        "planned",
        "relay.ingest.status/1",
    )
    assert planned["plan"]["provider_calls"] == 0 and planned["plan"]["bytes_kept"] > 0
    assert (shop / ".git/index").read_bytes() == index and not (shop / ".relay").exists()
    assert (
        await count(database, "ingestion_runs") == 0 and await count(database, "ingest_kept") == 0
    )
    assert await events(database) == []

    ran = with_no_terminal(
        ["ingest", ".", "--verify", "none", "--collaboration", "claude", "--include-dirty",
         "--depth", "deep", "--budget", "25", "--json"], shell, shop,
    )  # fmt: skip

    said = json.loads(ran.out)
    assert (ran.code, said["status"], said["exit"]) == (0, "completed", 0), ran.printed
    assert said["summary"]["provider_calls"] == 0 and said["summary"]["readiness"] == "not assessed"
    assert (shop / ".git/index").read_bytes() == index
    # A provider profile was asked for, and nothing was called.
    assert await count(database, "invocations") == 0
    found = await runs.read(database, said["run"])
    assert found is not None and found["configuration"]["collaboration"] == "claude"
    assert found["configuration"]["budget"] == "25" and found["configuration"]["depth"] == "deep"

    plain = with_no_terminal(["ingest", "status"], shell, shop)
    assert plain.code == 0 and "state: published" in plain.printed
    shown = with_no_terminal(["ingest", "report", "--run", said["run"]], shell, shop)
    assert shown.code == 0 and "Readiness has not been assessed" in shown.printed
    resumed = with_no_terminal(["ingest", "--resume", said["run"]], shell, shop)
    assert resumed.code == 0 and "published" in resumed.printed

    refused = with_no_terminal(["ingest", ".", "--verify", "safe", "--json"], shell, shop)
    assert (refused.code, json.loads(refused.out)["exit"]) == (2, 2)
    run(shop, "commit", "-q", "--allow-empty", "-m", "moved")
    conflict = with_no_terminal(["ingest", "resume", said["run"], "--json"], shell, shop)
    assert (conflict.code, json.loads(conflict.out)["status"]) == (7, "conflict")
    os.rename(shop / ".relay", shop / "kept-aside")
    os.symlink(shop.parent, shop / ".relay")
    boundary = with_no_terminal(["ingest", ".", "--json"], shell, shop)
    assert (boundary.code, json.loads(boundary.out)["exit"]) == (5, 5)
    os.unlink(shop / ".relay")
    away = {**shell, "RELAY_DATABASE_URL": "postgresql://relay:relay@127.0.0.1:1/relay"}
    failed = with_no_terminal(["ingest", ".", "--json"], away, shop)
    assert (failed.code, json.loads(failed.out)["status"]) == (4, "failed"), failed.printed
    helped = with_no_terminal(["ingest", "--help"], shell, shop)
    assert " ".join(projections.SENSITIVE_SENTENCE.split()) in " ".join(helped.printed.split())

    # Forgetting is the Product Owner's, with their passphrase.
    await authority.set_first(database, PASSPHRASE)
    wrong = at_a_terminal(["ingest", "forget", said["run"]], ["not the passphrase"], shell, shop)
    assert wrong.code == 2 and await count(database, "ingest_kept") == 1
    forgotten = at_a_terminal(["ingest", "forget", said["run"]], [PASSPHRASE], shell, shop)
    assert forgotten.code == 0, forgotten.printed
    assert "kept" in forgotten.shown and await count(database, "ingest_kept") == 0


async def test_the_project_is_the_one_the_snapshot_was_pinned_for(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-1-B1.5: a branch changed after the project was told; and two trunks at one commit."""
    await register(database, "release", shop, trunk="release")
    asked = runs.Asked(shop)
    source = await runs.source_of(database, asked)
    run(shop, "checkout", "-q", "-b", "release")

    with pytest.raises(runs.Conflict, match="was on main when its project was told"):
        runs.pin(asked, source)

    run(shop, "checkout", "-q", "main")
    interrupted = await recorded_only(database, shop)
    run(shop, "checkout", "-q", "release")  # the same commit, and another project's trunk
    with pytest.raises(runs.Conflict, match="is of shop on main") as refused:
        await runs.resume(database, interrupted, shop)
    assert refused.value.code == 7 and not (shop / ".relay").exists()
    assert "ingest.completed" not in await events(database)
    theirs = await runs.start(database, runs.Asked(shop))
    assert theirs.summary["project"] == "release"


async def test_another_directory_at_the_checkouts_path_is_not_read_or_written(
    database: AsyncConnectionPool, shop: Path, tmp_path: Path
) -> None:
    """I-1-B1.6."""
    asked = runs.Asked(shop, include_dirty=True)
    source = await runs.source_of(database, asked)
    impostor = tmp_path / "impostor"
    impostor.mkdir()
    other = make_repository(impostor)
    (other / "private.py").write_text("PRIVATE = 'of another checkout'\n")
    os.rename(shop, tmp_path / "the-real-shop")
    os.rename(other, shop)

    with pytest.raises(runs.Conflict, match="no longer the directory"):
        runs.pin(asked, source)
    with pytest.raises(projections.Boundary):
        projections.Place(shop, source.identity)

    assert not (shop / ".relay").exists() and await count(database, "ingest_kept") == 0


async def test_a_manifest_written_and_not_recorded_is_still_known_for_relays(
    database: AsyncConnectionPool, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-1-B1.7: the file is in place, the record of it failed, and a different run
    comes next; and an edit made while the file is being replaced is kept."""
    first = await runs.start(database, runs.Asked(shop))
    real = projections.advance

    def written_then_killed(*given: Any) -> str | None:
        real(*given)
        raise OSError("killed after the rename")

    monkeypatch.setattr(projections, "advance", written_then_killed)
    with pytest.raises(OSError, match="killed after the rename"):
        await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections, "advance", real)
    second = await runs.latest_of(database, "shop")
    manifest = shop / ".relay/ingest/manifest.yaml"
    assert f'run: "{second}"' in manifest.read_text()
    async with database.connection() as connection:
        row = await (await connection.execute("SELECT run_id FROM ingest_latest")).fetchone()
    assert row is not None and str(row["run_id"]) == first.run  # the record is behind the file

    third = await runs.start(database, runs.Asked(shop))

    assert third.notes == [] and f'run: "{third.run}"' in manifest.read_text()

    # A person saves an edit between Relay's look at the file and its replacement.
    exchange = projections.exchange
    seen = []

    def edited_meanwhile(held: int, one: str, other: str) -> None:
        if not seen:
            manifest.write_text("my own manifest\n")
        seen.append(manifest.exists())
        exchange(held, one, other)
        seen.append(manifest.exists())

    monkeypatch.setattr(projections, "exchange", edited_meanwhile)
    fourth = await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections, "exchange", exchange)

    assert manifest.read_text() == "my own manifest\n"
    assert [note for note in fourth.notes if "does not show this run" in note]
    assert sorted(each.name for each in (shop / ".relay/ingest").iterdir()) == [
        "manifest.yaml",
        "runs",
    ]
    async with database.connection() as connection:
        row = await (await connection.execute("SELECT run_id FROM ingest_latest")).fetchone()
    assert row is not None and str(row["run_id"]) == third.run
    assert seen == [True, True, True, True]  # there before and after each exchange

    # A reader finds a whole manifest at every step of an ordinary replacement, and
    # after an interruption at the step where the old one comes out (I-1-B3.5).
    manifest.write_bytes((shop / f".relay/ingest/runs/{third.run}/manifest.yaml").read_bytes())
    unlink, read = os.unlink, []

    def watched_unlink(path: Any, **more: Any) -> None:
        read.append(manifest.read_bytes())
        unlink(path, **more)
        read.append(manifest.read_bytes())

    def interrupted(held: int, one: str, other: str) -> None:
        exchange(held, one, other)
        read.append(manifest.read_bytes())
        raise KeyboardInterrupt

    monkeypatch.setattr(projections, "exchange", interrupted)
    with pytest.raises(KeyboardInterrupt):
        await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections, "exchange", exchange)
    killed = await runs.latest_of(database, "shop")
    assert f'run: "{killed}"' in manifest.read_text()
    monkeypatch.setattr(projections.os, "unlink", watched_unlink)
    fifth = await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections.os, "unlink", unlink)
    assert fifth.notes == [] and f'run: "{fifth.run}"' in manifest.read_text()
    assert read and all(each.startswith(b"# Written by Relay Ingest") for each in read)
    assert sorted(each.name for each in (shop / ".relay/ingest").iterdir()) == [
        "manifest.yaml",
        "runs",
    ]

    # What an interrupted advance left out: removed if Relay's; a person's is kept
    # beside the name.
    aside = shop / ".relay/ingest/.manifest.yaml.abc.aside"
    aside.write_bytes((shop / f".relay/ingest/runs/{third.run}/manifest.yaml").read_bytes())
    edited = shop / ".relay/ingest/.manifest.yaml.def.aside"
    edited.write_text("an edit that was taken out\n")
    sixth = await runs.start(database, runs.Asked(shop))
    assert not aside.exists() and not edited.exists()
    assert f'run: "{sixth.run}"' in manifest.read_text()
    kept = [
        each
        for each in (shop / ".relay/ingest").iterdir()
        if each.name.startswith("manifest.yaml.edited-")
    ]
    assert len(kept) == 1 and kept[0].read_text() == "an edit that was taken out\n"


async def test_the_report_names_what_an_operator_looks_for(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """I-1-B1.9."""
    (shop / ".github" / "workflows").mkdir(parents=True)
    (shop / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    (shop / "Makefile").write_text("check:\n\ttrue\n")
    (shop / "uv.lock").write_text("version = 1\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "ci and build")

    done = await runs.start(database, runs.Asked(shop))
    report = (shop / f".relay/ingest/runs/{done.run}/report.md").read_text()

    for title, path in (
        ("## Manifests", "- `pyproject.toml`"),
        ("## Lockfiles", "- `uv.lock`"),
        ("## Build files", "- `Makefile`"),
        ("## Continuous integration", "- `.github/workflows/ci.yml`"),
        ("## Directories that hold tests", "- `billing/tests`"),
    ):
        assert report.index(title) < report.index(path)
    assert await runs.report(database, done.run) == report


async def test_what_the_command_refuses_and_what_a_project_keeps_out(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-1-B1.1, B1.2, B1.8, B1.10, at the command."""
    (shop / ".relay").mkdir()
    (shop / ".relay" / "sensitive-files").write_text("customers-*.csv\n")
    (shop / "customers-2026.csv").write_text("name,card\n")
    (shop / "ledger.txt").write_text("private ledger\n")
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.5\n")
    run(shop, "add", "billing/vat.py")  # staged, and nothing unstaged

    none = with_no_terminal(
        ["ingest", ".", "--include-dirty", "--max-files", "0", "--json"], shell, shop
    )
    said = json.loads(none.out)
    assert (none.code, said["summary"]["paths"], said["summary"]["bytes_kept"]) == (0, 0, 0)
    assert await count(database, "ingest_kept") == 0

    ran = with_no_terminal(
        ["ingest", ".", "--include-dirty", "--sensitive", "ledger.*", "--json"], shell, shop
    )
    done = json.loads(ran.out)
    assert ran.code == 0, ran.printed
    found = await runs.read(database, done["run"])
    assert found is not None
    rows = {each["path"]: each for each in found["rows"]}
    assert (rows["billing/vat.py"]["version"], rows["billing/vat.py"]["state"]) == (
        "working",
        "classified",
    )
    async with database.connection() as connection:
        kept = await (
            await connection.execute(
                "SELECT k.bytes FROM ingest_kept k JOIN ingest_kept_of o USING (digest) "
                "WHERE o.run_id = %s AND o.path = 'billing/vat.py'",
                (found["run_id"],),
            )
        ).fetchone()
        everything = await (await connection.execute("SELECT bytes FROM ingest_kept")).fetchall()
    assert kept is not None and bytes(kept["bytes"]).endswith(b"1.5\n")
    assert rows["customers-2026.csv"]["state"] == rows["ledger.txt"]["state"] == "omitted"
    assert not [
        each
        for each in everything
        if b"card" in bytes(each["bytes"]) or b"ledger" in bytes(each["bytes"])
    ]
    assert {"customers-*.csv", "ledger.*"} <= set(found["configuration"]["sensitive"])
    plain = await runs.start(database, runs.Asked(shop))
    other = await runs.read(database, plain.run)
    assert other is not None and other["configuration_hash"] != found["configuration_hash"]

    dry = with_no_terminal(["ingest", ".", "--dry-run", "--include-dirty"], shell, shop)
    assert "copy the bytes read into Relay's store" in dry.printed
    assert projections.SENSITIVE_SENTENCE in dry.printed

    # Options that mean nothing to what was asked: refused, and nothing done.
    interrupted = await recorded_only(database, shop)
    resumed = with_no_terminal(
        ["ingest", "resume", interrupted, "--dry-run", "--json"], shell, shop
    )
    assert (resumed.code, json.loads(resumed.out)["status"]) == (2, "refused")
    assert "--dry-run" in json.loads(resumed.out)["message"]
    assert not (shop / f".relay/ingest/runs/{interrupted}").exists()
    await authority.set_first(database, PASSPHRASE)
    forgetting = at_a_terminal(
        ["ingest", "forget", done["run"], "--dry-run"], [PASSPHRASE], shell, shop
    )
    assert forgetting.code == 2 and "passphrase" not in forgetting.shown.lower()
    assert await count(database, "ingest_kept_of") == 1
    for wrong in (
        ["--max-files", "bad"],
        ["--verify"],
        ["--no-such-option"],
        ["--max-files", "-1"],
    ):
        answered = with_no_terminal(["ingest", ".", "--json", *wrong], shell, shop)
        assert (answered.code, json.loads(answered.out)["exit"]) == (2, 2), wrong
        assert json.loads(answered.out)["schema"] == "relay.ingest.status/1"
    assert with_no_terminal(["ingest", "status", "--scope", "billing"], shell, shop).code == 2


async def test_an_earlier_run_resumed_does_not_take_the_manifest_back_from_a_later(
    database: AsyncConnectionPool, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-1-B2.6: A is recorded as latest; B's manifest is in place and its record was
    lost; A is resumed."""
    first = await runs.start(database, runs.Asked(shop))
    real = projections.advance

    def written_then_killed(*given: Any) -> str | None:
        real(*given)
        raise OSError("killed after the rename")

    monkeypatch.setattr(projections, "advance", written_then_killed)
    with pytest.raises(OSError):
        await runs.start(database, runs.Asked(shop))
    monkeypatch.setattr(projections, "advance", real)
    second = await runs.latest_of(database, "shop")
    manifest = shop / ".relay/ingest/manifest.yaml"
    assert f'run: "{second}"' in manifest.read_text()

    resumed = await runs.resume(database, first.run, shop)

    assert resumed.notes == [] and f'run: "{second}"' in manifest.read_text()
    async with database.connection() as connection:
        row = await (await connection.execute("SELECT run_id FROM ingest_latest")).fetchone()
    assert row is not None and str(row["run_id"]) == second  # and the record caught up
    assert (await events(database)).count("ingest.completed") == 2


async def test_a_resume_is_refused_where_another_projects_checkout_has_taken_the_path(
    database: AsyncConnectionPool, tmp_path: Path
) -> None:
    """I-1-B2.7: a fork, at the same commit and on the same branch, at the run's path.
    Both projects are registered by their remotes, as `relay init` registers them."""
    here = make_repository(tmp_path).resolve()
    alpha, beta = tmp_path / "alpha.git", tmp_path / "beta.git"
    for bare in (alpha, beta):
        run(tmp_path, "clone", "-q", "--bare", str(here), str(bare))
    run(here, "remote", "add", "origin", str(alpha))
    await register(database, "alpha", alpha)
    await register(database, "beta", beta)
    interrupted = await recorded_only(database, here)
    fork = tmp_path / "fork"
    run(tmp_path, "clone", "-q", str(beta), str(fork))
    assert git.head(fork).commit == git.head(here).commit and git.head(fork).branch == "main"
    os.rename(here, tmp_path / "the-real-one")
    os.rename(fork, here)

    with pytest.raises(runs.Conflict, match="cannot be resumed here") as refused:
        await runs.resume(database, interrupted, here)

    assert refused.value.code == 7 and not (here / ".relay").exists()
    assert "ingest.completed" not in await events(database, "alpha")
    os.rename(here, tmp_path / "fork-again")
    os.rename(tmp_path / "the-real-one", here)
    assert (await runs.resume(database, interrupted, here)).summary["project"] == "alpha"


async def test_rules_that_cannot_be_read_stop_the_run_and_what_is_deleted_is_not_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-1-B2.3 and I-1-B2.8, at the command."""
    (shop / "Makefile").write_text("check:\n\ttrue\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "a build file")
    (shop / "Makefile").unlink()
    (shop / "billing" / "tests" / "test_vat.py").unlink()
    (shop / "customers.csv").write_text("name,card\n")
    (shop / ".relay").mkdir()
    rules = shop / ".relay" / "sensitive-files"
    rules.write_text("customers.csv\n")
    os.chmod(rules, 0)

    for more in ([], ["--dry-run"]):
        refused = with_no_terminal(["ingest", ".", "--include-dirty", "--json", *more], shell, shop)
        said = json.loads(refused.out)
        assert (refused.code, said["exit"]) == (5, 5), refused.printed
        assert ".relay/sensitive-files" in said["message"]
    assert (
        await count(database, "ingestion_runs") == 0 and await count(database, "ingest_kept") == 0
    )
    os.chmod(rules, 0o644)

    ran = with_no_terminal(["ingest", ".", "--include-dirty", "--json"], shell, shop)
    done = json.loads(ran.out)
    assert ran.code == 0, ran.printed
    report = (shop / f".relay/ingest/runs/{done['run']}/report.md").read_text()
    assert "## Build files" not in report and "## Directories that hold tests" not in report
    assert "`Makefile`: absent" in report and "`billing/tests/test_vat.py`: absent" in report
    assert await runs.report(database, done["run"]) == report
    assert await count(database, "ingest_kept") == 0  # the customers file was kept out


async def test_what_relay_could_not_look_at_is_not_said_to_be_gone(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-1-B3.2, B3.3, B3.4 and B3.6, at the command."""
    # A checkout made inside a directory the commit has.
    inner = shop / "web"
    run(inner, "init", "-q", "-b", "main")
    (inner / "theirs.py").write_text("THEIRS = 'of the inner repository'\n")
    (inner / "app.ts").write_text("export const app = 'changed inside';\n")
    # A directory that cannot be entered, with a changed file in it.
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.7\n")
    run(shop, "add", "billing/vat.py")
    os.chmod(shop / "billing", 0)
    try:
        ran = with_no_terminal(["ingest", ".", "--include-dirty", "--json"], shell, shop)
    finally:
        os.chmod(shop / "billing", 0o755)
    done = json.loads(ran.out)
    assert ran.code == 0, ran.printed
    found = await runs.read(database, done["run"])
    assert found is not None
    rows = {each["path"]: each for each in found["rows"]}
    assert rows["billing/vat.py"]["state"] == "omitted"
    assert "could not be looked at" in rows["billing/vat.py"]["reason"]
    assert [each["directory"] for each in found["gaps"]] == ["billing", "billing/tests"]
    assert "could not be opened" in found["gaps"][0]["reason"]
    assert (
        rows["web/app.ts"]["state"] == "omitted"
        and "nested repository" in rows["web/app.ts"]["reason"]
    )
    assert "web/theirs.py" not in rows
    assert [each["path"] for each in found["dirty"] if each["change"] == "nested repository"] == [
        "web"
    ]
    assert await count(database, "ingest_kept") == 0
    shutil.rmtree(inner / ".git")
    run(shop, "reset", "-q", "--hard")
    (inner / "theirs.py").unlink()

    # A child of what was a file, asked for by scope.
    (shop / "run").unlink()
    (shop / "run").mkdir()
    (shop / "run" / "main.py").write_text("MAIN = 1\n")
    for scope in ("run/main.py", "run/*"):
        scoped = with_no_terminal(
            ["ingest", ".", "--include-dirty", "--scope", scope, "--json"], shell, shop
        )
        said = json.loads(scoped.out)["summary"]
        assert (scoped.code, said["paths"], said["coverage"]) == (0, 1, {"classified": 1}), scope
        assert said["bytes_kept"] == len(b"MAIN = 1\n")
    shutil.rmtree(shop / "run")
    run(shop, "checkout", "-q", "--", "run")

    # A name that is not UTF-8, in the commit, beside ordinary files.
    blob = run(shop, "hash-object", "-w", "pyproject.toml")
    subprocess.run(  # noqa: ASYNC221
        [b"git", b"-C", os.fsencode(shop), b"update-index", b"--add", b"--cacheinfo",
         b"100644," + blob.encode() + b",caf\xe9.py"],
        env=ENVIRONMENT, check=True,
    )  # fmt: skip
    run(shop, "commit", "-q", "-m", "a name that is not UTF-8")
    odd = with_no_terminal(["ingest", ".", "--json"], shell, shop)
    said = json.loads(odd.out)
    assert (odd.code, said["status"]) == (0, "completed"), odd.printed
    assert said["summary"]["not_listed"] == 1
    report = await runs.report(database, said["run"])
    assert "a name here is not UTF-8, and is not inventoried: caf\\xe9.py" in report
    assert "`pyproject.toml`" in report
