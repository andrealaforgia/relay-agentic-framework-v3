"""Ingest, slice I-1: the inventory of a snapshot. Every path in scope is one row, of one
version, in one state; what differs in the working tree is recorded apart; and a limit
leaves a gap that says so."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from relay.ingest import git, inventory
from relay.ingest.inventory import Limits
from tests.ingest_repository import make_repository, run


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path)


def by_path(taken: inventory.Taken) -> dict[str, inventory.Row]:
    assert len({each.path for each in taken.rows}) == len(taken.rows)  # each path once
    return {each.path: each for each in taken.rows}


def test_a_clean_commit_is_inventoried_from_its_objects_each_path_once(
    repository: Path,
) -> None:
    commit = git.head(repository).commit
    before = sorted(str(each) for each in repository.rglob("*") if ".git/" not in str(each))

    taken = inventory.take(repository, commit)
    rows = by_path(taken)

    assert list(rows) == sorted(rows, key=os.fsencode)
    assert (rows["billing/vat.py"].state, rows["billing/vat.py"].kind) == ("classified", "source")
    assert (
        rows["billing/vat.py"].content.startswith("git:")
        and rows["billing/vat.py"].version == "commit"
    )
    assert rows["billing/tests/test_vat.py"].kind == "test"
    assert (rows["run"].kind, rows["run"].language, rows["run"].decided_by) == (
        "source", "python", "its first line",
    )  # fmt: skip
    assert (rows["logo.png"].state, rows["logo.png"].kind) == ("metadata only", "binary")
    link = rows["escape"]
    assert (link.state, link.kind, link.link_target) == ("metadata only", "symlink", "/etc/passwd")
    assert "not followed" in link.reason
    assert taken.dirty == [] and taken.gaps == [] and taken.kept == {}
    # Nothing of the repository was changed, and nothing outside it was read.
    assert sorted(str(each) for each in repository.rglob("*") if ".git/" not in str(each)) == before
    assert inventory.digest_of(taken.rows) == inventory.digest_of(
        inventory.take(repository, commit).rows
    )


def dirtied(root: Path) -> None:
    (root / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    (root / "README.md").unlink()
    (root / "notes.txt").write_text("an untracked note\n")
    (root / ".env.local").write_text("TOKEN=untracked-secret\n")
    (root / "web" / "settings.pem").write_text("-----BEGIN KEY-----\n")
    run(root, "add", "-N", "web/settings.pem")  # tracked, with content only on disk
    (root / "scratch").mkdir()
    (root / "scratch" / "a.py").write_text("x = 1\n")
    (root / "locked.py").write_text("y = 2\n")
    os.chmod(root / "locked.py", 0)


def test_by_default_the_inventory_is_of_the_commit_and_what_differs_is_recorded_apart(
    repository: Path,
) -> None:
    """D-30, I-2.3: nothing of the working tree is read; an edited file is one row, of the
    commit, and one entry of what Git says differs."""
    commit = git.head(repository).commit
    clean = by_path(inventory.take(repository, commit))
    dirtied(repository)

    taken = inventory.take(repository, commit)
    rows = by_path(taken)

    assert {path: (row.version, row.state, row.content) for path, row in rows.items()} == {
        path: (row.version, row.state, row.content) for path, row in clean.items()
    }
    said = {each.path: each for each in taken.dirty}
    assert (said["billing/vat.py"].change, said["README.md"].how) == ("unstaged", ".D")
    assert said["notes.txt"].change == "untracked"
    assert (
        said["scratch"].change == "untracked directory" and "not entered" in said["scratch"].working
    )
    assert all("not read" in each.working or "not entered" in each.working for each in taken.dirty)
    assert taken.kept == {} and "untracked-secret" not in str(taken)
    os.chmod(repository / "locked.py", 0o644)


def test_with_dirty_content_included_the_working_version_is_the_row_and_its_bytes_are_kept(
    repository: Path,
) -> None:
    """D-30, I-2.3, I-2.7, I-3.5: edited, deleted, unreadable, untracked, and sensitive
    whether tracked or not. Each path is still one row, and the totals reconcile."""
    commit = git.head(repository).commit
    clean = by_path(inventory.take(repository, commit))
    dirtied(repository)

    taken = inventory.take(repository, commit, include_dirty=True)
    rows = by_path(taken)

    edited = rows["billing/vat.py"]
    assert (edited.version, edited.state) == ("working", "classified")
    assert (
        taken.kept[edited.content.removeprefix("sha256:")]
        == b"def vat(net):\n    return net * 1.25\n"
    )
    assert (rows["README.md"].version, rows["README.md"].state) == ("working", "absent")
    assert (rows["notes.txt"].state, rows["notes.txt"].version) == ("classified", "working")
    assert rows["locked.py"].state == "omitted" and "could not be read" in rows["locked.py"].reason
    # Sensitive by name: not opened and not kept, tracked or not.
    for path in (".env.local", "web/settings.pem"):
        assert rows[path].state == "omitted" and "not opened, and not kept" in rows[path].reason
    assert not [each for each in taken.kept.values() if b"secret" in each or b"BEGIN KEY" in each]
    assert set(taken.kept_by_path) == {"billing/vat.py", "notes.txt"}
    # Every path the clean commit had is still there once, and the new ones once.
    assert set(rows) == set(clean) | {"notes.txt", ".env.local", "web/settings.pem", "locked.py"}
    unchanged = set(clean) - {"billing/vat.py", "README.md"}
    assert all(rows[path].version == "commit" for path in unchanged)
    os.chmod(repository / "locked.py", 0o644)


def test_a_link_in_the_working_tree_is_not_followed_out_of_the_checkout(
    repository: Path,
    tmp_path: Path,
) -> None:
    """I-2.6: an untracked link to a file outside, and a parent directory that is a link."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.py").write_text("PRIVATE = 'outside the checkout'\n")
    os.symlink(outside / "private.py", repository / "borrowed.py")
    (repository / "web" / "app.ts").write_text("export const app = 3;\n")
    commit = git.head(repository).commit
    # The parent of a changed file becomes a link to somewhere else, with a file of the
    # same name there.
    (outside / "app.ts").write_text("export const stolen = 1;\n")
    os.rename(repository / "web", repository / "web-moved")
    os.symlink(outside, repository / "web")

    taken = inventory.take(repository, commit, include_dirty=True)
    rows = by_path(taken)

    assert (
        rows["borrowed.py"].state == "omitted" and "could not be read" in rows["borrowed.py"].reason
    )
    assert not [each for each in taken.kept.values() if b"outside" in each or b"stolen" in each]
    assert "web/app.ts" not in taken.kept_by_path


def test_scopes_are_a_union_and_limits_leave_gaps_that_say_so(repository: Path) -> None:
    """I-1.5, I-2.4, I-3.2: a path selected twice is counted once; a file over the limit
    is not read; and the file limit stops the listing, with what was not listed said to
    be unexamined, its count not known."""
    commit = git.head(repository).commit

    scoped = inventory.take(repository, commit, scopes=("billing", "billing/tests", "*.md"))
    assert sorted(by_path(scoped)) == ["README.md", "billing/tests/test_vat.py", "billing/vat.py"]

    small = inventory.take(repository, commit, limits=Limits(largest=20))
    rows = by_path(small)
    assert (
        rows["billing/vat.py"].state == "metadata only"
        and "larger than 20" in rows["billing/vat.py"].reason
    )
    assert rows[".gitignore"].state == "classified"

    few = inventory.take(repository, commit, limits=Limits(files=3))
    assert len(few.rows) == 3 and few.gaps
    assert all("limit of 3 files" in each.reason for each in few.gaps)
    # It stopped asking: fewer directories were listed than the tree has.
    assert few.directories_listed < inventory.take(repository, commit).directories_listed

    budget = inventory.take(repository, commit, limits=Limits(read=40))
    states = {each.state for each in budget.rows}
    assert "unexamined" in states and budget.read <= 40

    (repository / "big.py").write_text("x = 1\n" * 100)
    (repository / "small.py").write_text("y = 2\n")
    kept = inventory.take(repository, commit, include_dirty=True, limits=Limits(kept=10))
    rows = by_path(kept)
    assert rows["big.py"].state == "omitted" and "bytes kept" in rows["big.py"].reason
    assert sum(len(each) for each in kept.kept.values()) <= 10


def test_relays_own_output_and_a_submodule_are_not_inventoried_or_entered(
    repository: Path,
    tmp_path: Path,
) -> None:
    inner = tmp_path / "library"
    inner.mkdir()
    (inner / "lib.py").write_text("z = 3\n")
    run(tmp_path, "init", "-q", "-b", "main", str(inner))
    run(inner, "add", "-A")
    run(inner, "commit", "-q", "-m", "inner")
    run(
        repository,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(inner),
        "vendor/library",
    )
    (repository / ".relay" / "ingest").mkdir(parents=True)
    (repository / ".relay" / "ingest" / "report.md").write_text("# an earlier report\n")
    run(repository, "add", "-A")
    run(repository, "commit", "-q", "-m", "with a submodule and relay's output")

    rows = by_path(inventory.take(repository, git.head(repository).commit))

    assert (rows["vendor/library"].kind, rows["vendor/library"].state) == ("submodule", "excluded")
    assert not [each for each in rows if each.startswith(("vendor/library/", ".relay"))]


def test_a_parent_directory_that_has_become_a_link_is_not_read_through(
    repository: Path, tmp_path: Path
) -> None:
    """I-2.6: the open itself refuses, whatever was checked before it."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "app.ts").write_text("export const stolen = 1;\n")
    assert inventory._read_inside(repository, "web/app.ts", 1000)[0] == b"export const app = 1;\n"
    os.rename(repository / "web", repository / "web-moved")
    os.symlink(outside, repository / "web")

    with pytest.raises(OSError):
        inventory._read_inside(repository, "web/app.ts", 1000)
    os.symlink(outside / "app.ts", repository / "direct.ts")
    with pytest.raises(OSError):
        inventory._read_inside(repository, "direct.ts", 1000)


def test_a_committed_file_of_a_sensitive_name_is_listed_and_not_read(repository: Path) -> None:
    """I-3.5: the rule is of the path, whatever its version."""
    (repository / "deploy").mkdir()
    (repository / "deploy" / ".env.production").write_text("#!/usr/bin/env python\nTOKEN=1\n")
    run(repository, "add", "-f", "deploy/.env.production")
    run(repository, "commit", "-q", "-m", "a committed settings file")

    taken = inventory.take(repository, git.head(repository).commit)
    row = by_path(taken)["deploy/.env.production"]

    assert (row.state, row.version) == ("metadata only", "commit")
    assert "sensitive-file rules: not read" in row.reason
    # Not read: its first line would have said it was a Python script.
    assert row.kind == "configuration" and row.language is None


def test_an_object_that_is_not_there_is_unavailable_and_is_not_fetched(
    repository: Path, tmp_path: Path
) -> None:
    """I-2.6: with a remote that has the object and promises it, nothing is fetched."""
    commit = git.head(repository).commit
    source = tmp_path / "source.git"
    run(tmp_path, "clone", "-q", "--bare", str(repository), str(source))
    wanted = next(
        each for each in git.listed(repository, commit, "billing") if each.path.endswith("vat.py")
    )
    (repository / ".git" / "objects" / wanted.oid[:2] / wanted.oid[2:]).unlink()
    run(repository, "remote", "add", "origin", f"file://{source}")
    run(repository, "config", "remote.origin.promisor", "true")
    run(repository, "config", "extensions.partialClone", "origin")

    with pytest.raises(git.Unavailable):
        git.blob(repository, wanted.oid, 100)
    row = by_path(inventory.take(repository, commit))["billing/vat.py"]

    assert row.state == "unexamined" and "was not fetched" in row.reason
    assert not (repository / ".git" / "objects" / wanted.oid[:2] / wanted.oid[2:]).exists()
    assert not list((repository / ".git" / "objects" / "pack").glob("*.pack"))
