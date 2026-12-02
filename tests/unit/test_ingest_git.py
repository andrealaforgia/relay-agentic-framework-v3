"""Ingest, slice I-1: Git asked and never obeyed, and what a file is by its path and its
first bytes. Against a repository the test makes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from relay.ingest import classify, git

ENVIRONMENT = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "PATH": os.environ["PATH"],
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test",
}  # fmt: skip


def run(root: Path, *asked: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *asked],
        env=ENVIRONMENT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "billing" / "tests").mkdir(parents=True)
    (root / "web").mkdir()
    (root / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.2\n")
    (root / "billing" / "tests" / "test_vat.py").write_text("def test_vat():\n    pass\n")
    (root / "web" / "app.ts").write_text("export const app = 1;\n")
    (root / "pyproject.toml").write_text("[project]\nname = 'shop'\n")
    (root / "README.md").write_text("# Shop\n")
    (root / "logo.png").write_bytes(b"\x89PNG\x00\x00binary")
    (root / "run").write_text("#!/usr/bin/env python\nprint('hi')\n")
    (root / ".gitignore").write_text(".env\nbuild/\n")
    os.symlink("/etc/passwd", root / "escape")
    run(tmp_path, "init", "-q", "-b", "main", str(root))
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "first")
    return root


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
    files, directories = git.untracked(repository)

    assert (repository / ".git" / "index").read_bytes() == index
    assert [(each.path, each.staged, each.unstaged) for each in differs] == [
        ("README.md", ".", "D"),
        ("billing/vat.py", ".", "M"),
        ("web/app.ts", "M", "."),
    ]
    staged = differs[2]
    assert staged.head_oid != staged.index_oid and staged.head_oid and staged.index_oid
    assert files == ["notes.txt"] and directories == ["scratch"]  # .env is ignored
    # Git does not look inside a directory that is untracked whole.
    assert git.untracked(repository, "scratch") == ([], [])
    assert git.untracked(repository, "web") == ([], [])
    (repository / "web" / "draft.ts").write_text("x\n")
    assert git.untracked(repository, "web") == (["web/draft.ts"], [])
    assert git.ignored(repository, [".env", "notes.txt", "build/out.js", "scratch/a.py"]) == {
        ".env",
        "build/out.js",
    }
    assert git.ignored(repository, ["notes.txt"]) == set() and git.ignored(repository, []) == set()
    assert (repository / ".git" / "index").read_bytes() == index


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
