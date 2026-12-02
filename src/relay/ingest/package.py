"""What a model is given of a project (slice I-3): a package. A directory Relay writes,
holding only what an ingestion run may show, and nothing else of the checkout.

It is the defence that does not depend on how well a provider's client is confined: a
file that is not in the package cannot be read from it. So what goes in is decided here,
file by file, from the run's own record; what is written is read back and compared
before anything is launched; and a package on disk always belongs to an admitted call."""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from relay.application.redaction import Unclassifiable, redact_text
from relay.ingest import claims, inventory
from relay.persistence.database import Connection

MOST_FILES = 2000
# Everything outbound, the briefing included, is within this (I-3.5).
MOST_BYTES = 16 * 1024 * 1024
BRIEFING = 64 * 1024

# Why a file is not given. Only these words go to a model, with a count: never a path.
SENSITIVE = "match the sensitive-file rules"
NOT_TEXT = "are binary, or are not text"
TOO_LARGE = "are larger than Relay reads"
LINK = "are links or submodules"
NOT_READ = "were not read by the inventory"
ABSENT = "are deleted in the working tree"
UNCOMMITTED = "are uncommitted, and not approved to be given"
UNREDACTABLE = "could not be classified by redaction"
NAMED = "have a name that redaction would change"
ONE_NAME = "have a name that is another's on some file systems"
BEYOND = "are beyond this call's bounds"
UNAVAILABLE = "have content that could not be had"


class NotFaithful(Exception):
    """What is on disk is not what the manifest says was given. Nothing is launched."""


@dataclass(frozen=True)
class Given:
    path: str
    # The content the inventory recorded, and the digest of the bytes actually given.
    identity: str
    digest: str
    redacted: bool
    data: bytes = field(repr=False)
    # Whether it is a working version the run kept, and not the commit's.
    working: bool = False


@dataclass
class Package:
    files: list[Given] = field(default_factory=list)
    # Every path left out, and why: the operator's, in full. Never sent.
    left_out: list[tuple[str, str]] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(len(each.data) for each in self.files)

    @property
    def digest(self) -> str:
        said = hashlib.sha256()
        for each in sorted(self.files, key=lambda each: os.fsencode(each.path)):
            said.update(f"{each.path}\x1f{each.digest}\x1e".encode("utf-8", "surrogateescape"))
        return said.hexdigest()

    def paths(self) -> set[str]:
        return {each.path for each in self.files}

    def counts(self) -> dict[str, int]:
        """How many files were left out, by reason: what a model may be told (I-3.5)."""
        return dict(sorted(Counter(reason for _, reason in self.left_out).items()))


def _why_not(row: dict[str, Any]) -> str | None:
    """Why a row of the inventory is not something to give, by what the row says."""
    if row["state"] == inventory.CLASSIFIED:
        return None
    reason = row["reason"] or ""
    if row["state"] == inventory.ABSENT:
        return ABSENT
    if "sensitive-file rules" in reason:
        return SENSITIVE
    if row["kind"] in ("symlink", "submodule"):
        return LINK
    if reason.startswith("larger than"):
        return TOO_LARGE
    if row["kind"] == "binary":
        return NOT_TEXT
    return NOT_READ


def _folded(path: str) -> list[tuple[str, ...]]:
    """Each leading part of a path, as a file system that folds case and normalises
    names would have it."""
    parts = [unicodedata.normalize("NFC", each).casefold() for each in path.split("/")]
    return [tuple(parts[: count + 1]) for count in range(len(parts))]


def one_name(paths: list[str]) -> set[str]:
    """The paths that are not safe to write beside each other: two of them, or two of
    their directories, are one name once case is folded and names normalised. By rule,
    the same on every file system, so a dry run says the same (I-3-R3.3)."""
    as_written: dict[tuple[str, ...], set[tuple[str, ...]]] = {}
    for path in paths:
        parts = path.split("/")
        for count, folded in enumerate(_folded(path)):
            as_written.setdefault(folded, set()).add(tuple(parts[: count + 1]))
    clashing = {folded for folded, written in as_written.items() if len(written) > 1}
    return {path for path in paths if any(each in clashing for each in _folded(path))}


async def assemble(
    connection: Connection,
    run: dict[str, Any],
    *,
    scopes: tuple[str, ...] = (),
    with_uncommitted: bool = False,
    secrets: tuple[str, ...] = (),
    most_files: int = MOST_FILES,
    most_bytes: int = MOST_BYTES - BRIEFING,
) -> Package:
    """The package a call on this run would be given, in memory: nothing is written.
    `run` is the run's record with its rows. Every decision is made from that record."""
    package = Package()
    candidates: list[dict[str, Any]] = []
    for row in run["rows"]:
        path = row["path"]
        if not inventory._selects(scopes, path):
            continue  # not asked for: neither given nor left out
        why = _why_not(row)
        if why is None and row["version"] == inventory.WORKING and not with_uncommitted:
            why = UNCOMMITTED
        if why is None:
            # A name is given out too, to anything that can list the directory.
            try:
                if redact_text(path, secrets) != path:
                    why = NAMED
            except Unclassifiable:
                why = NAMED
        if why is None:
            candidates.append(row)
        else:
            package.left_out.append((path, why))
    clashing = one_name([each["path"] for each in candidates])
    size = 0
    for row in candidates:
        path = row["path"]
        if path in clashing:
            package.left_out.append((path, ONE_NAME))
            continue
        if len(package.files) >= most_files or size + (row["size"] or 0) > most_bytes:
            package.left_out.append((path, BEYOND))
            continue
        had = await claims._content(connection, run, row)
        if isinstance(had, str):
            package.left_out.append((path, UNAVAILABLE))
            continue
        if b"\0" in had:
            # The inventory looked at a file's first bytes. Here the whole of it is in
            # hand, and a NUL anywhere in it is a binary file (I-3-B3.5).
            package.left_out.append((path, NOT_TEXT))
            continue
        try:
            text = had.decode("utf-8")
        except UnicodeDecodeError:
            package.left_out.append((path, NOT_TEXT))
            continue
        try:
            masked = redact_text(text, secrets, keep_lines=True)
        except Unclassifiable:
            package.left_out.append((path, UNREDACTABLE))
            continue
        if masked.count("\n") != text.count("\n"):
            # Never given with lines that are not the original's: a citation would lie.
            package.left_out.append((path, UNREDACTABLE))
            continue
        data = masked.encode("utf-8")
        if size + len(data) > most_bytes:
            package.left_out.append((path, BEYOND))
            continue
        size += len(data)
        package.files.append(
            Given(
                path,
                row["content"],
                hashlib.sha256(data).hexdigest(),
                masked != text,
                data,
                row["version"] == inventory.WORKING,
            )
        )
    package.left_out.sort(key=lambda each: os.fsencode(each[0]))
    return package


def place_of(root: Path, call: str) -> tuple[Path, Path]:
    """Where a call's package is, and the lock its writer holds, beside it and not in it.
    The package is `<root>/<the call>/tree`, as every workspace a run is confined to is."""
    return root / call / "tree", root / f"{call}.lock"


class Written:
    """A package on disk, and its writer's lock. Held until it is removed."""

    def __init__(self, directory: Path, lock: int, lock_file: Path) -> None:
        self.directory, self._lock, self._lock_file = directory, lock, lock_file

    def note(self, text: str) -> None:
        """Write something beside the package, at once and durably, through the lock
        its writer holds: read by whoever finds the package without its writer."""
        os.ftruncate(self._lock, 0)
        os.pwrite(self._lock, text.encode(), 0)
        os.fsync(self._lock)

    def remove(self) -> None:
        shutil.rmtree(self.directory.parent, ignore_errors=True)
        if self._lock >= 0:
            self._lock_file.unlink(missing_ok=True)
            os.close(self._lock)
            self._lock = -1


def write(package: Package, root: Path, call: str) -> Written:
    """Write a package for an admitted call, under its writer's lock, and read it back:
    the names and structure on disk, and each file's digest, must be the manifest's. Any
    difference raises `NotFaithful`, with the directory removed (I-3-R2.5, I-3-R3.3)."""
    directory, lock_file = place_of(root, call)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = os.open(lock_file, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock)
        raise NotFaithful(f"another writer holds the package of call {call}") from None
    written = Written(directory, lock, lock_file)
    try:
        shutil.rmtree(directory.parent, ignore_errors=True)
        directory.mkdir(mode=0o700, parents=True)
        for each in package.files:
            target = directory / each.path
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            file = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(file, "wb") as writing:
                writing.write(each.data)
        problem = unfaithful(package, directory)
        if problem is not None:
            raise NotFaithful(problem)
    except BaseException:
        written.remove()
        raise
    return written


def unfaithful(package: Package, directory: Path) -> str | None:
    """How what is on disk differs from the manifest, or None if it does not: the same
    names, the same structure, the same bytes, and nothing else there."""
    expected = {each.path: each.digest for each in package.files}
    found: dict[str, str] = {}
    for at, _, names in os.walk(directory):
        for name in names:
            path = Path(at, name)
            relative = path.relative_to(directory).as_posix()
            if path.is_symlink() or not path.is_file():
                return f"{relative} is not a regular file"
            found[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    if set(found) != set(expected):
        odd = sorted(set(found) ^ set(expected))[:3]
        return f"the names on disk are not the package's: {', '.join(odd)}"
    wrong = sorted(path for path, digest in found.items() if digest != expected[path])
    return f"not the bytes that were to be given: {', '.join(wrong[:3])}" if wrong else None


def sweep(root: Path, has_a_live_owner: Callable[[str], bool]) -> list[str]:
    """Remove every package whose call has no live owner and whose writer is gone: partly
    written or whole. A package whose writer still holds its lock is left, whatever its
    call's row says: it is that writer's until it stops itself (I-3.6, I-3-R2.2)."""
    removed: list[str] = []
    if not root.is_dir():
        return removed
    calls = {each.name.removesuffix(".lock") for each in root.iterdir()}
    for call in sorted(calls):
        directory, lock_file = place_of(root, call)
        if has_a_live_owner(call):
            continue
        try:
            lock = os.open(lock_file, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except OSError:
            continue
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock)
            continue  # its writer is alive
        try:
            shutil.rmtree(directory.parent, ignore_errors=True)
            lock_file.unlink(missing_ok=True)
            removed.append(call)
        finally:
            os.close(lock)
    return removed
