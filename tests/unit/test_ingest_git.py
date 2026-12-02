"""Ingest, slice I-1: Git asked and never obeyed, and what a file is by its path and its
first bytes. Against a repository the test makes."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from relay.ingest import classify, git
from tests.ingest_repository import make_repository, run


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path)


def test_a_commits_tree_is_listed_a_directory_at_a_time_from_its_objects(
    repository: Path,
) -> None:
    at = git.head(repository)
    assert (
        at.branch == "main"
        and len(at.commit) == 40
        and git.root_of(repository / "web") == (repository.resolve())
    )

    top = git.listed(repository, at.commit)

    assert [each.path for each in top] == sorted(
        [
            ".gitignore",
            "README.md",
            "billing",
            "escape",
            "logo.png",
            "pyproject.toml",
            "run",
            "web",
        ],
        key=os.fsencode,
    )
    by_path = {each.path: each for each in top}
    assert (by_path["billing"].kind, by_path["billing"].size) == ("tree", None)
    assert by_path["escape"].is_symlink and by_path["escape"].kind == "blob"
    # The link's own content is its target: recorded, and never followed.
    assert git.blob(repository, by_path["escape"].oid, 100) == b"/etc/passwd"
    inside = git.listed(repository, at.commit, "billing")
    assert [each.path for each in inside] == ["billing/tests", "billing/vat.py"]
    assert git.blob(repository, inside[1].oid, 12) == b"def vat(net)"
    # The working tree is not what is read: a file changed on disk is as it was committed.
    (repository / "billing" / "vat.py").write_text("changed on disk\n")
    assert git.blob(repository, inside[1].oid, 12) == b"def vat(net)"
    with pytest.raises(git.Unavailable):
        git.blob(repository, "0" * 39 + "1", 10)
    with pytest.raises(git.NotARepository):
        git.root_of(repository.parent)


def test_what_differs_is_as_git_reports_it_and_asking_writes_nothing(repository: Path) -> None:
    """I-2.2: staged, unstaged, deleted, untracked and ignored; and the index is the same
    bytes after as before, though a tracked file was touched."""
    (repository / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    (repository / "web" / "app.ts").write_text("export const app = 2;\n")
    run(repository, "add", "web/app.ts")
    (repository / "README.md").unlink()
    (repository / "notes.txt").write_text("untracked\n")
    (repository / ".env").write_text("SECRET=1\n")  # ignored
    (repository / "scratch").mkdir()
    (repository / "scratch" / "a.py").write_text("x = 1\n")
    os.utime(repository / "pyproject.toml", (1, 1))  # touched, and unchanged
    index = (repository / ".git" / "index").read_bytes()

    differs = git.changed(repository)

    assert (repository / ".git" / "index").read_bytes() == index
    assert [(each.path, each.staged, each.unstaged) for each in differs] == [
        ("README.md", ".", "D"),
        ("billing/vat.py", ".", "M"),
        ("web/app.ts", "M", "."),
    ]
    staged = differs[2]
    assert staged.head_oid != staged.index_oid and staged.head_oid and staged.index_oid
    assert git.ignored(repository, [".env", "notes.txt", "build/out.js", "scratch/a.py"]) == {
        ".env",
        "build/out.js",
    }
    assert git.ignored(repository, ["notes.txt"]) == set() and git.ignored(repository, []) == set()
    assert (repository / ".git" / "index").read_bytes() == index


def test_no_more_is_taken_from_git_than_was_asked_for(repository: Path) -> None:
    """I-1-B1.3: a large blob is not read whole to have its first bytes."""
    (repository / "large.bin").write_bytes(os.urandom(8 * 1024 * 1024))
    run(repository, "add", "large.bin")
    run(repository, "commit", "-q", "-m", "large")
    entry = next(
        each
        for each in git.listed(repository, git.head(repository).commit)
        if each.path == "large.bin"
    )
    taken = []
    real = git.subprocess.Popen

    class Counting(real):  # type: ignore[type-arg]
        def __init__(self, *args: object, **more: object) -> None:
            super().__init__(*args, **more)  # type: ignore[arg-type]
            read = self.stdout.read  # type: ignore[union-attr]

            def counted(size: int = -1) -> bytes:
                got = read(size)
                taken.append(len(got))
                return got

            self.stdout.read = counted  # type: ignore[union-attr,method-assign]

    git.subprocess.Popen = Counting  # type: ignore[misc]
    try:
        first = git.blob(repository, entry.oid, 1000)
    finally:
        git.subprocess.Popen = real  # type: ignore[misc]

    assert len(first) == 1000 and sum(taken) == 1000


def test_a_filter_the_checkout_configures_is_not_run(repository: Path, tmp_path: Path) -> None:
    """I-1-B1.4: asking what changed runs no program the repository names."""
    marker = tmp_path / "the-filter-ran"
    helper = tmp_path / "helper.sh"
    helper.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    helper.chmod(0o755)
    (repository / ".gitattributes").write_text("*.py filter=spy\n")
    run(repository, "add", ".gitattributes")
    run(repository, "commit", "-q", "-m", "attributes")
    for what in ("clean", "smudge"):
        run(repository, "config", f"filter.spy.{what}", str(helper))
    run(repository, "config", "filter.spy.required", "true")
    (repository / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.3\n")
    # Git itself, asked as a person would ask, does run it.
    run(repository, "status", "--porcelain")
    assert marker.exists()
    marker.unlink()

    differs = git.changed(repository)

    assert not marker.exists()
    assert [each.path for each in differs] == ["billing/vat.py"]
    # Whatever the checkout's configuration becomes while it is asked, none of it is
    # used: a filter named after anything could have been inspected does not run either
    # (I-1-B3.1).
    real = git._run

    def configured_meanwhile(root: Path, *asked: str, **more: object) -> bytes:
        if asked[:1] == ("status",):
            run(repository, "config", "filter.late.clean", str(helper))
            (repository / ".gitattributes").write_text("*.py filter=late\n*.ts filter=late\n")
            (repository / "web" / "app.ts").write_text("export const app = 9;\n")
        return real(root, *asked, **more)  # type: ignore[arg-type]

    git._run = configured_meanwhile  # type: ignore[assignment]
    try:
        late = git.changed(repository)
    finally:
        git._run = real  # type: ignore[assignment]
    assert not marker.exists()
    assert {"billing/vat.py", "web/app.ts"} <= {each.path for each in late}
    # The settings that decide what a difference is are carried, and nothing else.
    run(repository, "config", "core.autocrlf", "input")
    assert git.changed(repository) and not marker.exists()


def test_a_file_is_classified_by_its_name_its_place_and_its_first_bytes() -> None:
    of = classify.of_path
    assert (of("billing/vat.py").kind, of("billing/vat.py").language) == ("source", "python")
    assert of("billing/tests/test_vat.py").kind == "test"
    assert of("web/app.spec.ts").kind == "test" and of("src/OrderTest.java").kind == "test"
    assert of("pyproject.toml").kind == "manifest" and of("uv.lock").kind == "lockfile"
    assert of(".github/workflows/ci.yml").kind == "ci" and of("Dockerfile").kind == "build"
    assert of("README.md").kind == "documentation" and of("settings.yaml").kind == "configuration"
    assert of("run").kind == "other"
    assert classify.with_content(of("run"), b"#!/usr/bin/env python\n") == classify.Classified(
        "source", "python", "its first line"
    )
    assert classify.with_content(of("logo.png"), b"\x89PNG\x00").kind == "binary"
    assert classify.with_content(of("billing/vat.py"), b"def vat") == of("billing/vat.py")
    assert classify.VERSION == "1"


def test_a_change_made_in_the_instant_the_index_was_written_is_still_seen(repository: Path) -> None:
    """Git cannot tell a file from its index entry by their times where the file was
    changed in the same instant the index was written, and so reads it. Status is asked
    of a copy of the index: the copy must be of that same instant, or such a change, of
    the same size, would be taken for no change."""
    run(repository, "config", "core.trustctime", "false")
    vat, index = repository / "billing" / "vat.py", repository / ".git" / "index"
    before = vat.stat()
    vat.write_text("def vat(net):\n    return net * 1.9\n")  # the same size
    assert vat.stat().st_size == before.st_size
    os.utime(vat, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.utime(index, ns=(before.st_atime_ns, before.st_mtime_ns))
    # Git compares these times by the second. A copy of the index made in a later second
    # than the index was written is what would hide the change.
    time.sleep(1.1)

    assert [each.path for each in git.changed(repository)] == ["billing/vat.py"]
    # As Git itself says, asked afterwards: asked first, it would have rewritten the
    # index in a way that hides the case.
    assert "billing/vat.py" in run(repository, "status", "--porcelain")
