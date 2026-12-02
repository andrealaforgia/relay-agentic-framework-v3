"""Git, asked and never obeyed (I-1.4, I-2.6). Everything ingest learns of a repository it
learns here, from a checkout it does not trust: with no system or user configuration, no
hooks, no helpers, no transport of any kind and no fetching of an object that is not
there, and without writing to the index. Nothing of the repository is executed."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

# No configuration but the repository's own, and of that nothing that runs a program or
# reaches a network: a missing object is missing, and is not fetched.
_GIT = (
    "git",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "core.untrackedCache=false",
    "-c", "credential.helper=",
    "-c", "protocol.allow=never",
    "-c", "protocol.ext.allow=never",
    "-c", "fetch.recurseSubmodules=false",
    "-c", "submodule.recurse=false",
    "-c", "core.quotePath=false",
)  # fmt: skip
_ENVIRONMENT = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
    # Never to fetch what a promisor remote could supply.
    "GIT_NO_LAZY_FETCH": "1",
    # Never to refresh the index as a side effect of asking for status.
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_ASKPASS": "/bin/false",
    "SSH_ASKPASS": "/bin/false",
    "GIT_SSH_COMMAND": "/bin/false",
    "LC_ALL": "C",
    "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
}
PATIENCE = 60.0


class GitFailed(Exception):
    """Git could not answer. What was asked is not known; nothing is assumed of it."""


class NotARepository(GitFailed):
    """The path is in no Git work tree."""


class Unavailable(GitFailed):
    """An object the repository names is not in its store. It was not fetched."""


@dataclass(frozen=True)
class Head:
    commit: str
    # None when HEAD is detached.
    branch: str | None
    tree: str


@dataclass(frozen=True)
class Entry:
    """One entry of a directory of a commit's tree."""

    path: str
    # blob, tree, or commit (a submodule).
    kind: str
    mode: str
    oid: str
    # Of a blob, in bytes; None for anything else.
    size: int | None

    @property
    def is_symlink(self) -> bool:
        return self.mode == "120000"


@dataclass(frozen=True)
class Changed:
    """A tracked path whose index or working copy differs from the commit, as Git's
    status reports it: which side differs, and how."""

    path: str
    # Two letters, as Git gives them: the index against the commit, and the working
    # tree against the index. `.` is unchanged; M modified, A added, D deleted, T type
    # changed, U unmerged.
    staged: str
    unstaged: str
    head_oid: str | None
    index_oid: str | None


def _run(root: Path, *asked: str, limit: int | None = None) -> bytes:
    try:
        ran = subprocess.run(
            [*_GIT, "-C", str(root), *asked],
            env=_ENVIRONMENT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=PATIENCE,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as failed:
        raise GitFailed(f"git could not be run: {failed}") from None
    if ran.returncode != 0:
        said = ran.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GitFailed(said[-1] if said else f"git exited {ran.returncode}")
    return ran.stdout if limit is None else ran.stdout[:limit]


def root_of(path: Path) -> Path:
    """The root of the work tree a path is in."""
    try:
        said = _run(path if path.is_dir() else path.parent, "rev-parse", "--show-toplevel")
    except GitFailed as failed:
        raise NotARepository(str(failed)) from None
    return Path(os.fsdecode(said.rstrip(b"\n")))


def head(root: Path) -> Head:
    commit = _run(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    tree = _run(root, "rev-parse", "--verify", "HEAD^{tree}").decode().strip()
    try:
        branch: str | None = _run(root, "symbolic-ref", "-q", "--short", "HEAD").decode().strip()
    except GitFailed:
        branch = None
    return Head(commit, branch or None, tree)


def origin(root: Path) -> str | None:
    """The address of the repository's `origin`, as it is configured, or None."""
    try:
        return _run(root, "config", "--get", "remote.origin.url").decode().strip() or None
    except GitFailed:
        return None


def listed(root: Path, commit: str, directory: str = "") -> list[Entry]:
    """The entries of one directory of a commit's tree, by path, from Git's objects. Not
    recursive: what is asked for is what is listed (I-3.2)."""
    of = f"{commit}:{directory}" if directory else f"{commit}^{{tree}}"
    try:
        said = _run(root, "ls-tree", "-z", "--long", of)
    except GitFailed as failed:
        raise Unavailable(str(failed)) from None
    entries = []
    for line in said.split(b"\0"):
        if not line:
            continue
        about, _, name = line.partition(b"\t")
        mode, kind, oid, size = about.decode().split()
        path = os.fsdecode(name)
        entries.append(
            Entry(
                f"{directory}/{path}" if directory else path,
                kind,
                mode,
                oid,
                # `-` for what is not a blob; and not a number for a blob that is not there.
                int(size) if size.isdigit() else None,
            )
        )
    return sorted(entries, key=lambda each: os.fsencode(each.path))


def blob(root: Path, oid: str, at_most: int) -> bytes:
    """The first bytes of a blob, from the object store. An object that is not there is
    unavailable, and is not fetched."""
    try:
        return _run(root, "cat-file", "blob", oid, limit=at_most)
    except GitFailed as failed:
        raise Unavailable(f"{oid}: {failed}") from None


def changed(root: Path) -> list[Changed]:
    """The tracked paths that differ from the commit, in the index or the working tree,
    by path. Git decides what differs, and may read a working file to do so; nothing is
    written, the index included (I-2.2). Bounded by the index, not by the working tree."""
    said = _run(root, "status", "--porcelain=v2", "-z", "--untracked-files=no", "--no-renames")
    found = []
    for record in said.split(b"\0"):
        if not record or record[:1] not in (b"1", b"u"):
            continue
        fields = record.split(b" ")
        if record[:1] == b"1":
            # 1 XY sub mH mI mW hH hI path
            both, head_oid, index_oid = fields[1].decode(), fields[6].decode(), fields[7].decode()
            path = os.fsdecode(b" ".join(fields[8:]))
        else:
            # u XY sub m1 m2 m3 mW h1 h2 h3 path
            both, head_oid, index_oid = fields[1].decode(), fields[8].decode(), ""
            path = os.fsdecode(b" ".join(fields[10:]))
        found.append(
            Changed(
                path,
                both[0],
                both[1],
                None if not head_oid.strip("0") else head_oid,
                None if not index_oid.strip("0") else index_oid,
            )
        )
    return sorted(found, key=lambda each: os.fsencode(each.path))


def untracked(root: Path, directory: str = "") -> tuple[list[str], list[str]]:
    """What is untracked and not ignored in one directory: its files, and the directories
    in it that are untracked whole. Not recursive (I-3.2). Git does not look inside a
    directory that is untracked whole, and neither does this: asked about one, it
    reports nothing in it. Relay lists such a directory itself, and only where it is to
    read what is in it."""
    asked = ["ls-files", "-z", "--others", "--exclude-standard", "--directory"]
    said = _run(root, *asked, "--", f"{directory}/" if directory else ".")
    files, directories = [], []
    for name in said.split(b"\0"):
        if not name:
            continue
        path = os.fsdecode(name)
        if directory and path.rstrip("/") == directory:
            continue  # the directory asked about, itself untracked whole
        inside = path[len(directory) + 1 :] if directory else path
        if path.endswith("/"):
            if "/" not in inside.rstrip("/"):
                directories.append(path.rstrip("/"))
        elif "/" not in inside:
            files.append(path)
    return sorted(files, key=os.fsencode), sorted(directories, key=os.fsencode)


def ignored(root: Path, paths: list[str]) -> set[str]:
    """Which of these paths Git ignores, by the repository's own rules."""
    if not paths:
        return set()
    try:
        ran = subprocess.run(
            [*_GIT, "-C", str(root), "check-ignore", "-z", "--stdin"],
            env=_ENVIRONMENT,
            input=b"\0".join(os.fsencode(each) for each in paths) + b"\0",
            capture_output=True,
            timeout=PATIENCE,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as failed:
        raise GitFailed(f"git could not be run: {failed}") from None
    if ran.returncode not in (0, 1):  # 1: none of them is ignored
        raise GitFailed(ran.stderr.decode("utf-8", "replace").strip() or "git check-ignore failed")
    return {os.fsdecode(each) for each in ran.stdout.split(b"\0") if each}


def remotes(root: Path) -> list[str]:
    """The addresses of the repository's remotes, as they are configured."""
    try:
        said = _run(root, "config", "--get-regexp", r"^remote\..*\.url$")
    except GitFailed:
        return []
    return [line.split(" ", 1)[1] for line in said.decode().splitlines() if " " in line]
