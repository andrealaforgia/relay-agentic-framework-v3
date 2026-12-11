"""The Git that Relay does: worktrees, commits, the protected tests, the merge."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], check=False, cwd=cwd, capture_output=True, text=True)
    if check and done.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.rstrip()


def root_of(path: Path) -> Path:
    try:
        return Path(git(path, "rev-parse", "--show-toplevel"))
    except GitError:
        raise SystemExit("not inside a Git repository") from None


def current_branch(root: Path) -> str:
    return git(root, "branch", "--show-current", check=False)


def head(cwd: Path, ref: str = "HEAD") -> str:
    return git(cwd, "rev-parse", ref)


def exclude(root: Path, pattern: str) -> None:
    """Keeps `pattern` out of Git without changing any committed file."""
    info = Path(git(root, "rev-parse", "--git-path", "info/exclude"))
    info = info if info.is_absolute() else root / info
    info.parent.mkdir(parents=True, exist_ok=True)
    present = info.read_text().splitlines() if info.exists() else []
    if pattern not in present:
        with info.open("a") as file:
            file.write(("\n" if present and present[-1] else "") + pattern + "\n")


def new_worktree(root: Path, path: Path, branch: str, start: str) -> None:
    if path.exists():
        git(root, "worktree", "remove", "--force", str(path), check=False)
    git(root, "worktree", "prune")
    git(root, "branch", "-D", branch, check=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    git(root, "worktree", "add", "-b", branch, str(path), start)


def remove_worktree(root: Path, path: Path, branch: str) -> None:
    git(root, "worktree", "remove", "--force", str(path), check=False)
    git(root, "branch", "-D", branch, check=False)


def commit_all(cwd: Path, message: str) -> bool:
    """Commits whatever the agent left, including files it committed itself. True if anything
    changed since the last commit Relay knows of."""
    git(cwd, "add", "-A")
    if git(cwd, "status", "--porcelain"):
        git(
            cwd,
            "-c", "user.name=Relay", "-c", "user.email=relay@localhost",
            "commit", "-q", "--no-verify", "-m", message,
        )  # fmt: skip
        return True
    return False


def changed_files(cwd: Path, base: str, tip: str = "HEAD") -> list[str]:
    out = git(cwd, "diff", "--name-only", "--no-renames", f"{base}..{tip}")
    return [line for line in out.splitlines() if line]


def digests(cwd: Path, paths: list[str]) -> dict[str, str]:
    """The content of each file, or "deleted"."""
    result = {}
    for each in paths:
        file = cwd / each
        result[each] = (
            hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else "deleted"
        )
    return result


def diff(cwd: Path, base: str, tip: str = "HEAD", *paths: str, stat: bool = False) -> str:
    args = ["diff", "--no-color", *(["--stat"] if stat else []), f"{base}..{tip}"]
    return git(cwd, *args, *(["--", *paths] if paths else []))


def is_ancestor(cwd: Path, older: str, newer: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", older, newer],
            check=False,
            cwd=cwd,
            capture_output=True,
        ).returncode
        == 0
    )


def fast_forward(root: Path, trunk: str, tip: str) -> None:
    """Moves the trunk to `tip`, which must contain it, without disturbing the checkout's
    other work: by merging if the trunk is checked out, by moving the ref if not."""
    old = head(root, trunk)
    if not is_ancestor(root, old, tip):
        raise GitError(f"{trunk} has moved on; the iteration must be brought up to date first")
    if current_branch(root) == trunk:
        git(root, "merge", "--ff-only", "-q", tip)
    else:
        git(root, "update-ref", f"refs/heads/{trunk}", tip, old)
