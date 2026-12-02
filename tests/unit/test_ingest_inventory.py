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
    # A directory with nothing tracked in it is entered, since working files are read.
    assert set(taken.kept_by_path) == {"billing/vat.py", "notes.txt", "scratch/a.py"}
    # Every path the clean commit had is still there once, and the new ones once.
    assert set(rows) == set(clean) | {
        "notes.txt", ".env.local", "web/settings.pem", "locked.py", "scratch/a.py",
    }  # fmt: skip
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
    """I-2.6, I-1-B1.6: the open itself refuses, whatever was checked before it; and the
    root is the directory that was resolved, not whatever is at its path now."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "app.ts").write_text("export const stolen = 1;\n")
    identity = inventory.identity_of(repository)
    held = inventory.open_root(repository, identity)
    try:
        assert inventory._read_inside(held, "web/app.ts", 1000)[0] == b"export const app = 1;\n"
        os.rename(repository / "web", repository / "web-moved")
        os.symlink(outside, repository / "web")
        with pytest.raises(OSError):
            inventory._read_inside(held, "web/app.ts", 1000)
        os.symlink(outside / "app.ts", repository / "direct.ts")
        with pytest.raises(OSError):
            inventory._read_inside(held, "direct.ts", 1000)
        # The checkout itself replaced at its path: what was held is still what is read.
        os.rename(repository, tmp_path / "the-real-one")
        os.rename(outside, repository)
        assert inventory._read_inside(held, "pyproject.toml", 1000)[0].startswith(b"[project]")
        with pytest.raises(OSError):
            inventory._read_inside(held, "app.ts", 1000)
    finally:
        os.close(held)
    with pytest.raises(inventory.Moved):
        inventory.open_root(repository, identity)
    with pytest.raises(inventory.Moved):
        inventory.take(repository, "0" * 40, identity=identity)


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


def test_what_is_staged_is_the_working_version_too_when_dirty_content_is_included(
    repository: Path,
) -> None:
    """I-1-B1.1: a staged edit, a staged addition, a staged deletion, and a staged
    deletion with another file put at the same path."""
    commit = git.head(repository).commit
    (repository / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.5\n")
    (repository / "added.py").write_text("ADDED = 1\n")
    (repository / "newdir").mkdir()
    (repository / "newdir" / "deep.py").write_text("DEEP = 1\n")
    run(repository, "rm", "-q", "README.md")
    run(repository, "rm", "-q", "--cached", "run")
    (repository / "run").write_text("#!/bin/sh\necho replaced\n")
    run(repository, "add", "billing/vat.py", "added.py", "newdir/deep.py")

    by_default = inventory.take(repository, commit)
    taken = inventory.take(repository, commit, include_dirty=True)
    rows = by_path(taken)

    # By default: the commit's versions, and nothing the commit does not have.
    assert "added.py" not in by_path(by_default) and "newdir/deep.py" not in by_path(by_default)
    assert by_path(by_default)["README.md"].version == "commit"
    assert {each.path: each.change for each in by_default.dirty} == {
        "README.md": "staged", "added.py": "staged", "billing/vat.py": "staged",
        "newdir/deep.py": "staged", "run": "staged",
    }  # fmt: skip
    # Included: what is in the working tree now.
    edited = rows["billing/vat.py"]
    assert edited.version == "working" and taken.kept[
        edited.content.removeprefix("sha256:")
    ].endswith(b"1.5\n")
    assert (rows["added.py"].version, rows["added.py"].state) == ("working", "classified")
    assert rows["newdir/deep.py"].state == "classified"
    assert (rows["README.md"].version, rows["README.md"].state) == ("working", "absent")
    replaced = rows["run"]
    assert (replaced.version, replaced.language) == ("working", "shell")
    # One entry a path in what Git said, whatever was done at it.
    assert len({each.path for each in taken.dirty}) == len(taken.dirty) == 5
    assert "read and kept" in {each.path: each for each in taken.dirty}["run"].working


def test_no_limit_is_passed_by_a_working_file(repository: Path) -> None:
    """I-1-B1.2: with no file allowed, nothing is opened and nothing kept, changed or
    untracked; and the bytes read for classification are one allowance."""
    commit = git.head(repository).commit
    (repository / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.5\n")
    (repository / "notes.py").write_text("NOTE = 1\n")

    none = inventory.take(repository, commit, include_dirty=True, limits=Limits(files=0))

    assert none.rows == [] and none.kept == {} and none.read == 0
    assert [each.what for each in none.gaps] == ["unexamined"]
    assert "limit of 0 files" in none.gaps[0].reason
    assert {each.path: each.working for each in none.dirty}["billing/vat.py"].startswith("not read")

    # The same where a working file is the first path the limit meets.
    only = inventory.take(
        repository,
        commit,
        include_dirty=True,
        limits=Limits(files=0),
        scopes=("billing/vat.py", "notes.py"),
    )
    assert only.rows == [] and only.kept == {} and only.read == 0 and len(only.gaps) == 1

    tight = inventory.take(repository, commit, include_dirty=True, limits=Limits(read=5))
    rows = by_path(tight)
    assert tight.kept == {} and tight.read <= 5
    assert rows["notes.py"].state == "omitted" and "bytes read" in rows["notes.py"].reason
    # In path order: the limit falls where the order says, whatever version a path is of.
    two = inventory.take(repository, commit, include_dirty=True, limits=Limits(files=2))
    everything = sorted(
        by_path(inventory.take(repository, commit, include_dirty=True)), key=os.fsencode
    )
    assert [each.path for each in two.rows] == everything[:2]
    assert everything[2] in two.gaps[0].reason


def test_only_the_directory_reached_is_looked_into_for_what_is_untracked(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-1-B1.3: untracked files are found a directory at a time; a component that is
    untracked whole supplies its files when dirty content is included, and is said to
    have been left when it is not."""
    commit = git.head(repository).commit
    (repository / "component" / "inner").mkdir(parents=True)
    (repository / "component" / "a.py").write_text("A = 1\n")
    (repository / "component" / "inner" / "b.py").write_text("B = 1\n")
    (repository / "component" / ".env").write_text("SECRET=1\n")
    (repository / "build").mkdir()
    (repository / "build" / "out.js").write_text("ignored\n")
    asked = []
    real = git.ignored
    monkeypatch.setattr(
        git, "ignored", lambda root, paths: asked.append(sorted(paths)) or real(root, paths)
    )

    left = inventory.take(repository, commit, scopes=("component",))

    assert left.rows == []
    assert [(each.path, each.change) for each in left.dirty] == [
        ("component", "untracked directory")
    ]
    assert asked == [[".env", "build", "component"]] or asked == [["build", "component"]]
    asked.clear()

    taken = inventory.take(repository, commit, scopes=("component",), include_dirty=True)

    assert sorted(by_path(taken)) == ["component/a.py", "component/inner/b.py"]
    # Asked about the root, the component and the directory in it, and nowhere else.
    assert len(asked) == 3 and not [
        paths for paths in asked if any("billing" in each for each in paths)
    ]
    assert not [each for each in taken.kept.values() if b"SECRET" in each or b"ignored" in each]


def test_a_project_adds_its_own_sensitive_names(repository: Path) -> None:
    """I-1-B1.10."""
    (repository / ".relay").mkdir()
    (repository / ".relay" / "sensitive-files").write_text("# ours\ncustomers-*.csv\nlocal/*\n")
    (repository / "customers-2026.csv").write_text("name,card\n")
    (repository / "local").mkdir()
    (repository / "local" / "notes.py").write_text("LOCAL = 1\n")
    (repository / "fine.py").write_text("FINE = 1\n")
    rules = inventory.project_rules(repository)
    assert rules == ("customers-*.csv", "local/*")

    taken = inventory.take(
        repository,
        git.head(repository).commit,
        include_dirty=True,
        sensitive=inventory.SENSITIVE + rules,
    )
    rows = by_path(taken)

    assert rows["customers-2026.csv"].state == rows["local/notes.py"].state == "omitted"
    assert set(taken.kept_by_path) == {"fine.py"}
    os.symlink("/etc/passwd", repository / ".relay" / "linked")
    (repository / ".relay" / "sensitive-files").unlink()
    os.symlink("/etc/passwd", repository / ".relay" / "sensitive-files")
    # There, and not usable: a refusal, never "no rules" (I-1-B2.3).
    with pytest.raises(inventory.RulesUnusable, match="sensitive-files"):
        inventory.project_rules(repository)
    (repository / ".relay" / "sensitive-files").unlink()
    (repository / ".relay" / "sensitive-files").write_text("x\n" * 40_000)
    with pytest.raises(inventory.RulesUnusable, match="larger than"):
        inventory.project_rules(repository)
    (repository / ".relay" / "sensitive-files").write_text("ok-*\n")
    os.chmod(repository / ".relay" / "sensitive-files", 0)
    with pytest.raises(inventory.RulesUnusable, match="could not be read"):
        inventory.project_rules(repository)
    os.chmod(repository / ".relay" / "sensitive-files", 0o644)
    (repository / ".relay" / "sensitive-files").unlink()
    assert inventory.project_rules(repository) == ()


def test_a_file_become_a_directory_and_a_directory_become_a_file(repository: Path) -> None:
    """I-1-B2.1, staged and not."""
    commit = git.head(repository).commit
    # A file becomes a directory, with a staged file in it and an untracked one.
    (repository / "run").unlink()
    (repository / "run").mkdir()
    (repository / "run" / "main.py").write_text("MAIN = 1\n")
    (repository / "run" / "loose.py").write_text("LOOSE = 1\n")
    run(repository, "rm", "-q", "--cached", "run")
    run(repository, "add", "run/main.py")
    # A directory becomes a file, staged.
    run(repository, "rm", "-q", "-r", "web")
    (repository / "web").write_text("#!/bin/sh\necho now a file\n")
    run(repository, "add", "web")
    # A directory becomes a file, and nothing staged.
    import shutil

    shutil.rmtree(repository / "billing" / "tests")
    (repository / "billing" / "tests").write_text("no longer a directory\n")

    taken = inventory.take(repository, commit, include_dirty=True)
    rows = by_path(taken)

    assert (rows["run"].state, rows["run"].reason) == ("absent", "a directory is at its path now")
    for path, text in (("run/main.py", b"MAIN = 1\n"), ("run/loose.py", b"LOOSE = 1\n")):
        assert (rows[path].version, rows[path].state) == ("working", "classified")
        assert taken.kept[rows[path].content.removeprefix("sha256:")] == text
    assert rows["web"].version == "working" and rows["web"].language == "shell"
    assert taken.kept[rows["web"].content.removeprefix("sha256:")].endswith(b"now a file\n")
    assert rows["web/app.ts"].state == "absent"
    assert (
        rows["billing/tests"].state == "classified" and rows["billing/tests"].version == "working"
    )
    assert rows["billing/tests/test_vat.py"].state == "absent"
    said = {each.path: each.working for each in taken.dirty}
    assert not [each for each in said.values() if "limit" in each] and taken.gaps == []
    assert len(said) == len(taken.dirty)
    # By default all of it is still the commit's.
    plain = by_path(inventory.take(repository, commit))
    assert all(each.version == "commit" for each in plain.values()) and "run/main.py" not in plain


def test_an_ignored_file_put_where_a_tracked_one_was_is_not_opened(repository: Path) -> None:
    """I-1-B2.2."""
    commit = git.head(repository).commit
    (repository / "local.cfg").write_text("committed\n")
    run(repository, "add", "local.cfg")
    run(repository, "commit", "-q", "-m", "a tracked settings file")
    commit = git.head(repository).commit
    (repository / ".gitignore").write_text(".env\nbuild/\nlocal.cfg\n")
    run(repository, "rm", "-q", "--cached", "local.cfg")
    (repository / "local.cfg").write_text("PASSWORD=ignored-now\n")

    taken = inventory.take(repository, commit, include_dirty=True)
    row = by_path(taken)["local.cfg"]

    assert (row.state, row.reason) == ("omitted", "Git ignores it: not opened, and not kept")
    assert "local.cfg" not in taken.kept_by_path
    assert not [each for each in taken.kept.values() if b"ignored-now" in each]


def test_a_repository_inside_an_untracked_directory_is_named_and_not_entered(
    repository: Path, tmp_path: Path
) -> None:
    """I-1-B2.4: a checkout of its own, and a linked work tree with a `.git` file."""
    commit = git.head(repository).commit
    (repository / "vendor" / "deep").mkdir(parents=True)
    (repository / "vendor" / "ours.py").write_text("OURS = 1\n")
    inner = repository / "vendor" / "theirs"
    inner.mkdir()
    (inner / "secret.py").write_text("THEIRS = 'another repository'\n")
    run(inner, "init", "-q", "-b", "main")
    run(inner, "add", "-A")
    run(inner, "commit", "-q", "-m", "inner")
    run(inner, "worktree", "add", "-q", "--detach", str(repository / "vendor" / "deep" / "linked"))
    assert (repository / "vendor" / "deep" / "linked" / ".git").is_file()

    for include in (True, False):
        taken = inventory.take(repository, commit, include_dirty=include, scopes=("vendor",))
        nested = [each.path for each in taken.dirty if each.change == "nested repository"]
        assert not [each for each in taken.kept.values() if b"another repository" in each]
        assert not [each for each in by_path(taken) if "theirs" in each or "linked" in each]
        if include:
            assert nested == ["vendor/deep/linked", "vendor/theirs"]
            assert sorted(by_path(taken)) == ["vendor/ours.py"]
        else:
            assert [each.path for each in taken.dirty] == ["vendor"]


def test_a_filter_inspection_that_fails_stops_the_status(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-1-B2.5: a failure is not "no filters"; and a filter named while status ran."""
    assert git._filters(repository) == []
    real = git._run

    def failing(root: Path, *asked: str, **more: object) -> bytes:
        if asked[:1] == ("config",):
            raise git.GitFailed("git could not be run: timed out")
        return real(root, *asked, **more)  # type: ignore[arg-type]

    monkeypatch.setattr(git, "_run", failing)
    with pytest.raises(git.GitFailed, match="timed out"):
        git.changed(repository)
    answers = [[], ["spy"]]
    monkeypatch.setattr(git, "_run", real)
    monkeypatch.setattr(git, "_filters", lambda root: answers.pop(0) if answers else ["spy"])
    with pytest.raises(git.GitFailed, match="filter configuration changed"):
        git.changed(repository)
