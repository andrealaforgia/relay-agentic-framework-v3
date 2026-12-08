"""A safe test baseline (slice I-5): what may be run, of what, and what a run of it
showed.

A verification command is proposed before anything runs: an argv, never a shell line,
in a directory of the checkout. Nothing runs without the Product Owner's grant, which is
of one proposal, one export, one image and one limit of time. What runs, runs against an
export of the run's commit, never the working tree: the files of the inventory that may
be shown, at their committed content.

Nothing here runs anything: that is `relay.ingest.sandbox`. Nothing here makes a
behaviour observed: an execution is a record that a command exited as it did, in that
image, at that commit."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest import claims, git, inventory, package
from relay.ingest.runs import Refused
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

MOST_FILES = 20_000
MOST_BYTES = 512 * 1024 * 1024
MANIFEST = 256 * 1024
MOST_ARGUMENTS = 64
LONGEST_ARGUMENT = 1000
DEFAULT_TIMEOUT = 120
LONGEST_TIMEOUT = 300
DEFAULT_USES = 3
MOST_USES = 20
DEFAULT_DAYS = 7
LONGEST_DAYS = 30

SENSITIVE = "matches the sensitive-file rules"
SUBMODULE = "is a submodule, whose content is not in this repository"
NOT_READ = "was not read by the inventory"
EXCLUDED = "was excluded by the inventory"
# The states of an inventory row whose path may be exported, if nothing else forbids
# it. A file deleted in the working tree is still of the commit (I-5-B1.1).
MAY_EXPORT = ("classified", "metadata only", "absent")
NOT_COMMITTED = "is not in the commit: only committed content is run"
LINK = "is a link that does not lead to an exported file of this checkout"
UNAVAILABLE = "has content that is not in the repository's store"
NOTHING_RECOGNISED = "nothing recognised"


@dataclass(frozen=True)
class Exported:
    path: str
    # The commit's mode of it: 100644, 100755, or 120000 for a link.
    mode: str
    oid: str
    size: int
    link_target: str | None = None


@dataclass
class Export:
    """What a granted command may read: nothing else of the project is mounted."""

    files: list[Exported] = field(default_factory=list)
    left_out: list[tuple[str, str]] = field(default_factory=list)
    # What the run did not list. Their paths and number are not known.
    not_listed: list[str] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(each.size for each in self.files)

    @property
    def identity(self) -> str:
        """Of the exported paths with their modes and content, and of what was left out
        and why: a grant names it, and an execution is of it (I-5.2)."""
        said = hashlib.sha256()
        for each in self.files:
            said.update(
                f"{each.path}\x1f{each.mode}\x1f{each.oid}\x1e".encode("utf-8", "surrogateescape")
            )
        said.update(b"\x1d")
        for path, reason in self.left_out:
            said.update(f"{path}\x1f{reason}\x1e".encode("utf-8", "surrogateescape"))
        return said.hexdigest()

    def paths(self) -> set[str]:
        return {each.path for each in self.files}

    def counts(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for _, reason in self.left_out:
            found[reason] = found.get(reason, 0) + 1
        return dict(sorted(found.items()))


def _tree(root: Path, commit: str) -> dict[str, tuple[str, str, str, int | None]]:
    """Every entry of a commit, by path: its mode, kind, object and size. From Git's
    objects, by the trusted Git: no checkout, filter, hook or attribute is run."""
    try:
        said = git._run(root, "ls-tree", "-r", "-z", "--long", commit)
    except git.GitFailed as failed:
        raise Refused(f"the commit's tree could not be listed: {failed}") from None
    entries = {}
    for line in said.split(b"\0"):
        if not line:
            continue
        about, _, name = line.partition(b"\t")
        mode, kind, oid, size = about.decode().split()
        entries[os.fsdecode(name)] = (mode, kind, oid, int(size) if size.isdigit() else None)
    return entries


def export_of(run: dict[str, Any]) -> Export:
    """The export a verification of this run would be given, decided from the run's
    record and its commit's tree: nothing is written. A file is in it where the
    inventory has it, may show it, and the commit has it. Its content is the commit's,
    whatever the run kept of a working version (I-5.1, I-5.2)."""
    tree = _tree(Path(run["root"]), run["commit_hash"])
    export = Export(
        not_listed=[f"{each['directory']}: {each['reason']}" for each in run["gaps"]],
        scopes=list(run["configuration"]["scopes"]),
    )
    candidates: dict[str, Exported] = {}
    links: dict[str, Exported] = {}
    # The rules the run was made with, asked of every path directly: whatever else its
    # row came to say, as where the file was deleted in the working tree (I-5-B1.1).
    rules = tuple(run["configuration"].get("sensitive") or inventory.SENSITIVE)
    for row in sorted(run["rows"], key=lambda each: os.fsencode(each["path"])):
        path, reason = row["path"], row["reason"] or ""
        why = None
        if "sensitive-file rules" in reason or inventory.is_sensitive(path, rules):
            why = SENSITIVE
        elif row["kind"] == "submodule":
            why = SUBMODULE
        elif path not in tree:
            why = NOT_COMMITTED
        elif tree[path][1] != "blob":
            why = SUBMODULE
        elif tree[path][3] is None:
            why = UNAVAILABLE
        elif row["state"] not in MAY_EXPORT and row["kind"] != "symlink":
            why = NOT_READ if row["state"] in ("unexamined", "omitted") else EXCLUDED
        if why is not None:
            export.left_out.append((path, why))
            continue
        mode, _, oid, size = tree[path]
        assert size is not None
        entry = Exported(path, mode, oid, size)
        (links if mode == "120000" else candidates)[path] = entry
    # A link is exported as a link only where it is relative and leads, inside the
    # export, to something exported. Nothing is followed on the host.
    directories = {
        "/".join(each.split("/")[:count]) for each in candidates for count in range(1, each.count("/") + 1)
    }  # fmt: skip
    for path, link in links.items():
        target = _link_target(Path(run["root"]), link)
        leads_to = (
            None
            if target is None or target.startswith("/")
            else posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
        )
        if leads_to is not None and (leads_to in candidates or leads_to in directories):
            candidates[path] = Exported(path, link.mode, link.oid, link.size, target)
        else:
            export.left_out.append((path, LINK))
    export.files = [candidates[each] for each in sorted(candidates, key=os.fsencode)]
    export.left_out.sort(key=lambda each: os.fsencode(each[0]))
    if clashing := sorted(package.one_name([each.path for each in export.files])):
        raise Refused(
            "there can be no export of this run: these paths are one name on some file "
            f"systems: {', '.join(clashing[:6])}" + (" and more" if len(clashing) > 6 else "")
        )
    if len(export.files) > MOST_FILES or export.size > MOST_BYTES:
        raise Refused(
            f"there can be no export of this run: it would be {len(export.files)} files and "
            f"{export.size} bytes, and an export is at most {MOST_FILES} files and {MOST_BYTES} "
            "bytes. A run of a narrower scope can be verified"
        )
    return export


def _link_target(root: Path, link: Exported) -> str | None:
    try:
        return os.fsdecode(git.blob(root, link.oid, 4096))
    except git.GitFailed:
        return None


# Detection, by rule, from committed manifests that are in the export (I-5.1, I-5-R2.2).


def _read(root: Path, entry: Exported) -> str | None:
    try:
        return git.blob(root, entry.oid, MANIFEST).decode("utf-8")
    except git.GitFailed, UnicodeDecodeError:
        return None


def _line_of(text: str, wanted: str) -> int:
    return next((n for n, line in enumerate(text.splitlines(), 1) if wanted in line), 1)


def detect(run: dict[str, Any], export: Export) -> tuple[list[dict[str, Any]], list[str]]:
    """The commands Relay proposes for a run, each with the committed lines it came
    from; and what it has to say of manifests it could make nothing of. A manifest that
    is not in the export gives no proposal: the command would never be given it."""
    root = Path(run["root"])
    by_path = {each.path: each for each in export.files if each.link_target is None}
    left_out = dict(export.left_out)
    found: list[dict[str, Any]] = []
    notes: list[str] = []

    def directory_of(path: str) -> str:
        return posixpath.dirname(path) or "."

    def proposal(rule: str, argv: list[str], path: str, line: int, needs: list[str]) -> None:
        found.append(
            {"rule": rule, "argv": argv, "directory": directory_of(path),
             "needs": {"recognised": needs, "otherwise": "not known"},
             "cited": {"path": path, "lines": [line, line], "commit": run["commit_hash"],
                       "content": "git:" + by_path[path].oid}}
        )  # fmt: skip

    manifests = ("package.json", "pyproject.toml", "pytest.ini", "go.mod", "Cargo.toml", "Makefile")
    for path, why in left_out.items():
        if posixpath.basename(path) in manifests:
            notes.append(f"{path} is a manifest, and gave no proposal: it {why}")
    with_pytest: set[str] = set()
    for path in sorted(by_path, key=os.fsencode):
        name = posixpath.basename(path)
        if name not in manifests:
            continue
        text = _read(root, by_path[path])
        if text is None:
            notes.append(f"{path} is a manifest, and could not be read as text")
            continue
        if name == "package.json":
            try:
                said = json.loads(text)
            except ValueError:
                notes.append(f"{path} is not JSON, and gave no proposal")
                continue
            scripts = said.get("scripts") if isinstance(said, dict) else None
            if isinstance(scripts, dict) and isinstance(scripts.get("test"), str):
                needs = [
                    f"it declares {each}, which this sandbox does not install"
                    for each in ("dependencies", "devDependencies")
                    if isinstance(said.get(each), dict) and said[each]
                ]
                proposal("npm test", ["npm", "test"], path, _line_of(text, '"test"'), needs)
        elif name in ("pyproject.toml", "pytest.ini"):
            marker = "[tool.pytest" if name == "pyproject.toml" else "[pytest]"
            if marker in text:
                needs = (
                    ["it declares dependencies, which this sandbox does not install"]
                    if re.search(r"^\s*dependencies\s*=", text, re.MULTILINE)
                    else []
                )
                needs.append("pytest, which the runner image may not have")
                proposal("pytest", ["python", "-m", "pytest"], path, _line_of(text, marker), needs)
                with_pytest.add(directory_of(path))
        elif name == "go.mod":
            proposal("go test", ["go", "test", "./..."], path, 1,
                     ["the Go toolchain, which the runner image may not have"])  # fmt: skip
        elif name == "Cargo.toml":
            proposal("cargo test", ["cargo", "test"], path, 1,
                     ["the Rust toolchain, which the runner image may not have"])  # fmt: skip
        elif name == "Makefile" and re.search(r"^test\s*:", text, re.MULTILINE):
            line = next(
                n for n, each in enumerate(text.splitlines(), 1) if re.match(r"test\s*:", each)
            )
            proposal("make test", ["make", "test"], path, line,
                     ["make, which the runner image may not have"])  # fmt: skip
    # Python's own runner, where a directory holds test files and no pytest is
    # configured at or above it.
    holders: dict[str, str] = {}
    for path in sorted(by_path, key=os.fsencode):
        name = posixpath.basename(path)
        if name.startswith("test_") and name.endswith(".py"):
            holders.setdefault(directory_of(path), path)
    for holder, first in holders.items():
        above = [holder] + [posixpath.dirname(holder)] * bool(posixpath.dirname(holder))
        component = (
            (posixpath.dirname(holder) or ".")
            if posixpath.basename(holder) in ("tests", "test")
            else holder
        )
        if any(each in with_pytest for each in (*above, component, ".")):
            continue
        start = posixpath.relpath(holder, component) if holder != component else "."
        found.append(
            {"rule": "unittest", "argv": ["python", "-m", "unittest", "discover", "-s", start],
             "directory": component, "needs": {"recognised": [], "otherwise": "not known"},
             "cited": {"path": first, "lines": [1, 1], "commit": run["commit_hash"],
                       "content": "git:" + by_path[first].oid}}
        )  # fmt: skip
    return found, notes


def _digest(argv: list[str], directory: str) -> str:
    return hashlib.sha256(json.dumps([argv, directory]).encode()).hexdigest()


def checked(argv: Any, directory: Any, export: Export) -> tuple[list[str], str]:
    """A command as it can be proposed: an argv and a directory of the export."""
    if (
        not isinstance(argv, list)
        or not argv
        or len(argv) > MOST_ARGUMENTS
        or not all(isinstance(each, str) and len(each) <= LONGEST_ARGUMENT for each in argv)
        or not argv[0]
        or not claims._can_store(argv)
    ):
        raise Refused(
            f"a command is a program and its arguments: at most {MOST_ARGUMENTS}, each text "
            f"of at most {LONGEST_ARGUMENT} characters. It is not a shell line"
        )
    if (
        not isinstance(directory, str)
        or not directory
        or directory.startswith("/")
        or ".." in directory.split("/")
        or not claims._can_store(directory)
    ):
        raise Refused("a command is run in a directory of the checkout, or in `.`")
    directory = posixpath.normpath(directory)
    if directory != "." and not any(each.startswith(directory + "/") for each in export.paths()):
        raise Refused(
            f"{directory} is not a directory of what this run would export: there would be "
            "nothing there to run it in"
        )
    return list(argv), directory


async def propose_in(
    connection: Connection, run: dict[str, Any], export: Export, argv: Any, directory: Any,
    by: str, *, origin: str = "person", rule: str | None = None,
    needs: dict[str, Any] | None = None, cited: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:  # fmt: skip
    """Record a proposal, once: the same command in the same directory of the same run
    is the same proposal, whoever proposes it again. The row, and whether it is new."""
    argv, directory = checked(argv, directory, export)
    # Under the lock a publication's acceptance holds: a proposal is either among what a
    # theory was built from, or after it (I-7-B3.5).
    from relay.ingest import runs

    await runs._lock(connection, run["project_id"])
    digest = _digest(argv, directory)
    before = await (
        await connection.execute(
            "SELECT * FROM ingest_verify_proposals WHERE run_id = %s AND digest = %s",
            (run["run_id"], digest),
        )
    ).fetchone()
    if before is not None:
        return dict(before), False
    row = await (
        await connection.execute(
            "INSERT INTO ingest_verify_proposals (proposal_id, run_id, project_id, origin, rule, "
            "argv, directory, needs, cited, digest, proposed_by) VALUES "
            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                uuid.uuid7(), run["run_id"], run["project_id"], origin, rule, Jsonb(argv),
                directory, Jsonb(needs or {"recognised": [], "otherwise": "not known"}),
                Jsonb(cited) if cited else None, digest, by,
            ),
        )
    ).fetchone()  # fmt: skip
    assert row is not None
    await append_event(
        connection, run["project_id"], "ingest.verification.proposed",
        subject_id=str(row["proposal_id"]),
        payload={"run": str(run["run_id"]), "proposal": str(row["proposal_id"]), "argv": argv,
                 "directory": directory, "origin": origin, "by": by},
    )  # fmt: skip
    return dict(row), True


# Grants.


async def proposal_of(connection: Connection, project_id: str, named: str) -> dict[str, Any] | None:
    try:
        identity = uuid.UUID(named)
    except ValueError:
        return None
    row = await (
        await connection.execute(
            "SELECT * FROM ingest_verify_proposals WHERE proposal_id = %s AND project_id = %s",
            (identity, project_id),
        )
    ).fetchone()
    return dict(row) if row else None


async def grant_of(
    connection: Connection, proposal: uuid.UUID, *, lock: bool = False
) -> dict[str, Any] | None:
    """The latest revision of a proposal's grant, with whether it is in force now by the
    database's clock and has an execution left."""
    row = await (
        await connection.execute(
            "SELECT *, standing = 'in_force' AND until > clock_timestamp() AS in_force "
            "FROM ingest_verify_grants WHERE proposal_id = %s ORDER BY revision DESC LIMIT 1"
            + (" FOR UPDATE" if lock else ""),
            (proposal,),
        )
    ).fetchone()
    return dict(row) if row else None


def as_shown(grant: dict[str, Any] | None) -> str:
    """What a decision about a grant is held to: the revision shown, and how it stood."""
    if grant is None:
        return "none"
    standing = "in force" if grant["in_force"] else grant["standing"].replace("in_force", "expired")
    return f"revision {grant['revision']}, {standing}, {grant['used']} used"


async def allow(
    connection: Connection, proposal: dict[str, Any], *, timeout: int, uses: int, days: int,
    export_identity: str, image: str, by: str,
) -> dict[str, Any]:  # fmt: skip
    if not 0 < timeout <= LONGEST_TIMEOUT:
        raise Refused(f"--timeout is between 1 and {LONGEST_TIMEOUT} seconds")
    if not 0 < uses <= MOST_USES:
        raise Refused(f"--runs is between 1 and {MOST_USES}")
    if not 0 < days <= LONGEST_DAYS:
        raise Refused(f"a grant is for between 1 and {LONGEST_DAYS} days")
    before = await grant_of(connection, proposal["proposal_id"], lock=True)
    row = await (
        await connection.execute(
            "INSERT INTO ingest_verify_grants (proposal_id, revision, standing, timeout_seconds, "
            "uses, export_identity, image, until, stated_by) VALUES (%s, %s, 'in_force', %s, %s, "
            "%s, %s, clock_timestamp() + make_interval(days => %s), %s) RETURNING *",
            (proposal["proposal_id"], (before["revision"] if before else 0) + 1, timeout, uses,
             export_identity, image, days, by),
        )
    ).fetchone()  # fmt: skip
    assert row is not None
    await append_event(
        connection, proposal["project_id"], "ingest.verification.granted",
        subject_id=str(proposal["proposal_id"]),
        payload={"proposal": str(proposal["proposal_id"]), "run": str(proposal["run_id"]),
                 "revision": row["revision"], "timeout_seconds": timeout, "executions": uses,
                 "export": export_identity, "image": image, "until": row["until"].isoformat(),
                 "network": "none", "by": by},
    )  # fmt: skip
    return dict(row)


async def disallow(
    connection: Connection, proposal: dict[str, Any], by: str
) -> dict[str, Any] | None:
    before = await grant_of(connection, proposal["proposal_id"], lock=True)
    if before is None or not before["in_force"]:
        return None
    row = await (
        await connection.execute(
            "INSERT INTO ingest_verify_grants (proposal_id, revision, standing, used, stated_by) "
            "VALUES (%s, %s, 'withdrawn', %s, %s) RETURNING *",
            (proposal["proposal_id"], before["revision"] + 1, before["used"], by),
        )
    ).fetchone()
    assert row is not None
    await append_event(
        connection, proposal["project_id"], "ingest.verification.grant_withdrawn",
        subject_id=str(proposal["proposal_id"]),
        payload={"proposal": str(proposal["proposal_id"]), "revision": row["revision"], "by": by},
    )  # fmt: skip
    return dict(row)


def preview(run: dict[str, Any], proposal: dict[str, Any], export: Export) -> str:
    """What a grant would let a command read, said before it is given (I-5.2,
    I-5-R2.2): what is exported, what is left out and why, and what the run did not
    list, whose number is not known. Everything a repository supplied is between quotes,
    on one line, as it is: a name cannot become a line of the decision (I-5-B1.7)."""
    quoted = claims.quoted
    said = [
        f"Command: {json.dumps(proposal['argv'])}",
        f"Run in: {quoted(proposal['directory'])} of the export, at commit {run['commit_hash']}",
        "",
        (
            f"It can read {len(export.files)} file(s), {export.size} bytes: every exported "
            "file of the run, and it can print any of them."
        ),
    ]
    counts = export.counts()
    if counts:
        said.append("Left out of the export:")
        said += [f"  {count} that {reason}" for reason, count in counts.items()]
        said += [f"    {quoted(path)}" for path, _ in export.left_out[:20]]
        if len(export.left_out) > 20:
            said.append(f"    and {len(export.left_out) - 20} more: `relay ingest verify export`")
    else:
        said.append("Nothing the run listed is left out of the export.")
    if export.scopes:
        covered = ", ".join(quoted(each) for each in export.scopes)
        said.append(f"The run covers only: {covered}. Nothing else is exported.")
    for gap in export.not_listed:
        said.append(
            f"Not listed by the run, and so not exported; how many is not known: {quoted(gap)}"
        )
    return "\n".join(said)


# What is made of an execution: kept apart from what the engine said of it (I-5.6).

_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
_UNITTEST_END = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \((.*)\))?\s*$", re.MULTILINE)
_PYTEST_END = re.compile(r"^=+ (.*?) in [\d.]+s(?: \([^)]*\))? =+\s*$", re.MULTILINE)
_PYTEST_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")
_PYTEST_CATEGORIES = ("passed", "failed", "error", "skipped", "xfailed", "xpassed", "deselected")
# What pytest ran, of those: a test that was expected to fail was run.
_PYTEST_RAN = ("passed", "failed", "error", "xfailed", "xpassed")
# Signs that a command failed for the sandbox, each by name. A sign is a line that
# matched, and nothing is concluded from it beyond that it was printed.
DIAGNOSTICS = (
    ("a write was refused by a read-only file system", re.compile(r"Read-only file system")),
    (
        "the network could not be reached, or a name not resolved",
        re.compile(
            r"Temporary failure in name resolution|Name or service not known|"
            r"Network is unreachable|Could not resolve host|getaddrinfo|ENETUNREACH|EAI_AGAIN"
        ),
    ),
    (
        "a module, package or program is not installed in the runner image",
        re.compile(
            r"ModuleNotFoundError|No module named|Cannot find module|command not found|"
            r"executable file not found|: not found$"
        ),
    ),
)


def interpret(
    stdout: dict[str, Any] | None, stderr: dict[str, Any] | None
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """A runner's own report, attributed to the rule that recognised it, and the signs
    of the sandbox that were printed. A report is taken only from a stream whose capture
    is complete: otherwise it is not established, which is not a count of zero
    (I-5-R2.7). Everything is read from the text as it was kept, redacted."""
    streams = [each for each in (stdout, stderr) if each]
    signs: list[dict[str, str]] = []
    for name, stream in (("stdout", stdout), ("stderr", stderr)):
        for line in ((stream or {}).get("text") or "").splitlines():
            for rule, pattern in DIAGNOSTICS:
                if pattern.search(line) and not any(each["rule"] == rule for each in signs):
                    signs.append({"rule": rule, "stream": name, "line": line[:300]})
    # One summary in all that the command wrote, or none is taken. Two suites are two
    # results, on one stream or on both, and neither is the command's; and where a
    # stream is not whole as kept, that there is only one cannot be said (I-5-B1.8,
    # I-5-B2.4).
    report = None
    whole = all(each["capture"] == "complete" and not each["text_note"] for each in streams)
    text = "\n".join(each["text"] or "" for each in streams) if whole else ""
    ran, ends = _UNITTEST_RAN.findall(text), list(_UNITTEST_END.finditer(text))
    last = _PYTEST_END.findall(text)
    if len(ran) == 1 and len(ends) == 1 and not last:
        # Every category unittest names, and its own verdict: a suite it calls FAILED
        # for an unexpected success has no failure or error to count (I-5-B3.5).
        counts = {"ran": int(ran[0]), "failures": 0, "errors": 0, "skipped": 0,
                  "expected_failures": 0, "unexpected_successes": 0}  # fmt: skip
        for part in (ends[0].group(2) or "").split(","):
            name, _, number = part.strip().partition("=")
            name = name.strip().replace(" ", "_")
            if name in counts and number.isdigit():
                counts[name] = int(number)
        report = {"by": "unittest's own summary", "verdict": ends[0].group(1), "counts": counts}
    elif len(last) == 1 and not ran:
        found = {
            "error" if name.startswith("error") else name: int(number)
            for number, name in _PYTEST_COUNT.findall(last[0])
        }
        if found or "no tests ran" in last[0]:
            # Every category pytest named is kept as it named it.
            counts = {name: found.get(name, 0) for name in _PYTEST_CATEGORIES}
            counts["ran"] = sum(counts[name] for name in _PYTEST_RAN)
            failed = counts["failed"] or counts["error"]
            report = {"by": "pytest's own summary", "counts": counts,
                      "verdict": "FAILED" if failed else "NO TESTS RAN" if not counts["ran"] else "OK"}  # fmt: skip
    return report, signs


def _failed_tests(report: dict[str, Any] | None) -> bool:
    counts = (report or {}).get("counts") or {}
    return (report or {}).get("verdict") == "FAILED" or any(
        counts.get(each, 0) for each in ("failures", "errors", "failed", "error")
    )


def label_of(row: dict[str, Any]) -> str:
    """What an execution is called, derived from what is recorded of it and never
    stored: the engine's facts first, the runner's report second (I-5.6)."""
    if row["state"] != "ended":
        if (row.get("facts") or {}).get("pending") is not None:
            return "not settled: the engine has still to be asked how it ended"
        return "cleanup owed" if row["cleanup_owed"] else "under way"
    ended, facts = row["ended_as"], row["facts"] or {}
    if ended != "exited":
        return {"not launched": "did not start", "its time ran out": "stopped at its deadline",
                "killed for memory": "killed for memory"}.get(ended, "not known")  # fmt: skip
    code = (facts.get("subject") or {}).get("exit_code")
    report, signs = row["report"], row["diagnostics"] or []
    complete = all((row[each] or {}).get("capture") == "complete" for each in ("stdout", "stderr"))
    if code == 0:
        if not complete:
            return "passed, output incomplete"
        if report is not None and report["counts"].get("ran") == 0:
            return "passed, and ran no tests"
        return "passed"
    if _failed_tests(report):
        return "tests failed, by the runner's report"
    if signs:
        return "failed, with signs of the sandbox"
    return "failed"


def _stream_shown(row: dict[str, Any], name: str) -> dict[str, Any] | None:
    """A stream as it may be shown. Until the execution is settled, what was read of it
    is provisional: how many bytes and their digest are shown, and no text, since
    settlement may yet find that the text cannot stand (I-5-B3.2)."""
    stream: dict[str, Any] | None = row[name]
    if stream is None or row["state"] == "ended":
        return stream
    return {
        "capture": "provisional",
        "bytes_received": stream["bytes_received"],
        "sha256_of_bytes_received": stream["sha256_of_bytes_received"],
        "text": None,
        "text_note": "not shown until the execution is settled",
    }


def as_shown_execution(row: dict[str, Any]) -> dict[str, Any]:
    facts = row["facts"] or {}
    return {
        "execution": str(row["execution_id"]),
        "run": str(row["run_id"]),
        "proposal": str(row["proposal_id"]),
        "grant_revision": row["grant_revision"],
        "state": row["state"],
        "outcome": label_of(row),
        "ended": row["ended_as"],
        "reason": row["reason"],
        "argv": row["argv"],
        "directory": row["directory"],
        "image": row["image"],
        "export": row["export_identity"],
        "timeout_seconds": row["timeout_seconds"],
        "enforced_policy": row["policy"],
        "launched": facts.get("launched"),
        "exit_code": (facts.get("subject") or {}).get("exit_code")
        if row["ended_as"] == "exited" else None,
        "seconds_it_had": facts.get("seconds_it_had"),
        "engine": facts,
        "stdout": _stream_shown(row, "stdout"),
        "stderr": _stream_shown(row, "stderr"),
        "runner_report": (row["report"] or "not established")
        if row["state"] == "ended"
        else "not established",
        "signs_of_the_sandbox": row["diagnostics"] or [],
        "tool_versions": "not established",
        "observed_behaviour": "none: an execution makes no behaviour observed",
        "cleanup_owed": row["cleanup_owed"],
        "reserved_at": row["reserved_at"].isoformat(),
        "ended_at": row["ended_at"].isoformat() if row["ended_at"] else None,
    }  # fmt: skip


def compared(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any] | None:
    """Two executions as shown, compared: two facts and one label. None where they are
    not comparable at all: another command, export, image or limit of time, or one that
    did not end by exiting (I-5.6, I-5-R3.6)."""
    same = ("proposal", "export", "image", "timeout_seconds")
    if any(first[each] != second[each] for each in same):
        return None
    if first["ended"] != "exited" or second["ended"] != "exited":
        return None
    if (first["enforced_policy"] or {}).get("image") != (second["enforced_policy"] or {}).get(
        "image"
    ):
        return None
    exits = "the same" if first["exit_code"] == second["exit_code"] else "differ"
    reports = [each["runner_report"] for each in (first, second)]
    if any(each == "not established" for each in reports):
        counts = "could not be compared"
    else:
        # The runner's verdict with its counts: a suite that failed for an unexpected
        # success is not the same result as one that passed.
        alike = all(reports[0].get(each) == reports[1].get(each) for each in ("verdict", "counts"))
        counts = "the same" if alike else "differ"
    label = (
        "inconsistent" if "differ" in (exits, counts)
        else "not comparable" if counts == "could not be compared"
        else "consistent"
    )  # fmt: skip
    return {"executions": [first["execution"], second["execution"]], "exits": exits,
            "counts": counts, "label": label}  # fmt: skip


async def listing(connection: Connection, run: uuid.UUID) -> dict[str, Any]:
    """A run's proposals, each with its grant as it stands and its executions, and how
    the comparable ones compare."""

    async def rows(query: str) -> list[dict[str, Any]]:
        return [dict(each) for each in await (await connection.execute(query, (run,))).fetchall()]

    proposals = await rows(
        "SELECT * FROM ingest_verify_proposals WHERE run_id = %s ORDER BY proposed_at, proposal_id"
    )
    # An execution a refresh plan asked for, whose operation the operator skipped, does
    # not stand: its result and its use of the grant are shown, and it earns nothing of
    # a baseline (C-6, I-10-B3.14).
    set_aside = {
        str(each["execution_id"])
        for each in await rows(
            "SELECT execution_id FROM ingest_refresh_operations WHERE run_id = %s "
            "AND state = 'skipped' AND execution_id IS NOT NULL"
        )
    }
    executions = [
        {**as_shown_execution(each), "stands": str(each["execution_id"]) not in set_aside}
        for each in await rows(
            "SELECT * FROM ingest_verifications WHERE run_id = %s ORDER BY reserved_at"
        )
    ]
    said = []
    for proposal in proposals:
        grant = await grant_of(connection, proposal["proposal_id"])
        mine = [each for each in executions if each["proposal"] == str(proposal["proposal_id"])]
        comparisons = [
            made
            for index, each in enumerate(mine)
            for other in mine[index + 1 :]
            if (made := compared(each, other)) is not None
        ]
        labels = {each["label"] for each in comparisons}
        said.append(
            {
                "command": str(proposal["proposal_id"]),
                "argv": proposal["argv"],
                "directory": proposal["directory"],
                "proposed_by": proposal["proposed_by"],
                "from": proposal["rule"] or "a person",
                "cited": proposal["cited"],
                "needs": proposal["needs"],
                "grant": None if grant is None else {
                    "revision": grant["revision"], "in_force": grant["in_force"],
                    "standing": grant["standing"], "timeout_seconds": grant["timeout_seconds"],
                    "executions": grant["uses"], "used": grant["used"],
                    "until": grant["until"].isoformat() if grant["until"] else None,
                    "export": grant["export_identity"], "image": grant["image"],
                    "network": "none",
                },
                "executions": mine,
                "comparisons": comparisons,
                "across_executions": (
                    "inconsistent" if "inconsistent" in labels
                    else "consistent" if labels == {"consistent"}
                    else "not comparable" if labels
                    else "nothing to compare"
                ),
            }
        )  # fmt: skip
    return {"run": str(run), "commands": said,
            "note": "Nothing here makes a behaviour observed. An execution is a record that a "
                    "command exited as it did, in that image, at that commit, with no network."}  # fmt: skip
