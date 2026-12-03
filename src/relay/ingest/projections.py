"""What an ingestion run publishes into the checkout (slice I-1): its manifest and its
report, made from what is recorded and from nothing else, so that either can be made
again byte for byte without the repository being read.

They go under `.relay/ingest/` of the checkout's root and nowhere else. Every directory
on the way is opened relative to the one before, from the root held open, refusing a
link at each (I-2.6). A file that is there and is not exactly what Relay wrote is a
person's: it is left, and said to have been (I-2.5)."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
import uuid
from collections import Counter
from datetime import UTC
from pathlib import Path
from typing import Any, Self

MANIFEST, REPORT = "manifest.yaml", "report.md"
SCHEMA = "relay.ingest.manifest/1"
# How many paths a report lists under one heading before it says how many more there are.
LISTED = 200

STATUS_SENTENCE = (
    "Relay uses Git's status for what has changed, and takes its inventory content from "
    "committed blobs."
)
SENSITIVE_SENTENCE = (
    "Relay does not open, and does not keep, the working copy of a file that Git ignores "
    "or that matches the project's sensitive-file rules. Git itself may read a tracked "
    "file to tell whether it has changed."
)


class Boundary(Exception):
    """Something on the way to where a projection is written is not a real directory
    inside the checkout. Nothing was written through it."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _q(value: Any) -> str:
    """A scalar as YAML: JSON's form of it, which YAML reads as the same value."""
    return json.dumps(value, ensure_ascii=False)


def render(run: dict[str, Any]) -> dict[str, bytes]:
    """The manifest and the report of a run, from its record: `run` is the run's row,
    with its `rows`, `dirty` and `gaps`."""
    rows, dirty, gaps = run["rows"], run["dirty"], run["gaps"]
    states = Counter(each["state"] for each in rows)
    kinds = Counter(each["kind"] or "unknown" for each in rows)
    languages = Counter(each["language"] for each in rows if each["language"])
    identity = str(run["run_id"])
    # Runs recorded before projections had a format rendered an instant as the session
    # gave it. What was published for them is made again as it was; a run of format 2
    # or later says every instant in UTC (I-2-B1.7, I-2-B2.2).
    in_utc = (run.get("projection_format") or 1) >= 2

    def instant(at: Any) -> str:
        return str((at.astimezone(UTC) if in_utc else at).isoformat())

    generated = instant(run["generated_at"])
    configuration = run["configuration"]
    head = (
        f"# Written by Relay Ingest. Run {identity}.\n"
        "# Relay replaces this file only while it is exactly as Relay wrote it.\n"
    )
    said = [
        head.rstrip("\n"),
        f"schema: {_q(SCHEMA)}",
        f"run: {_q(identity)}",
        f"project: {_q(run['project_id'])}",
        f"generated_at: {_q(generated)}",
        'readiness: "not assessed"',
        "snapshot:",
        f"  commit: {_q(run['commit_hash'])}",
        f"  branch: {_q(run['branch'])}",
        f"  tree: {_q(run['tree'])}",
        f"  of_the_projects_trunk: {_q(run['on_trunk'])}",
        f"  working_versions_included: {_q(run['include_dirty'])}",
        "configuration:",
        f"  hash: {_q(run['configuration_hash'])}",
        *(f"  {name}: {_q(configuration[name])}" for name in sorted(configuration)),
        f"classifier_version: {_q(run['classifier_version'])}",
        "inventory:",
        f"  version: {run['inventory_version']}",
        f"  digest: {_q(run['inventory_digest'])}",
        f"  paths: {len(rows)}",
        "coverage:",
        *(f"  {_q(name)}: {states[name]}" for name in sorted(states)),
        "kinds:",
        *(f"  {_q(name)}: {kinds[name]}" for name in sorted(kinds)),
        "languages:",
        *(f"  {_q(name)}: {languages[name]}" for name in sorted(languages)),
        "not_listed:" if gaps else "not_listed: []",
        *(
            f"  - {{directory: {_q(each['directory'])}, what: {_q(each['what'])}, "
            f'reason: {_q(each["reason"])}, files: "not known"}}'
            for each in gaps
        ),
        "working_tree:" if dirty else "working_tree: []",
        *(
            f"  - {{path: {_q(each['path'])}, change: {_q(each['change'])}, "
            f"git: {_q(each['how'])}, working_file: {_q(each['working'])}}}"
            for each in dirty
        ),
        f"report: {_q(f'runs/{identity}/{REPORT}')}",
    ]
    manifest = ("\n".join(said) + "\n").encode()

    def listed(title: str, lines: list[str]) -> list[str]:
        if not lines:
            return []
        more = len(lines) - LISTED
        return [
            f"## {title}",
            "",
            *lines[:LISTED],
            *([f"- and {more} more, which the store has"] if more > 0 else []),
            "",
        ]

    short = [each for each in rows if each["state"] != "classified"]
    # What is there: a path the working tree has deleted is in the coverage account,
    # and is not something found (I-1-B2.8).
    present = [each for each in rows if each["state"] != "absent"]
    roots = sorted(
        {each["path"].rpartition("/")[0] or "." for each in present if each["kind"] == "test"}
    )
    # Only the topmost of the directories that hold tests.
    roots = [each for each in roots if not any(each.startswith(other + "/") for other in roots)]
    found_section: list[str] = []
    for title, paths in (
        ("Manifests", [each["path"] for each in present if each["kind"] == "manifest"]),
        ("Lockfiles", [each["path"] for each in present if each["kind"] == "lockfile"]),
        ("Build files", [each["path"] for each in present if each["kind"] == "build"]),
        ("Continuous integration", [each["path"] for each in present if each["kind"] == "ci"]),
        ("Directories that hold tests", roots),
    ):
        found_section += listed(title, [f"- `{each}`" for each in paths])
    text = [
        (
            f"<!-- Written by Relay Ingest. Run {identity}. Relay replaces this file only "
            "while it is exactly as Relay wrote it. -->"
        ),
        f"# Inventory of {run['project_id']}",
        "",
        (
            "**Readiness has not been assessed.** This is an inventory of files, made without "
            "a model. An inventory is not an understanding: nothing here says what the system "
            "does, or whether it can be changed safely."
        ),
        "",
        f"- Run: `{identity}`",
        f"- Commit: `{run['commit_hash']}`"
        + (f" on `{run['branch']}`" if run["branch"] else ", with no branch")
        + ("" if run["on_trunk"] else ". **Not the project's trunk**"),
        f"- Generated: {generated}",
        f"- Classifier version: {run['classifier_version']}",
        "- Scope: "
        + (", ".join(f"`{each}`" for each in configuration["scopes"]) or "the whole checkout")
        + ". A scope is a path or a glob: components have not been discovered yet.",
        "- Provider calls: 0. Commands of the repository run: 0.",
        "",
        "## How this was observed",
        "",
        STATUS_SENTENCE
        + (
            " The working versions of changed and untracked files were read, and the bytes "
            "read are kept in Relay's store until the run is forgotten."
            if run["include_dirty"]
            else " No working file was read."
        ),
        "",
        SENSITIVE_SENTENCE,
        "",
        "## Coverage",
        "",
        f"{len(rows)} paths, each in one state.",
        "",
        "| State | Paths |",
        "| --- | ---: |",
        *(f"| {name} | {states[name]} |" for name in sorted(states)),
        "",
        "## What the files are",
        "",
        "| Kind | Paths |",
        "| --- | ---: |",
        *(f"| {name} | {kinds[name]} |" for name in sorted(kinds)),
        "",
        *(
            ["| Language | Paths |", "| --- | ---: |"]
            + [f"| {name} | {languages[name]} |" for name in sorted(languages)]
            + [""]
            if languages
            else []
        ),
        *found_section,
        *listed(
            "Not listed",
            [
                f"- `{each['directory']}`: {each['what']}. {each['reason']}. How many files "
                "it holds is not known."
                for each in gaps
            ],
        ),
        *listed(
            "Paths short of classified",
            [f"- `{each['path']}`: {each['state']}. {each['reason']}" for each in short],
        ),
        *listed(
            "The working tree, as Git reported it",
            [f"- `{each['path']}`: {each['change']}. {each['working']}" for each in dirty],
        ),
    ]
    if run.get("forgotten_at") is not None:
        gone = [each["path"] for each in rows if each["version"] == "working" and each["content"]]
        text += [
            "## Forgotten",
            "",
            (
                f"The bytes this run kept were removed on {instant(run['forgotten_at'])}. "
                f"The content of {len(gone)} path(s) can no longer be reproduced:"
            ),
            "",
            *(f"- `{each}`" for each in gone[:LISTED]),
            "",
        ]
    return {MANIFEST: manifest, REPORT: ("\n".join(text).rstrip("\n") + "\n").encode()}


def _below(held: int, name: str) -> int:
    """A directory under one held open: made if it is not there, and opened without
    following a link."""
    try:
        os.mkdir(name, 0o755, dir_fd=held)
    except FileExistsError:
        pass
    except OSError as cannot:
        raise Boundary(f"{name} could not be made: {cannot.strerror}") from None
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=held)
    except OSError:
        raise Boundary(
            f"{name} is not a directory inside the checkout: a link, or something else, is "
            "there, and nothing is written through it"
        ) from None


class Place:
    """`.relay/ingest/` of a checkout, held open."""

    def __init__(self, root: Path, identity: tuple[int, int] | None = None) -> None:
        self._held: list[int] = []
        try:
            top = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as cannot:
            raise Boundary(f"the checkout could not be opened: {cannot.strerror}") from None
        about = os.fstat(top)
        if identity is not None and (about.st_dev, about.st_ino) != identity:
            # Another directory has taken the checkout's place at its path (I-1-B1.6).
            os.close(top)
            raise Boundary(
                f"{root} is no longer the directory this run is of: nothing is written there"
            )
        self._held.append(top)
        try:
            self._held.append(_below(top, ".relay"))
            self.ingest = _below(self._held[-1], "ingest")
            self._held.append(self.ingest)
        except Boundary:
            self.close()
            raise

    def knowledge(self) -> int:
        """`.relay/knowledge/`, where the accepted theory's files are (I-7)."""
        held = _below(self._held[1], "knowledge")
        self._held.append(held)
        return held

    def of_run(self, run: str) -> int:
        runs = _below(self.ingest, "runs")
        self._held.append(runs)
        mine = _below(runs, run)
        self._held.append(mine)
        return mine

    def close(self) -> None:
        for each in self._held:
            os.close(each)
        self._held.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def existing(held: int, name: str) -> bytes | None | bool:
    """What is at a name: its bytes; None if nothing is; False if what is there is not
    a regular file that can be read, which is nothing Relay wrote."""
    try:
        file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=held)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    try:
        with os.fdopen(file, "rb") as reading:
            return reading.read()
    except OSError:
        return False


def _temporary(held: int, name: str, data: bytes, ending: str = "tmp") -> str:
    temporary = f".{name}.{uuid.uuid4().hex}.{ending}"
    file = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=held
    )
    try:
        with os.fdopen(file, "wb") as writing:
            writing.write(data)
            writing.flush()
            os.fsync(writing.fileno())
    except BaseException:
        os.unlink(temporary, dir_fd=held)
        raise
    return temporary


def create(held: int, name: str, data: bytes) -> bool:
    """Write a file where there is none. False, and nothing written, if one is there."""
    temporary = _temporary(held, name, data)
    try:
        os.link(temporary, name, src_dir_fd=held, dst_dir_fd=held, follow_symlinks=False)
    except FileExistsError:
        return False
    finally:
        os.unlink(temporary, dir_fd=held)
    return True


def replace(held: int, name: str, data: bytes) -> None:
    """Put a file in place of whatever is at its name, in one rename."""
    temporary = _temporary(held, name, data)
    try:
        os.rename(temporary, name, src_dir_fd=held, dst_dir_fd=held)
    except BaseException:
        os.unlink(temporary, dir_fd=held)
        raise


def write_own(held: int, name: str, data: bytes) -> str | None:
    """A run's own file: written if it is not there, left if it is. Returns what to tell
    the person if what is there is not what Relay wrote, else None."""
    there = existing(held, name)
    if there is None and create(held, name, data):
        return None
    if there is None:
        there = existing(held, name)
    if there == data:
        return None
    return (
        f"{name} is not as Relay wrote it: it has been edited, or is not Relay's. It is "
        "left as it is"
    )


def exchange(held: int, one: str, other: str) -> None:
    """Exchange two files of a directory in one step: at no instant is either name
    without a file. The system's own call for it, on macOS and on Linux."""
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        swap, flag = library.renameatx_np, 0x2  # RENAME_SWAP
    else:
        swap, flag = library.renameat2, 0x2  # RENAME_EXCHANGE
    swap.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if swap(held, os.fsencode(one), held, os.fsencode(other), flag) != 0:
        failed = ctypes.get_errno()
        raise OSError(failed, os.strerror(failed))


def advance(held: int, name: str, data: bytes, ours: set[str]) -> str | None:
    """Put a file Relay shares between runs in place of the one there, if the one there
    is one Relay wrote: `ours` is the digests of everything Relay has published at this
    name.

    The new file is exchanged with the old in one step, so a reader finds a whole file
    at the name at every instant (I-1-B3.5). What came out of the exchange is then what
    is judged: if it is not Relay's, a person saved it just before, and it is exchanged
    back, so their edit is never written over (I-1-B1.7). Returns what to tell the
    person if the file was left, else None."""
    left = (
        f"{name} is not as Relay wrote it: it has been edited, or is not Relay's. It is "
        "left as it is, and does not show this run"
    )
    # What an interrupted advance took out and never dealt with.
    for each in sorted(os.listdir(held)):
        if each.startswith(f".{name}.") and each.endswith(".aside"):
            _settle(held, name, each, ours)
    there = existing(held, name)
    if there is None:
        if create(held, name, data):
            return None
        there = existing(held, name)
    if there == data:
        return None
    if not isinstance(there, bytes) or digest(there) not in ours:
        return left
    aside = _temporary(held, name, data, ending="aside")
    try:
        exchange(held, aside, name)
    except FileNotFoundError:
        # Nothing at the name any more: taken away since it was read.
        os.unlink(aside, dir_fd=held)
        return None if create(held, name, data) else left
    except BaseException:
        os.unlink(aside, dir_fd=held)
        raise
    # `aside` now holds what was at the name at that instant.
    was = existing(held, aside)
    if isinstance(was, bytes) and digest(was) in ours:
        os.unlink(aside, dir_fd=held)
        return None
    exchange(held, aside, name)  # theirs back at the name; ours out again
    os.unlink(aside, dir_fd=held)
    return left


def _settle(held: int, name: str, aside: str, ours: set[str]) -> None:
    """Deal with a file an interrupted advance left out: removed if Relay wrote it. A
    person's is kept beside the name, under one that says what it is."""
    was = existing(held, aside)
    if isinstance(was, bytes) and digest(was) in ours:
        os.unlink(aside, dir_fd=held)
        return
    os.rename(aside, f"{name}.edited-{uuid.uuid4().hex[:8]}", src_dir_fd=held, dst_dir_fd=held)
