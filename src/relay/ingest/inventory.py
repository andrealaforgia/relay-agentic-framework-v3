"""The inventory of a snapshot (slice I-1): every path in scope, as one row of one version
in one state, with the reason for anything short of `classified`; and the gaps, where a
limit stopped the listing. Deterministic, and with no model.

By default the inventory is of the commit, read from Git's objects, and what differs in
the working tree is recorded from Git's status and not read (D-30). With `include_dirty`
the working version of a changed or untracked file is read, relative to a directory held
open and without following a link, and the bytes read are returned to be kept."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from relay.ingest import classify, git

# States of a row. Every path in scope is in exactly one, once (I-2.3).
CLASSIFIED, METADATA, EXCLUDED, UNEXAMINED, ABSENT, OMITTED = (
    "classified",
    "metadata only",
    "excluded",
    "unexamined",
    "absent",
    "omitted",
)
COMMIT, WORKING = "commit", "working"
OURS = ".relay"

# Names that say a file is local settings, a key or a credential store. A project may add
# to them. Relay does not open, and does not keep, the working copy of a file that matches
# one; by default its committed version is inventoried by its metadata and not read.
SENSITIVE = (
    ".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "id_ecdsa*", "*.p12",
    "*.pfx", "*.keystore", "*.jks", "credentials*", "secrets.*", ".netrc", ".npmrc", ".pypirc",
    "*.tfvars", "*.kdbx",
)  # fmt: skip


@dataclass(frozen=True)
class Limits:
    # How many files are inventoried: listing stops there (I-3.2).
    files: int = 50_000
    # Bytes read to classify: a file, and a run.
    read_a_file: int = classify.READ
    read: int = 256 * 1024 * 1024
    # A file larger than this is inventoried by its metadata and not read.
    largest: int = 1024 * 1024
    # Bytes of uncommitted files kept by a run that includes them (I-2.4).
    kept: int = 64 * 1024 * 1024


@dataclass(frozen=True)
class Row:
    path: str
    version: str
    state: str
    reason: str | None = None
    kind: str | None = None
    language: str | None = None
    decided_by: str | None = None
    size: int | None = None
    # What identifies the content: Git's blob for a committed version; a SHA-256 of the
    # bytes kept for a working one.
    content: str | None = None
    link_target: str | None = None


@dataclass(frozen=True)
class Dirty:
    """What Git says of a path of the working tree. Recorded apart from the inventory,
    and no part of its coverage (I-2.3)."""

    path: str
    # staged, unstaged, staged and unstaged, untracked, untracked directory.
    change: str
    how: str
    head: str | None = None
    index: str | None = None
    # Of the working file: read and kept, or not obtained, and why.
    working: str = "content hash not obtained: the working file was not read"


@dataclass(frozen=True)
class Gap:
    """A part of the scope that was not listed, as a whole, and why. How many files it
    holds is not known: Relay did not go on listing in order to count them."""

    directory: str
    what: str
    reason: str


@dataclass
class Taken:
    rows: list[Row] = field(default_factory=list)
    dirty: list[Dirty] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    # The bytes of working files that were read, by their hash: to be kept.
    kept: dict[str, bytes] = field(default_factory=dict)
    kept_by_path: dict[str, str] = field(default_factory=dict)
    read: int = 0
    directories_listed: int = 0


def is_sensitive(path: str, rules: tuple[str, ...] = SENSITIVE) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(name, each) for each in rules)


def _selects(scopes: tuple[str, ...], path: str) -> bool:
    """Whether a file is in scope: no scope is the whole checkout; a scope is a directory
    or a glob, and scopes are a union."""
    if not scopes:
        return True
    return any(
        path == each or path.startswith(each.rstrip("/") + "/") or fnmatch.fnmatchcase(path, each)
        for each in scopes
    )


def _may_hold(scopes: tuple[str, ...], directory: str) -> bool:
    """Whether a directory can hold anything in scope, so is worth listing."""
    if not scopes:
        return True
    for each in scopes:
        scope = each.rstrip("/")
        if (
            directory == scope
            or directory.startswith(scope + "/")
            or scope.startswith(directory + "/")
        ):
            return True
        if any(mark in scope for mark in "*?["):
            return True
    return False


def take(
    root: Path,
    commit: str,
    *,
    scopes: tuple[str, ...] = (),
    limits: Limits | None = None,
    include_dirty: bool = False,
    sensitive: tuple[str, ...] = SENSITIVE,
) -> Taken:
    """The inventory of a commit of the checkout at `root`, in path order, under the
    limits. Nothing of the repository is executed, and nothing is written."""
    limits = limits or Limits()
    taken = Taken()
    changed = {each.path: each for each in git.changed(root)}
    # With dirty content included, the working version of a path that differs is the one
    # inventoried: its committed version is not also given a row.
    from_working = (
        {path for path, each in changed.items() if each.unstaged != "."} if include_dirty else set()
    )
    full = False
    pending = [""]
    while pending:
        directory = pending.pop()
        if full:
            taken.gaps.append(
                Gap(
                    directory or ".", "unexamined", f"the limit of {limits.files} files was reached"
                )
            )
            continue
        taken.directories_listed += 1
        try:
            entries = git.listed(root, commit, directory)
        except git.Unavailable as missing:
            taken.gaps.append(
                Gap(directory or ".", "unexamined", f"its tree is unavailable: {missing}")
            )
            continue
        below = []
        for position, entry in enumerate(entries):
            if entry.path == OURS or entry.path.startswith(OURS + "/"):
                continue  # Relay's own output is never inventoried (I-1.4)
            if entry.kind == "tree":
                if _may_hold(scopes, entry.path):
                    below.append(entry.path)
                continue
            if not _selects(scopes, entry.path) or entry.path in from_working:
                continue
            if len(taken.rows) >= limits.files:
                full = True
                taken.gaps.append(
                    Gap(
                        directory or ".",
                        "unexamined",
                        f"the limit of {limits.files} files was reached at {entry.path}: "
                        f"this directory was listed, and {len(entries) - position} of its "
                        "entries from there on were not inventoried",
                    )
                )
                break
            taken.rows.append(_of_the_commit(root, entry, limits, taken, sensitive))
        # In path order: what is below is listed next, first name first.
        pending.extend(reversed(below))
        if not full:
            _untracked(root, directory, scopes, taken, include_dirty, limits, sensitive)
    for path in sorted(changed, key=os.fsencode):
        each = changed[path]
        if not _selects(scopes, path) or path == OURS or path.startswith(OURS + "/"):
            continue
        how = (
            "staged and unstaged"
            if each.staged != "." and each.unstaged != "."
            else "staged"
            if each.staged != "."
            else "unstaged"
        )
        working = "content hash not obtained: the working file was not read"
        if path in from_working:
            row = _of_the_working_tree(root, path, limits, taken, sensitive, each.unstaged == "D")
            taken.rows.append(row)
            working = (
                f"read and kept: {row.content}"
                if row.content
                else f"not kept: {row.state} ({row.reason})"
            )
        taken.dirty.append(
            Dirty(
                path, how, f"{each.staged}{each.unstaged}", each.head_oid, each.index_oid, working
            )
        )
    taken.rows.sort(key=lambda each: os.fsencode(each.path))
    taken.dirty.sort(key=lambda each: os.fsencode(each.path))
    return taken


def _of_the_commit(
    root: Path, entry: git.Entry, limits: Limits, taken: Taken, sensitive: tuple[str, ...]
) -> Row:
    identity = f"git:{entry.oid}"
    if entry.kind == "commit":
        return Row(entry.path, COMMIT, EXCLUDED, "a submodule: recorded, and not entered",
                   "submodule", content=identity)  # fmt: skip
    if entry.is_symlink:
        # A link is a link: its target is what it holds, and it is never followed.
        target = git.blob(root, entry.oid, 4096).decode("utf-8", "replace")
        return Row(entry.path, COMMIT, METADATA, "a symbolic link: recorded, and not followed",
                   "symlink", size=entry.size, content=identity, link_target=target)  # fmt: skip
    by_path = classify.of_path(entry.path)
    named: dict[str, Any] = {"kind": by_path.kind, "language": by_path.language,
                             "decided_by": by_path.by, "size": entry.size,
                             "content": identity}  # fmt: skip
    if is_sensitive(entry.path, sensitive):
        return Row(entry.path, COMMIT, METADATA,
                   "it matches the project's sensitive-file rules: not read", **named)  # fmt: skip
    if entry.size is not None and entry.size > limits.largest:
        return Row(entry.path, COMMIT, METADATA,
                   f"larger than {limits.largest} bytes: not read", **named)  # fmt: skip
    wanted = min(entry.size or 0, limits.read_a_file)
    if taken.read + wanted > limits.read:
        return Row(entry.path, COMMIT, UNEXAMINED,
                   f"the limit of {limits.read} bytes read was reached", **named)  # fmt: skip
    try:
        first = git.blob(root, entry.oid, limits.read_a_file)
    except git.Unavailable:
        return Row(entry.path, COMMIT, UNEXAMINED,
                   "its content is not in the repository's store, and was not fetched",
                   **named)  # fmt: skip
    taken.read += len(first)
    found = classify.with_content(by_path, first)
    if found.kind == "binary":
        return Row(entry.path, COMMIT, METADATA, "binary: classified by its first bytes",
                   found.kind, None, found.by, entry.size, identity)  # fmt: skip
    return Row(entry.path, COMMIT, CLASSIFIED, None, found.kind, found.language, found.by,
               entry.size, identity)  # fmt: skip


def _untracked(
    root: Path, directory: str, scopes: tuple[str, ...], taken: Taken, include_dirty: bool,
    limits: Limits, sensitive: tuple[str, ...],
) -> None:  # fmt: skip
    """What is untracked in a directory that was listed: recorded, and read only where
    dirty content is included. A directory that is untracked whole is recorded whole."""
    try:
        files, directories = git.untracked(root, directory)
    except git.GitFailed as failed:
        taken.gaps.append(Gap(directory or ".", "untracked files not asked for", str(failed)))
        return
    for path in files:
        if not _selects(scopes, path) or path == OURS or path.startswith(OURS + "/"):
            continue
        working = "content hash not obtained: the working file was not read"
        if include_dirty and len(taken.rows) < limits.files:
            row = _of_the_working_tree(root, path, limits, taken, sensitive, False)
            taken.rows.append(row)
            working = (
                f"read and kept: {row.content}"
                if row.content
                else f"not kept: {row.state} ({row.reason})"
            )
        taken.dirty.append(Dirty(path, "untracked", "??", working=working))
    for path in directories:
        if path == OURS or not _may_hold(scopes, path):
            continue
        taken.dirty.append(
            Dirty(path, "untracked directory", "??",
                  working="not entered: an untracked directory is recorded whole")
        )  # fmt: skip


def _of_the_working_tree(
    root: Path, path: str, limits: Limits, taken: Taken, sensitive: tuple[str, ...], deleted: bool
) -> Row:
    """The working version of a path, read relative to the checkout's root held open, one
    component at a time, following no link (I-2.6); and its bytes, to be kept."""
    by_path = classify.of_path(path)
    named: dict[str, Any] = {
        "kind": by_path.kind,
        "language": by_path.language,
        "decided_by": by_path.by,
    }
    if deleted:
        return Row(path, WORKING, ABSENT, "deleted in the working tree", **named)
    # Before it is opened: a file of these names is not opened, and not kept (I-3.5).
    if is_sensitive(path, sensitive):
        return Row(path, WORKING, OMITTED,
                   "it matches the project's sensitive-file rules: not opened, and not kept",
                   **named)  # fmt: skip
    try:
        data, size = _read_inside(root, path, limits.largest)
    except OSError as cannot:
        return Row(path, WORKING, OMITTED, f"it could not be read: {cannot.strerror or cannot}",
                   **named)  # fmt: skip
    if data is None:
        return Row(path, WORKING, OMITTED, f"larger than {limits.largest} bytes: not kept",
                   size=size, **named)  # fmt: skip
    held = sum(len(each) for each in taken.kept.values())
    if held + len(data) > limits.kept:
        return Row(path, WORKING, OMITTED,
                   f"the limit of {limits.kept} bytes kept was reached", size=size, **named)  # fmt: skip
    digest = hashlib.sha256(data).hexdigest()
    taken.kept[digest] = data
    taken.kept_by_path[path] = digest
    taken.read += min(len(data), limits.read_a_file)
    found = classify.with_content(by_path, data[: limits.read_a_file])
    state = METADATA if found.kind == "binary" else CLASSIFIED
    return Row(path, WORKING, state, "binary: classified by its first bytes" if state == METADATA
               else None, found.kind, found.language, found.by, size, f"sha256:{digest}")  # fmt: skip


def _read_inside(root: Path, path: str, largest: int) -> tuple[bytes | None, int]:
    """A regular file under `root`, opened one component at a time from a descriptor of
    the root, refusing a link at each: a parent swapped for a link between a check and
    this is not followed, since no path is resolved from the top again. None for its
    bytes if it is larger than `largest`."""
    parts = path.split("/")
    held = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=held)
            os.close(held)
            held = below
        file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=held)
    finally:
        os.close(held)
    try:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode):
            raise OSError(0, "not a regular file")
        if about.st_size > largest:
            return None, about.st_size
        data = b""
        while len(data) <= largest:
            more = os.read(file, 1024 * 1024)
            if not more:
                break
            data += more
        return (None, len(data)) if len(data) > largest else (data, len(data))
    finally:
        os.close(file)


def digest_of(rows: list[Row]) -> str:
    """What identifies an inventory: its rows, as they are."""
    said = hashlib.sha256()
    for each in rows:
        said.update(
            "\x1f".join(
                str(part)
                for part in (each.path, each.version, each.state, each.reason, each.kind,
                             each.language, each.size, each.content, each.link_target)
            ).encode("utf-8", "surrogateescape")
            + b"\x1e"
        )  # fmt: skip
    return said.hexdigest()
