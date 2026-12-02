"""The inventory of a snapshot (slice I-1): every path in scope, as one row of one version
in one state, with the reason for anything short of `classified`; and the gaps, where a
limit stopped the listing. Deterministic, and with no model.

By default the inventory is of the commit, read from Git's objects, and what differs in
the working tree is recorded from Git's status and not read (D-30). With `include_dirty`
the working version of a changed or untracked file is read, relative to a directory held
open and without following a link, and the bytes read are returned to be kept."""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import stat
from collections.abc import Callable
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
RULES = ".relay/sensitive-files"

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


class Moved(Exception):
    """The directory at the checkout's path is not the one that was resolved: nothing
    is read from what is there now."""


def is_sensitive(path: str, rules: tuple[str, ...] = SENSITIVE) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(name, each) or fnmatch.fnmatchcase(path, each) for each in rules)


def identity_of(root: Path) -> tuple[int, int]:
    """What tells one directory from another that takes its place at the same path."""
    about = os.stat(root)
    return about.st_dev, about.st_ino


def open_root(root: Path, identity: tuple[int, int] | None = None) -> int:
    """The checkout's root, held open: everything read or written is reached from it."""
    held = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    about = os.fstat(held)
    if identity is not None and (about.st_dev, about.st_ino) != identity:
        os.close(held)
        raise Moved(f"{root} is no longer the directory it was when this began")
    return held


class RulesUnusable(Exception):
    """The project's sensitive-file rules are there and cannot be used. Relay does not
    go on as if there were none (I-1-B2.3)."""


def project_rules(root: Path) -> tuple[str, ...]:
    """The project's own additions to the sensitive-file rules: one pattern a line in
    `.relay/sensitive-files` of the checkout, matched against a file's name and its
    path. No such file is no additions. One that cannot be read is a refusal."""
    held = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        data, _, refused = _read_inside(held, RULES, 64 * 1024)
    except FileNotFoundError:
        return ()
    except OSError as cannot:
        raise RulesUnusable(
            f"{RULES} is there and could not be read ({cannot.strerror or cannot}): nothing "
            "was read or kept. Put it right, or remove it"
        ) from None
    finally:
        os.close(held)
    if data is None:
        raise RulesUnusable(f"{RULES} is {refused}: nothing was read or kept")
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise RulesUnusable(f"{RULES} is not text: nothing was read or kept") from None
    return tuple(line.strip() for line in lines if line.strip() and not line.startswith("#"))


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


# A directory is looked into for untracked files up to this many entries, at least.
WIDEST = 1000


def _is_text(path: str) -> bool:
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _shown(path: str) -> str:
    """A name that is not UTF-8, in a form that is."""
    return os.fsencode(path).decode("utf-8", "backslashreplace")


NOT_READ = "content hash not obtained: the working file was not read"


def take(
    root: Path,
    commit: str,
    *,
    scopes: tuple[str, ...] = (),
    limits: Limits | None = None,
    include_dirty: bool = False,
    sensitive: tuple[str, ...] = SENSITIVE,
    identity: tuple[int, int] | None = None,
) -> Taken:
    """The inventory of a commit of the checkout at `root`, in path order, under the
    limits. Nothing of the repository is executed, and nothing is written."""
    held = open_root(root, identity)
    try:
        walk = _Walk(root, held, commit, scopes, limits or Limits(), include_dirty, sensitive)
        walk.directory("", in_tree=True)
        taken = walk.taken
        for path in sorted(walk.changed, key=os.fsencode):
            each = walk.changed[path]
            if not _selects(scopes, path) or path == OURS or path.startswith(OURS + "/"):
                continue
            if not _is_text(path):
                continue  # said where its directory was listed, or not in the commit at all
            how = (
                "staged and unstaged"
                if each.staged != "." and each.unstaged != "."
                else "staged"
                if each.staged != "."
                else "unstaged"
            )
            working = walk.working.get(
                path,
                NOT_READ
                if not include_dirty
                else "not read: inside a nested repository"
                if walk._inside_nested(path)
                else "not read: a limit was reached before it",
            )
            taken.dirty.append(
                Dirty(
                    path,
                    how,
                    f"{each.staged}{each.unstaged}",
                    each.head_oid,
                    each.index_oid,
                    working,
                )
            )
    finally:
        os.close(held)
    taken.rows.sort(key=lambda each: os.fsencode(each.path))
    taken.dirty.sort(key=lambda each: os.fsencode(each.path))
    return taken


class _Walk:
    """One pass over a commit's tree and the working tree beside it, in path order: a
    directory is listed when it is reached, and not before; and the limits are asked
    before anything of a path is opened (I-1-B1.2, I-1-B1.3)."""

    def __init__(
        self, root: Path, held: int, commit: str, scopes: tuple[str, ...], limits: Limits,
        include_dirty: bool, sensitive: tuple[str, ...],
    ) -> None:  # fmt: skip
        self.root, self.held, self.commit, self.scopes = root, held, commit, scopes
        self.limits, self.include_dirty, self.sensitive = limits, include_dirty, sensitive
        self.taken = Taken()
        self.full = False
        self.changed = {each.path: each for each in git.changed(root, commit)}
        # Directories of the working tree that are repositories of their own.
        self.nested: set[str] = set()
        # What was done about the working version of a changed path.
        self.working: dict[str, str] = {}
        # Tracked paths the commit does not have (added in the index), by the directory
        # each is in; and the directories that exist, as far as Git knows, only for them.
        self.added: dict[str, list[str]] = {}
        self.added_below: dict[str, set[str]] = {}
        for path, each in self.changed.items():
            if each.head_oid is not None:
                continue
            parent = path.rpartition("/")[0]
            self.added.setdefault(parent, []).append(path)
            while parent:
                above = parent.rpartition("/")[0]
                self.added_below.setdefault(above, set()).add(parent)
                parent = above

    def directory(self, directory: str, *, in_tree: bool) -> None:
        taken, limits = self.taken, self.limits
        if self.full:
            return
        taken.directories_listed += 1
        entries: list[git.Entry] = []
        if in_tree:
            try:
                entries = git.listed(self.root, self.commit, directory)
            except git.Unavailable as missing:
                taken.gaps.append(
                    Gap(directory or ".", "unexamined", f"its tree is unavailable: {missing}")
                )
        # Everything this directory holds, by path: (what it is, its entry in the tree).
        items: dict[str, tuple[str, git.Entry | None]] = {}
        for entry in entries:
            items[entry.path] = ("directory" if entry.kind == "tree" else "tree", entry)
        for path in self.added.get(directory, ()):
            items.setdefault(path, ("added", None))
        for path in self.added_below.get(directory, ()):
            items.setdefault(path, ("added directory", None))
        files, directories = (
            ([], []) if self._inside_nested(directory) else self._unknown(directory, set(items))
        )
        for path in files:
            items[path] = ("untracked", None)
        for path in directories:
            items[path] = ("untracked directory", None)
        below = ("directory", "added directory", "untracked directory")
        for path in sorted(
            items, key=lambda each: os.fsencode(each + "/" if items[each][0] in below else each)
        ):
            what, at = items[path]
            if path == OURS or path.rpartition("/")[2] == ".git":
                continue  # Relay's own output is never inventoried (I-1.4)
            if not _is_text(path):
                # A name that is not UTF-8 cannot be recorded as text. It is said to
                # be there, and is not inventoried (I-1-B3.6).
                taken.gaps.append(
                    Gap(directory or ".", "unexamined",
                        f"a name here is not UTF-8, and is not inventoried: {_shown(path)}")
                )  # fmt: skip
                continue
            if what in below:
                if not _may_hold(self.scopes, path):
                    continue
                if (
                    what == "directory"
                    and self.include_dirty
                    and _selects(self.scopes, path)
                    and self._now(path) == "file"
                    and not self._working_row(path, directory)
                ):
                    # The commit's directory is a file in the working tree: that file
                    # is read at its place, and what the commit had below it is absent.
                    return
                if self._now(f"{path}/.git") in ("file", "directory"):
                    # A repository of its own in the working tree, whatever the commit
                    # has there: named once, and nothing of its working tree is looked
                    # at, opened or kept. What the outer commit holds at the path is
                    # still the commit's, and is inventoried as that (I-1-B2.4, B3.2).
                    self.nested.add(path)
                    why = "a nested repository: recorded, and its working tree not entered"
                    taken.dirty.append(Dirty(path, "nested repository", "??", working=why))
                    if what != "directory":
                        continue
                if what == "untracked directory" and not self.include_dirty:
                    taken.dirty.append(
                        Dirty(path, "untracked directory", "??",
                              working="not entered: nothing in it is tracked, and no "
                              "working file is read")
                    )  # fmt: skip
                    continue
                self.directory(path, in_tree=what == "directory")
                if self.full:
                    return
                continue
            if not _selects(self.scopes, path):
                if (
                    what == "tree"
                    and self.include_dirty
                    and path in self.changed
                    and _may_hold(self.scopes, path)
                    and self._now(path) == "directory"
                ):
                    # Not selected itself, and a directory now that may hold what is
                    # (I-1-B3.3).
                    self.directory(path, in_tree=False)
                    if self.full:
                        return
                continue
            from_working = self.include_dirty and (path in self.changed or what == "untracked")
            if not from_working and what != "tree":
                # The commit has no version of it, and the working one is not read.
                if what == "untracked":
                    taken.dirty.append(Dirty(path, "untracked", "??", working=NOT_READ))
                continue
            if not from_working:
                if not self._room(path, directory):
                    return
                assert at is not None
                taken.rows.append(_of_the_commit(self.root, at, limits, taken, self.sensitive))
                continue
            if not self._working_row(path, directory, untracked=what == "untracked"):
                return
            if (
                what == "tree"
                and self._now(path) == "directory"
                and _may_hold(self.scopes, path)
                and self._now(f"{path}/.git") not in ("file", "directory")
            ):
                # The commit's file is a directory in the working tree (I-1-B2.1).
                self.directory(path, in_tree=False)
                if self.full:
                    return

    def _room(self, path: str, directory: str) -> bool:
        """Whether another row may be made. Asked before anything of a path is opened."""
        if len(self.taken.rows) < self.limits.files:
            return True
        self.full = True
        self.taken.gaps.append(
            Gap(
                directory or ".",
                "unexamined",
                f"the limit of {self.limits.files} files was reached at {path}: that path, "
                "and every path after it in path order, was not inventoried",
            )
        )
        return False

    def _now(self, path: str) -> str | None:
        """What is at a path of the working tree now: a `file`, a `directory`, None for
        nothing, or `unreachable` where Relay could not look, which is not absence
        (I-1-B3.4). A link is a file: it is never followed."""
        directory, _, name = path.rpartition("/")
        try:
            at = _open_directory(self.held, directory)
        except FileNotFoundError, NotADirectoryError:
            return None
        except OSError as cannot:
            # A link where a directory was is something there, and not a directory.
            return None if cannot.errno == errno.ELOOP else "unreachable"
        try:
            mode = os.stat(name, dir_fd=at, follow_symlinks=False).st_mode
        except FileNotFoundError, NotADirectoryError:
            return None
        except OSError:
            return "unreachable"
        finally:
            os.close(at)
        return "directory" if stat.S_ISDIR(mode) else "file"

    def _inside_nested(self, path: str) -> bool:
        return any(path == each or path.startswith(each + "/") for each in self.nested)

    def _working_row(self, path: str, directory: str, *, untracked: bool = False) -> bool:
        """The row of a path's working version, and what Git's entry for it is told.
        False if the file limit left no room for it."""
        taken = self.taken
        if not self._room(path, directory):
            return False
        status = self.changed.get(path)
        now = self._now(path)
        named = classify.of_path(path)
        about: dict[str, Any] = {
            "kind": named.kind,
            "language": named.language,
            "decided_by": named.by,
        }
        if self._inside_nested(path):
            row = Row(path, WORKING, OMITTED,
                      "inside a nested repository: not opened, and not kept", **about)  # fmt: skip
        elif now == "unreachable":
            row = Row(path, WORKING, OMITTED,
                      "it could not be looked at: whether it is there is not known", **about)  # fmt: skip
        elif now == "directory":
            row = Row(path, WORKING, ABSENT, "a directory is at its path now", **about)
        elif now is None:
            row = Row(path, WORKING, ABSENT, "deleted in the working tree", **about)
        elif (
            not untracked
            and (status is None or status.index_oid is None)
            and git.ignored(self.root, [path])
        ):
            # A file at a path the index no longer has is an untracked file, and one
            # Git ignores is not opened (I-1-B2.2). What `_unknown` found was asked already.
            row = Row(path, WORKING, OMITTED, "Git ignores it: not opened, and not kept", **about)
        else:
            row = _of_the_working_tree(self.held, path, self.limits, taken, self.sensitive, False)
        taken.rows.append(row)
        said = (
            f"read and kept: {row.content}"
            if row.content
            else f"not kept: {row.state} ({row.reason})"
        )
        if status is None:
            taken.dirty.append(Dirty(path, "untracked", "??", working=said))
        else:
            self.working[path] = said
        return True

    def _unknown(self, directory: str, known: set[str]) -> tuple[list[str], list[str]]:
        """What is in a directory of the working tree that Git does not track and does
        not ignore: its files, and its directories. Relay lists the one directory itself,
        through the root it holds open, and asks Git only which of what it found is
        ignored: nothing below the directory is looked at (I-1-B1.3)."""
        try:
            here = _open_directory(self.held, directory)
        except FileNotFoundError, NotADirectoryError:
            return [], []  # not in the working tree, or not a directory there
        except OSError as cannot:
            if cannot.errno != errno.ELOOP:
                # Not looked into is not the same as holding nothing (I-1-B3.4).
                self.taken.gaps.append(
                    Gap(directory or ".", "untracked files not looked for",
                        f"it could not be opened: {cannot.strerror or cannot}")
                )  # fmt: skip
            return [], []
        found: list[tuple[str, bool]] = []
        try:
            with os.scandir(here) as listing:
                for each in listing:
                    path = f"{directory}/{each.name}" if directory else each.name
                    if path in known or path == OURS or each.name == ".git":
                        continue
                    if len(found) >= max(self.limits.files, WIDEST):
                        self.taken.gaps.append(
                            Gap(directory or ".", "untracked files not looked for",
                                f"it holds more than {max(self.limits.files, WIDEST)} entries that are not tracked")
                        )  # fmt: skip
                        return [], []
                    found.append((path, each.is_dir(follow_symlinks=False)))
        except OSError as cannot:
            self.taken.gaps.append(
                Gap(
                    directory or ".",
                    "untracked files not looked for",
                    cannot.strerror or str(cannot),
                )
            )
            return [], []
        finally:
            os.close(here)
        if not found:
            return [], []
        try:
            ignored = git.ignored(self.root, [path for path, _ in found])
        except git.GitFailed as failed:
            self.taken.gaps.append(
                Gap(directory or ".", "untracked files not looked for", str(failed))
            )
            return [], []
        return (
            [path for path, is_directory in found if not is_directory and path not in ignored],
            [path for path, is_directory in found if is_directory and path not in ignored],
        )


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


def _of_the_working_tree(
    held: int, path: str, limits: Limits, taken: Taken, sensitive: tuple[str, ...], deleted: bool
) -> Row:
    """The working version of a path, read relative to the checkout's root held open, one
    component at a time, following no link (I-2.6); and its bytes, to be kept. Every
    limit is asked before a byte of it is read."""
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
    held_bytes = sum(len(each) for each in taken.kept.values())

    def allowed(size: int) -> str | None:
        if size > limits.largest:
            return f"larger than {limits.largest} bytes: not kept"
        if held_bytes + size > limits.kept:
            return f"the limit of {limits.kept} bytes kept was reached"
        if taken.read + min(size, limits.read_a_file) > limits.read:
            return f"the limit of {limits.read} bytes read was reached"
        return None

    try:
        data, size, refused = _read_inside(held, path, limits.largest, allowed)
    except FileNotFoundError, NotADirectoryError:
        return Row(path, WORKING, ABSENT, "not in the working tree", **named)
    except OSError as cannot:
        return Row(path, WORKING, OMITTED, f"it could not be read: {cannot.strerror or cannot}",
                   **named)  # fmt: skip
    if data is None:
        return Row(path, WORKING, OMITTED, refused or f"larger than {limits.largest} bytes: not kept",
                   size=size, **named)  # fmt: skip
    digest = hashlib.sha256(data).hexdigest()
    taken.kept[digest] = data
    taken.kept_by_path[path] = digest
    taken.read += min(len(data), limits.read_a_file)
    found = classify.with_content(by_path, data[: limits.read_a_file])
    state = METADATA if found.kind == "binary" else CLASSIFIED
    return Row(path, WORKING, state, "binary: classified by its first bytes" if state == METADATA
               else None, found.kind, found.language, found.by, size, f"sha256:{digest}")  # fmt: skip


def _open_directory(held: int, directory: str) -> int:
    """A directory under the root held open, reached one component at a time, refusing a
    link at each: no path is resolved from the top again."""
    at = os.dup(held)
    try:
        for part in directory.split("/") if directory else ():
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
            os.close(at)
            at = below
    except BaseException:
        os.close(at)
        raise
    return at


def _read_inside(
    held: int, path: str, largest: int, allowed: Callable[[int], str | None] | None = None
) -> tuple[bytes | None, int, str | None]:
    """A regular file under the root held open, without following a link at any step.
    Its size is asked of the open file, and `allowed` is asked about that size, before a
    byte is read: None for its bytes, and why, if it is not to be read."""
    directory, _, name = path.rpartition("/")
    at = _open_directory(held, directory)
    try:
        file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
    finally:
        os.close(at)
    try:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode):
            raise OSError(0, "not a regular file")
        refused = allowed(about.st_size) if allowed else None
        if refused is None and about.st_size > largest:
            refused = f"larger than {largest} bytes"
        if refused is not None:
            return None, about.st_size, refused
        data = b""
        while len(data) <= about.st_size:
            more = os.read(file, min(1024 * 1024, about.st_size + 1 - len(data)))
            if not more:
                break
            data += more
        if len(data) > about.st_size:
            return None, len(data), "it grew while it was being read"
        return data, len(data), None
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
