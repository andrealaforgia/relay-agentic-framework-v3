"""Where a granted verification command is run (slice I-5): in a container on the local
engine, against an export of the run's commit, with nothing of the host.

The subject has no network, a read-only root, one read-only mount (the export), no
capabilities, a user of its own, and bounded memory, processes and CPU. Its time is
bounded by another container, the timer, whose process namespace it is put in: when the
timer's `sleep` ends, the kernel ends every process in that namespace, whatever the
subject does and whether or not anything of Relay's is alive (I-5-R3.1). The engine will
not start a subject into the namespace of a timer that has ended (I-5-R3.2).

The engine's own account of the created containers is compared with what was granted
before anything is started. What is kept of an execution is what the engine said of how
it ended, and what was read of its output, redacted before it is stored."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.application.redaction import Unclassifiable, redact_text
from relay.ingest import claims, git, runs, verify
from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event
from relay.testing.oracle import _TRUSTED_DIRECTORY, _docker_client, _kill

HOST = socket.gethostname()
SUBJECT_USER, TIMER_USER = "65534:65534", "65533:65533"
MOUNT = "/subject"
MEMORY, PROCESSES, CPUS = 512 * 1024 * 1024, 256, 1
TMPFS = "rw,noexec,nosuid,size=64m"
HELD = 4 * 1024 * 1024
KEPT_HEAD, KEPT_TAIL = 256 * 1024, 64 * 1024
HOUSEKEEPING = 60.0
NEVER = "0001-01-01T00:00:00Z"


class NotGranted(Refused):
    """Nothing runs without a grant in force: the Product Owner's to give (exit 3)."""

    code = 3


class Unfinished(Refused):
    """An earlier execution of the run is not settled, and nothing new is reserved."""


@dataclass(frozen=True)
class Owner:
    """Who may act for an execution: a process of a host, known by when it began."""

    host: str
    pid: int
    started: str

    @classmethod
    def this_process(cls) -> Owner:
        began = _began(os.getpid())
        if not began:
            # An owner that cannot be told from another process later is no owner: a
            # start time that is a guess would one day differ from the true one, and a
            # live caller be taken for gone (I-5-B2.3).
            raise Refused(
                "this process could not be identified to the system (`ps` did not answer): "
                "nothing was reserved or run"
            )
        return cls(HOST, os.getpid(), began)

    def is_gone(self) -> bool | None:
        """Whether that process is gone. None where it cannot be told: from another
        host, or where this host could not be asked. Not being able to see a process
        is not seeing that it is gone (I-5-B1.5)."""
        if self.host != HOST:
            return None
        began = _began(self.pid)
        if began is None:
            return None
        return began != self.started


def _began(pid: int) -> str | None:
    """When a process of this host began, as `ps` writes it; the empty text where there
    is no such process; None where `ps` could not be asked or did not answer plainly."""
    try:
        said = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
            check=False, timeout=20, env={"LC_ALL": "C", "PATH": os.defpath},
        )  # fmt: skip
    except OSError, subprocess.TimeoutExpired:
        return None
    if said.returncode == 0 and said.stdout.strip():
        return said.stdout.strip()
    # `ps` exits 1, saying nothing, for a process that is not there.
    if said.returncode == 1 and not said.stdout.strip() and not said.stderr.strip():
        return ""
    return None


@dataclass
class Stream:
    held: bytes = b""
    total: int = 0
    digest: str = ""
    ended: bool = False


@dataclass
class Attached:
    exit_code: int | None
    stdout: Stream
    stderr: Stream
    # The client was ended by Relay before the streams were: nothing can be said of
    # what was not read.
    cut: bool = False


class Engine:
    """The local engine, asked through its client with nothing of the operator's
    configuration. Every method is one question or one instruction."""

    async def _docker(self, *arguments: str, wait: float = HOUSEKEEPING) -> tuple[int, str, str]:
        executable, environment = _docker_client()
        process = await asyncio.create_subprocess_exec(
            executable, *arguments, cwd=_TRUSTED_DIRECTORY, env=environment,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True,
        )  # fmt: skip
        try:
            async with asyncio.timeout(wait):
                out, err = await process.communicate()
        except TimeoutError:
            return 124, "", "the engine did not answer in time"
        finally:
            await _kill(process)
        assert process.returncode is not None
        return process.returncode, out.decode(errors="replace"), err.decode(errors="replace")

    async def identity(self) -> str | None:
        code, out, _ = await self._docker("info", "--format", "{{.ID}}")
        return out.strip() or None if code == 0 else None

    async def image_id(self, image: str) -> str | None:
        code, out, _ = await self._docker("image", "inspect", "--format", "{{.Id}}", image)
        return out.strip() or None if code == 0 else None

    async def create_timer(self, name: str, image: str, seconds: int) -> str | None:
        """Create the timer, not started. Why it could not be, or None."""
        code, _, err = await self._docker(
            "create", "--name", name, "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--pids-limit", "8", "--memory", "16m",
            "--user", TIMER_USER, "--log-driver", "none", "--entrypoint", "sleep",
            image, str(seconds),
        )  # fmt: skip
        return None if code == 0 else err.strip() or "the engine did not create the timer"

    async def create_subject(
        self, name: str, timer: str, image: str, export: Path, directory: str, argv: list[str]
    ) -> str | None:
        workdir = MOUNT if directory == "." else f"{MOUNT}/{directory}"
        code, _, err = await self._docker(
            "create", "--name", name, "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--pids-limit", str(PROCESSES),
            "--memory", str(MEMORY), "--cpus", str(CPUS), "--user", SUBJECT_USER,
            "--tmpfs", f"/tmp:{TMPFS}", "--log-driver", "none",
            # Inside the timer's process namespace: its end is the subject's.
            "--pid", f"container:{timer}",
            "--workdir", workdir,
            # --mount, unlike --volume, fails when the source is missing.
            "--mount", f"type=bind,source={export},target={MOUNT},readonly",
            "--entrypoint", argv[0], image, *argv[1:],
        )  # fmt: skip
        return None if code == 0 else err.strip() or "the engine did not create the container"

    async def inspect(self, name: str) -> dict[str, Any] | None:
        """The engine's account of a container. None where it has none of that name;
        raises where the engine could not be asked."""
        code, out, err = await self._docker("inspect", "--type", "container", name)
        if code != 0:
            if "No such" in err or "no such" in err:
                return None
            raise EngineUnreachable(err.strip() or "the engine could not be asked")
        found = json.loads(out)
        return found[0] if found else None

    async def start(self, name: str) -> str | None:
        code, _, err = await self._docker("start", name)
        return None if code == 0 else err.strip() or "the engine did not start it"

    async def attach(self, name: str, wait: float) -> Attached:
        """Start the subject with its output attached, and read both streams to their
        end: all of it counted and hashed, the first of it held. Docker keeps no log
        of it; this is the only copy (I-5.5)."""
        executable, environment = _docker_client()
        process = await asyncio.create_subprocess_exec(
            executable, "start", "--attach", name, cwd=_TRUSTED_DIRECTORY, env=environment,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True,
        )  # fmt: skip
        assert process.stdout and process.stderr
        out, err = Stream(), Stream()
        reading = [
            asyncio.ensure_future(_read(process.stdout, out)),
            asyncio.ensure_future(_read(process.stderr, err)),
        ]
        cut = False
        try:
            async with asyncio.timeout(wait):
                await asyncio.gather(*reading)
                await process.wait()
        except TimeoutError:
            cut = True
        finally:
            for each in reading:
                each.cancel()
            await _kill(process)
        return Attached(None if cut else process.returncode, out, err, cut)

    async def remove(self, name: str) -> bool:
        code, _, err = await self._docker("rm", "--force", name)
        return code == 0 or "No such container" in err


class EngineUnreachable(Exception):
    """The engine could not be asked: nothing is concluded from that."""


async def _read(source: asyncio.StreamReader, into: Stream) -> None:
    digest = hashlib.sha256()
    held = bytearray()
    try:
        while chunk := await source.read(65536):
            digest.update(chunk)
            into.total += len(chunk)
            if len(held) < HELD:
                held += chunk[: HELD - len(held)]
        into.ended = True
    finally:
        into.held, into.digest = bytes(held), digest.hexdigest()


def discrepancies(
    subject: dict[str, Any] | None, timer: dict[str, Any] | None, *, image_id: str | None,
    argv: list[str], directory: str, export: Path, seconds: int,
) -> list[str]:  # fmt: skip
    """Every way the containers the engine created differ from what was granted, value
    for value. A value that is missing differs. Any of these, and nothing is started
    (I-5-R2.1)."""
    if subject is None or timer is None:
        return ["the engine has no account of the container, or of its timer"]
    found: list[str] = []

    def expect(what: str, is_now: Any, wanted: Any) -> None:
        if is_now != wanted:
            found.append(f"{what}: granted {wanted!r}, and the engine says {is_now!r}")

    config, host = subject.get("Config") or {}, subject.get("HostConfig") or {}
    expect("the image", subject.get("Image"), image_id)
    expect("the command", [*(config.get("Entrypoint") or []), *(config.get("Cmd") or [])], argv)
    workdir = MOUNT if directory == "." else f"{MOUNT}/{directory}"
    expect("the working directory", config.get("WorkingDir"), workdir)
    expect("the user", config.get("User"), SUBJECT_USER)
    expect("the network", host.get("NetworkMode"), "none")
    expect("a read-only root", host.get("ReadonlyRootfs"), True)
    expect("privileged", bool(host.get("Privileged")), False)
    expect("capabilities dropped", [each.upper() for each in host.get("CapDrop") or []], ["ALL"])
    expect("capabilities added", list(host.get("CapAdd") or []), [])
    expect("no new privileges", "no-new-privileges" in (host.get("SecurityOpt") or []), True)
    expect("memory", host.get("Memory"), MEMORY)
    expect("processes", host.get("PidsLimit"), PROCESSES)
    expect("CPU", host.get("NanoCpus"), CPUS * 1_000_000_000)
    expect("the temporary file system", host.get("Tmpfs"), {"/tmp": TMPFS})
    expect("the engine's log", (host.get("LogConfig") or {}).get("Type"), "none")
    expect("other volumes", list(host.get("Binds") or []) + list(host.get("VolumesFrom") or []), [])
    expect("devices", list(host.get("Devices") or []), [])
    expect("the process namespace", host.get("PidMode"), f"container:{timer.get('Id')}")
    # The engine's own list of what is mounted, as it will be: one bind, read-only.
    mounts = [
        (each.get("Type"), each.get("Source"), each.get("Destination"), bool(each.get("RW")))
        for each in subject.get("Mounts") or []
    ]
    expect("what is mounted", mounts, [("bind", str(export), MOUNT, False)])
    about, of_timer = timer.get("Config") or {}, timer.get("HostConfig") or {}
    expect("the timer's image", timer.get("Image"), image_id)
    expect(
        "the timer's command",
        [*(about.get("Entrypoint") or []), *(about.get("Cmd") or [])],
        ["sleep", str(seconds)],
    )
    expect("the timer's user", about.get("User"), TIMER_USER)
    expect("the timer's network", of_timer.get("NetworkMode"), "none")
    expect("the timer's mounts", list(timer.get("Mounts") or []), [])
    return found


def policy_of(subject: dict[str, Any], timer: dict[str, Any]) -> dict[str, Any]:
    """What the engine reported of the created containers, for the record: the policy
    that was enforced, whatever the command then printed (I-5.7)."""
    config, host = subject.get("Config") or {}, subject.get("HostConfig") or {}
    return {
        "image": subject.get("Image"),
        "network": host.get("NetworkMode"),
        "read_only_root": host.get("ReadonlyRootfs"),
        "user": config.get("User"),
        "capabilities_dropped": host.get("CapDrop"),
        "no_new_privileges": "no-new-privileges" in (host.get("SecurityOpt") or []),
        "memory_bytes": host.get("Memory"),
        "processes": host.get("PidsLimit"),
        "cpus": (host.get("NanoCpus") or 0) / 1_000_000_000,
        "mounts": [
            {"source": each.get("Source"), "at": each.get("Destination"), "writable": each.get("RW")}
            for each in subject.get("Mounts") or []
        ],
        "working_directory": config.get("WorkingDir"),
        "engine_log": (host.get("LogConfig") or {}).get("Type"),
        "time_limit": "a timer container, whose end ends every process of this one",
        "timer": {"container": timer.get("Id"), "command": (timer.get("Config") or {}).get("Cmd")},
    }  # fmt: skip


# The export on disk.


def place_of(workspaces: Path, execution: str) -> Path:
    return workspaces / "ingest-verify" / execution


def stage(root: Path, export: verify.Export, into: Path) -> None:
    """Write the export under a directory of this execution's own, from Git's objects.
    Each file's content is checked against the object it is of as it is written."""
    tree = into / "tree"
    tree.mkdir(parents=True, mode=0o755)
    # The execution's own directory is its owner's alone, whatever the workspace it is
    # in allows: the engine mounts `tree` by itself, and nothing else on the host needs
    # to reach it (I-5-B2.6).
    into.chmod(0o700)
    for entry in export.files:
        at = tree / entry.path
        at.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        if entry.link_target is not None:
            os.symlink(entry.link_target, at)
            continue
        data = git.blob(root, entry.oid, entry.size + 1)
        if _oid(data, entry.oid) != entry.oid:
            raise Refused(f"{entry.path} could not be had from the repository as its commit has it")
        at.write_bytes(data)
        at.chmod(0o755 if entry.mode == "100755" else 0o644)
    for directory, _, _ in os.walk(tree):
        os.chmod(directory, 0o755)


def _oid(data: bytes, like: str) -> str:
    made = hashlib.sha1 if len(like) == 40 else hashlib.sha256
    return made(b"blob %d\0" % len(data) + data).hexdigest()


def unfaithful(export: verify.Export, into: Path) -> str | None:
    """How the staged tree differs from the export it is to be: every path, type, mode
    and content, and nothing besides. None where it is that export (I-5-R2.3)."""
    tree = into / "tree"
    wanted = {each.path: each for each in export.files}
    seen: set[str] = set()
    for directory, names, files in os.walk(tree, followlinks=False):
        for name in [*files, *(each for each in names if (Path(directory) / each).is_symlink())]:
            at = Path(directory) / name
            path = at.relative_to(tree).as_posix()
            entry = wanted.get(path)
            if entry is None:
                return f"{path} is there, and is not of the export"
            seen.add(path)
            about = at.lstat()
            if entry.link_target is not None:
                if not stat.S_ISLNK(about.st_mode) or os.readlink(at) != entry.link_target:
                    return f"{path} is not the link it is in the commit"
                continue
            if not stat.S_ISREG(about.st_mode):
                return f"{path} is not a regular file"
            if bool(about.st_mode & 0o100) != (entry.mode == "100755"):
                return f"{path} does not have the mode it has in the commit"
            if _oid(at.read_bytes(), entry.oid) != entry.oid:
                return f"{path} does not have the content it has in the commit"
    if missing := sorted(set(wanted) - seen):
        return f"{missing[0]} is of the export, and is not there"
    return None


def _remove_export(into: Path) -> bool:
    with contextlib.suppress(OSError):
        for directory, _, _ in os.walk(into):
            os.chmod(directory, 0o700)
    shutil.rmtree(into, ignore_errors=True)
    return not into.exists()


# What is kept of the output.


def _at_a_line(data: bytes, most: int, *, from_the_end: bool = False) -> bytes:
    """At most `most` bytes of encoded text, cut at a line end: so at a whole character."""
    if len(data) <= most:
        return data
    if from_the_end:
        cut = data[-most:]
        return cut[cut.find(b"\n") + 1 :] if b"\n" in cut else b""
    cut = data[:most]
    return cut[: cut.rfind(b"\n") + 1] if b"\n" in cut else b""


def safe(text: str, secrets: tuple[str, ...]) -> str:
    """Text of the engine's, or of anything else that is not Relay's own, as it may be
    stored and shown: redacted as output is, and with nothing PostgreSQL cannot keep
    (I-5-B1.6)."""
    try:
        return claims._storable(redact_text(text, secrets))
    except Unclassifiable:
        return "[not kept: redaction could not classify it]"


def kept_of(stream: Stream, capture: str, secrets: tuple[str, ...]) -> dict[str, Any]:
    """The record of a stream: how its capture ended, the count and digest of every byte
    received, and such text as may be kept. Text is kept only of a stream that ended,
    and only after the whole of what was held was redacted (I-5-R2.6, I-5-R3.4). The
    limits are of encoded bytes (I-5-B1.9), and what is kept can be stored whatever
    bytes the command wrote (I-5-B1.6)."""
    record: dict[str, Any] = {
        "capture": capture,
        "bytes_received": stream.total,
        "sha256_of_bytes_received": stream.digest or None,
        "text": None,
        "text_note": None,
    }
    if capture not in ("complete", "truncated"):
        record["text_note"] = (
            "no text is kept of a stream that did not end: a value could have been cut "
            "where it stopped"
        )
        return record
    try:
        redacted = redact_text(stream.held.decode("utf-8", errors="replace"), secrets)
    except Unclassifiable:
        record["text_note"] = "no text is kept: redaction could not classify it"
        return record
    whole = claims._storable(redacted).encode("utf-8")
    head = _at_a_line(whole, KEPT_HEAD)
    if capture == "truncated":
        # More was written than was held. The head lies megabytes inside what the
        # redactor saw; nothing of the tail is kept.
        record["text"] = head.decode("utf-8")
        record["text_note"] = "the first of it: more was written than Relay holds"
    elif len(whole) <= KEPT_HEAD + KEPT_TAIL:
        record["text"] = whole.decode("utf-8")
    else:
        tail = _at_a_line(whole[len(head) :], KEPT_TAIL, from_the_end=True)
        between = len(whole) - len(head) - len(tail)
        record["text"] = (
            head.decode("utf-8") + f"[{between} bytes are not kept here]\n" + tail.decode("utf-8")
        )
        record["text_note"] = "the first and the last of it"
    return record


def _when(written: Any) -> int | None:
    """A time as the engine writes it, in whole nanoseconds, as it wrote it: two instants
    a nanosecond apart stay apart (I-5-B3.4). None for none."""
    if not isinstance(written, str) or written.startswith("0001-"):
        return None
    try:
        whole, _, fraction = written.rstrip("Z").partition(".")
        seconds = int(datetime.fromisoformat(whole + "+00:00").timestamp())
        return seconds * 1_000_000_000 + int((fraction[:9] or "0").ljust(9, "0"))
    except ValueError:
        return None


def facts_of(subject: dict[str, Any] | None, timer: dict[str, Any] | None) -> dict[str, Any]:
    """What the engine says of how an execution ended: each fact on its own, and how it
    ended as far as those establish it. Never from an exit code alone: a command that
    returns 124 exited with 124 (I-5.6, I-5-R3.5)."""
    state = (subject or {}).get("State") or {}
    of_timer = (timer or {}).get("State") or {}
    began, finished = _when(state.get("StartedAt")), _when(state.get("FinishedAt"))
    timer_began, timer_finished = (
        _when(of_timer.get("StartedAt")),
        _when(of_timer.get("FinishedAt")),
    )
    facts: dict[str, Any] = {
        "launched": None if subject is None else began is not None,
        "subject": None if subject is None else {
            "status": state.get("Status"), "exit_code": state.get("ExitCode"),
            "killed_for_memory": bool(state.get("OOMKilled")), "error": state.get("Error") or None,
            "started_at": state.get("StartedAt"), "finished_at": state.get("FinishedAt"),
        },
        "timer": None if timer is None else {
            "status": of_timer.get("Status"), "started_at": of_timer.get("StartedAt"),
            "finished_at": of_timer.get("FinishedAt"),
        },
        "seconds_it_had": None,
    }  # fmt: skip
    if subject is None:
        facts["ended"] = "not known"
        return facts
    if began is None:
        facts["ended"] = "not launched"
        return facts
    if state.get("Status") != "exited" or finished is None:
        facts["ended"] = "not known"
        return facts
    # Rounded only here, for a person: every decision below is of the engine's times.
    facts["seconds_it_had"] = round((finished - began) / 1_000_000_000, 3)
    if state.get("OOMKilled"):
        facts["ended"] = "killed for memory"
    elif (
        of_timer.get("Status") == "exited"
        and timer_finished is not None
        and state.get("ExitCode") == 137
        and finished >= timer_finished
    ):
        # The timer ended, and the subject was killed at or after that: its time ran out.
        facts["ended"] = "its time ran out"
    else:
        facts["ended"] = "exited"
        if (
            state.get("ExitCode") == 137
            and timer_finished is not None
            and timer_finished - finished < 1_000_000_000
        ):
            # It ended by itself, by the engine's times, a moment before its timer did.
            # The times do not establish more than that, and no more is said (I-5-B2.5).
            facts["note"] = (
                "it ended with 137 within a second before its timer: what ended it is not "
                "established"
            )
    del timer_began
    return facts


def as_received(attached: Attached, secrets: tuple[str, ...]) -> list[dict[str, Any]]:
    """Each stream as it was received, before the engine has said how the command
    ended: complete or truncated where the stream ended and the client was not cut."""
    return [
        kept_of(
            stream,
            "interrupted" if attached.cut or not stream.ended
            else "truncated" if stream.total > len(stream.held)
            else "complete",
            secrets,
        )
        for stream in (attached.stdout, attached.stderr)
    ]  # fmt: skip


def settled_captures(
    facts: dict[str, Any], attached_exit_code: int | None, received: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """What stands of each stream once the engine has said how the command ended. Text
    stands only where the command exited and the client saw that same exit: stopped at
    its deadline it is cut off, and otherwise the attachment was interrupted."""
    agrees = (
        facts["ended"] == "exited"
        and attached_exit_code is not None
        and attached_exit_code == (facts.get("subject") or {}).get("exit_code")
    )
    settled = []
    for record in received:
        if agrees and record["capture"] in ("complete", "truncated"):
            settled.append(record)
            continue
        capture = "cut_off" if facts["ended"] == "its time ran out" else "interrupted"
        settled.append(
            {**record, "capture": capture, "text": None,
             "text_note": "no text is kept of a stream that did not end: a value could have "
                          "been cut where it stopped"}
        )  # fmt: skip
    return settled


# The life of an execution.


async def _not_abandoned(connection: Any, run: Any) -> None:
    """An abandoned run is given nothing new: no execution is reserved for it (C-9,
    I-10-B1.8)."""
    row = await (
        await connection.execute(
            "SELECT abandoned_at FROM ingestion_runs WHERE run_id = %s", (run,)
        )
    ).fetchone()
    if row is not None and row["abandoned_at"] is not None:
        raise NotGranted(f"run {run} was abandoned: nothing is run for it")


Hold = Callable[[str], Awaitable[None]]


# The bounds a verification's deadlines are made of, in seconds (I-10, C-6). Staging:
# from reservation to admission. Setting up: creating both containers, inspecting
# them and starting the timer. Collecting: inspecting how it ended once the attachment
# is over, after its 30 seconds' grace.
STAGING_BOUND = 600
# How much of a lease must be left, by this process's own clock, when the subject's
# start is issued: the time between that check and the engine's request is this
# process's, not the database's (I-10-B2.14).
START_MARGIN = 5.0
SETUP_BOUND = 120
COLLECTING_BOUND = 60


def _key(execution: uuid.UUID) -> str:
    return f"relay ingest verification {execution}"


async def _held(pool: Pool, execution: uuid.UUID) -> bool:
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS free", (_key(execution),)
            )
        ).fetchone()
        assert row is not None
        if row["free"]:
            await connection.execute(
                "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (_key(execution),)
            )
        return not row["free"]


async def _end(
    pool: Pool, execution: uuid.UUID, token: uuid.UUID | None, *, ended_as: str, reason: str | None,
    facts: dict[str, Any] | None = None, stdout: dict[str, Any] | None = None,
    stderr: dict[str, Any] | None = None, cleanup_owed: bool = True,
    secrets: tuple[str, ...] = (),
) -> bool:  # fmt: skip
    """Record how an execution ended, once, with its completion. By its owner, or by
    recovery that has taken it (`token` None). False where it was not this writer's."""
    made = verify.interpret(stdout, stderr) if stdout is not None else (None, [])
    # Nothing of the engine's reaches the store or the ledger as it came (I-5-B1.6).
    if reason is not None:
        reason = safe(reason, secrets)
    if facts is not None and (facts.get("subject") or {}).get("error"):
        facts = {**facts, "subject": {**facts["subject"],
                                      "error": safe(facts["subject"]["error"], secrets)}}  # fmt: skip
    async with pool.connection() as connection, connection.transaction():
        # Under the lock a publication holds from its last read to its acceptance: an
        # execution ends before that read, or after that acceptance (I-7-R3.3).
        whose = await (
            await connection.execute(
                "SELECT project_id FROM ingest_verifications WHERE execution_id = %s", (execution,)
            )
        ).fetchone()
        if whose is None:
            return False
        await runs._lock(connection, whose["project_id"])
        row = await (
            await connection.execute(
                "UPDATE ingest_verifications SET state = 'ended', ended_as = %s, reason = %s, "
                "facts = %s, stdout = %s, stderr = %s, report = %s, diagnostics = %s, "
                "cleanup_owed = %s, owner_token = NULL, ended_at = clock_timestamp() "
                "WHERE execution_id = %s AND state <> 'ended' "
                "AND (%s::uuid IS NULL OR owner_token = %s) RETURNING project_id, run_id, proposal_id",
                (ended_as, reason, Jsonb(facts) if facts else None,
                 Jsonb(stdout) if stdout else None, Jsonb(stderr) if stderr else None,
                 Jsonb(made[0]) if made[0] else None, Jsonb(made[1]), cleanup_owed,
                 execution, token, token),
            )
        ).fetchone()  # fmt: skip
        if row is None:
            return False
        await append_event(
            connection, row["project_id"], "ingest.verification.completed",
            subject_id=str(execution),
            payload={"execution": str(execution), "run": str(row["run_id"]),
                     "proposal": str(row["proposal_id"]), "ended": ended_as, "reason": reason},
        )  # fmt: skip
    return True


async def _clean(engine: Engine, row: dict[str, Any]) -> bool:
    """Remove an execution's containers and its export. Whether all of it is gone."""
    gone = await engine.remove(row["subject_container"])
    gone = await engine.remove(row["timer_container"]) and gone
    return await asyncio.to_thread(_remove_export, Path(row["workspace"])) and gone


async def _tidy(pool: Pool, engine: Engine, row: dict[str, Any], execution: uuid.UUID) -> bool:
    """Remove what an ended execution left, and say it is gone only once it is. Its end
    was recorded first, with cleanup owed: so nothing is removed that the record still
    needs, and what cannot be removed stays owed (I-5-B1.2, I-5-B1.3)."""
    try:
        gone = await _clean(engine, row)
    except EngineUnreachable, RuntimeError, OSError:
        gone = False
    if gone:
        async with pool.connection() as connection:
            await connection.execute(
                "UPDATE ingest_verifications SET cleanup_owed = false WHERE execution_id = %s "
                "AND state = 'ended'",
                (execution,),
            )
    return gone


async def execute(
    pool: Pool, engine: Engine, *, project: str, proposal: str, workspaces: Path, image: str,
    secrets: tuple[str, ...] = (), hold: Hold | None = None, owner: Owner | None = None,
    run: uuid.UUID | None = None,
    reserved: Callable[[Connection, uuid.UUID], Awaitable[None]] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Run a granted command once, and record how it went. `reserved` is called in the
    transaction that reserves the execution, before a grant use is spent: a caller's
    record of it commits with the reservation, or neither does (I-8-R3.5). `hold` is for tests: awaited
    at named points. An ordinary failure on the way ends the execution and cleans up; a
    caller that dies leaves a row that recovery settles, and nothing is launched again."""

    async def at(point: str) -> None:
        if hold is not None:
            await hold(point)

    owner = owner or Owner.this_process()
    async with pool.connection() as connection:
        found = await verify.proposal_of(connection, project, proposal)
    if found is None:
        raise Refused(f"{project} has no verification command {proposal}")
    if run is not None and found["run_id"] != run:
        # The run that was named governs: nothing of another run is recovered, run or
        # spent through it (I-5-B1.4).
        raise Refused(
            f"command {proposal} is of run {found['run_id']}, and not of run {run}: nothing "
            "was done"
        )
    of_run = await runs.read(pool, str(found["run_id"]))
    assert of_run is not None
    await recover(pool, engine, project, found["run_id"], secrets)
    export = await asyncio.to_thread(verify.export_of, of_run)
    engine_id = await engine.identity()
    image_id = await engine.image_id(image)
    if engine_id is None or image_id is None:
        raise Refused(
            "the local engine could not be asked, or does not have the runner image "
            f"{image}: nothing was run"
        )
    execution, token = uuid.uuid7(), uuid.uuid4()
    into = place_of(workspaces, str(execution)).resolve()
    timer_name, subject_name = f"relay-verify-timer-{execution}", f"relay-verify-{execution}"
    async with pool.connection() as owning:
        # Held for as long as this caller can act for the execution, on a session of
        # its own: recovery leaves alone what has it.
        await owning.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (_key(execution),))
        # 1. Reserve: under the project's lock, by the database's clock.
        async with pool.connection() as connection, connection.transaction():
            await runs._lock(connection, project)
            await _not_abandoned(connection, found["run_id"])
            grant = await verify.grant_of(connection, found["proposal_id"], lock=True)
            if grant is None or not grant["in_force"]:
                raise NotGranted(
                    "this command has no grant in force: `relay ingest verify allow "
                    f"{found['proposal_id']}` is the Product Owner's to give"
                )
            if grant["used"] >= grant["uses"]:
                raise NotGranted(
                    f"the grant of this command was for {grant['uses']} execution(s), and they "
                    "are used: it can be granted again"
                )
            if grant["image"] != image or grant["export_identity"] != export.identity:
                raise NotGranted(
                    "the grant of this command is of another image or another export than "
                    "there would be now: it has to be granted again, as it would now be"
                )
            unfinished = await (
                await connection.execute(
                    "SELECT execution_id FROM ingest_verifications WHERE run_id = %s "
                    "AND state <> 'ended'",
                    (found["run_id"],),
                )
            ).fetchone()
            if unfinished is not None:
                raise Unfinished(
                    f"execution {unfinished['execution_id']} of this run is not finished: "
                    "`relay ingest verify recover` settles what a caller left"
                )
            # What the export holds, kept by its identity: so that a path can be credited
            # to an execution of it later (I-7-R3.6).
            await connection.execute(
                "INSERT INTO ingest_verify_exports (run_id, identity, manifest) VALUES (%s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (found["run_id"], export.identity,
                 Jsonb({each.path: each.oid for each in export.files})),
            )  # fmt: skip
            await connection.execute(
                "INSERT INTO ingest_verifications (execution_id, run_id, project_id, proposal_id, "
                "grant_revision, state, owner_token, owner_host, owner_pid, owner_started, "
                "engine_id, workspace, timer_container, subject_container, image, "
                "timeout_seconds, export_identity, argv, directory, reserved_until) VALUES "
                "(%s, %s, %s, %s, %s, 'staging', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "clock_timestamp() + make_interval(secs => %s))",
                (execution, found["run_id"], project, found["proposal_id"], grant["revision"],
                 token, owner.host, owner.pid, owner.started, engine_id, str(into), timer_name,
                 subject_name, image, grant["timeout_seconds"], export.identity,
                 Jsonb(found["argv"]), found["directory"], STAGING_BOUND),
            )  # fmt: skip
            if reserved is not None:
                await reserved(connection, execution)
        seconds: int = grant["timeout_seconds"]
        row = {"subject_container": subject_name, "timer_container": timer_name,
               "workspace": str(into)}  # fmt: skip

        may_have_run = False

        async def ended(
            how: str, why: str | None, facts: dict[str, Any] | None = None,
            records: list[dict[str, Any]] | None = None,
        ) -> dict[str, Any]:  # fmt: skip
            # The end is recorded first, with cleanup owed; only then is anything
            # removed, and only when it is gone is that said (I-5-B1.2).
            if await _end(
                pool, execution, token, ended_as=how, reason=why, facts=facts,
                stdout=records[0] if records else None, stderr=records[1] if records else None,
                secrets=secrets,
            ):  # fmt: skip
                await at("ended")
                await _tidy(pool, engine, row, execution)
            return await shown(pool, str(execution))

        async def not_launched(why: str, facts: dict[str, Any] | None = None) -> dict[str, Any]:
            return await ended("not launched", why, facts)

        async def pending(
            attached: Attached | None, failed: BaseException | None
        ) -> dict[str, Any]:
            """It was started, or may have been, and the engine cannot now be asked how
            it ended. Nothing is concluded: what was read is kept with the row, the
            caller lets go of it, and recovery settles it from the engine's account
            once the engine answers (I-5-B2.1)."""
            received = as_received(attached, secrets) if attached is not None else None
            async with pool.connection() as connection:
                await connection.execute(
                    "UPDATE ingest_verifications SET stdout = %s, stderr = %s, facts = %s, "
                    "reason = %s, cleanup_owed = true, owner_token = NULL "
                    "WHERE execution_id = %s AND owner_token = %s AND state <> 'ended'",
                    (
                        Jsonb(received[0]) if received else None,
                        Jsonb(received[1]) if received else None,
                        Jsonb({"pending": {
                            "attached_exit_code": attached.exit_code if attached else None}}),
                        safe(
                            "its output stopped being read while it was still running: "
                            "its timer ends it, and `relay ingest verify recover` then "
                            "records how"
                            if failed is None
                            else "the engine could not be asked how it ended "
                            f"({type(failed).__name__}: {failed}): `relay ingest verify "
                            "recover` settles it once the engine answers",
                            secrets,
                        ),
                        execution, token,
                    ),
                )  # fmt: skip
            return await shown(pool, str(execution))

        async def mark(state: str, more: str = "", *values: Any) -> bool:
            async with pool.connection() as connection:
                done = await connection.execute(
                    f"UPDATE ingest_verifications SET state = %s{more} WHERE execution_id = %s "
                    "AND owner_token = %s AND state <> 'ended'",
                    (state, *values, execution, token),
                )
                return bool(done.rowcount)

        try:
            # 2 and 3. Stage, into a directory that is this execution's, and check it.
            await at("reserved")
            await asyncio.to_thread(stage, Path(of_run["root"]), export, into)
            await at("staging")
            if (differs := await asyncio.to_thread(unfaithful, export, into)) is not None:
                return await not_launched(f"the staged export is not the one granted: {differs}")
            if not await mark("staged"):
                return await shown(pool, str(execution))
            await at("staged")
            # 4. Admit: the grant as it stands now, and a use of it.
            async with pool.connection() as connection, connection.transaction():
                await runs._lock(connection, project)
                now = await verify.grant_of(connection, found["proposal_id"], lock=True)
                abandoned = await (
                    await connection.execute(
                        "SELECT abandoned_at FROM ingestion_runs WHERE run_id = %s",
                        (found["run_id"],),
                    )
                ).fetchone()
                admitted = (
                    now is not None
                    and abandoned is not None
                    and abandoned["abandoned_at"] is None
                    and now["in_force"]
                    and now["revision"] == grant["revision"]
                    and now["used"] < now["uses"]
                )
                late = False
                if admitted:
                    # Past its reservation's deadline it is not admitted, and takes no use
                    # of the grant: recovery may already have concluded it (C-6).
                    taken = await connection.execute(
                        "UPDATE ingest_verifications SET state = 'admitted', lease_until = "
                        "clock_timestamp() + make_interval(secs => %s) WHERE execution_id = %s "
                        "AND owner_token = %s AND state = 'staged' "
                        "AND clock_timestamp() <= reserved_until",
                        (SETUP_BOUND + seconds + 30 + COLLECTING_BOUND, execution, token),
                    )
                    admitted = bool(taken.rowcount)
                    late = not admitted
                if admitted:
                    await connection.execute(
                        "UPDATE ingest_verify_grants SET used = used + 1 WHERE proposal_id = %s "
                        "AND revision = %s",
                        (found["proposal_id"], grant["revision"]),
                    )
                    await append_event(
                        connection, project, "ingest.verification.requested",
                        subject_id=str(execution),
                        payload={"execution": str(execution), "run": str(found["run_id"]),
                                 "proposal": str(found["proposal_id"]), "argv": found["argv"],
                                 "directory": found["directory"], "image": image,
                                 "export": export.identity, "timeout_seconds": seconds,
                                 "network": "none"},
                    )  # fmt: skip
            if late:
                return await not_launched(
                    "its reservation ran out before it could be admitted: no use of its grant "
                    "was taken"
                )
            if not admitted:
                return await not_launched(
                    "its grant was withdrawn, ran out or was used before it could be admitted"
                )
            await at("admitted")
            # 5. Create both, and compare the engine's account with the grant.
            for problem in (
                await engine.create_timer(timer_name, image, seconds),
                await engine.create_subject(
                    subject_name,
                    timer_name,
                    image,
                    into / "tree",
                    found["directory"],
                    found["argv"],
                ),
            ):
                if problem is not None:
                    return await not_launched(f"the engine did not create it: {problem}")
            subject, timer = await engine.inspect(subject_name), await engine.inspect(timer_name)
            differing = discrepancies(
                subject, timer, image_id=image_id, argv=list(found["argv"]),
                directory=found["directory"], export=into / "tree", seconds=seconds,
            )  # fmt: skip
            if differing:
                return await not_launched(
                    "the container the engine created is not what was granted: "
                    + "; ".join(differing)
                )
            assert subject is not None and timer is not None
            if not await mark("created", ", policy = %s", Jsonb(policy_of(subject, timer))):
                return await shown(pool, str(execution))
            await at("created")
            # 6. The timer first: from here the subject has at most `seconds`, and the
            # engine starts nothing into a timer that has ended. An owner whose lease has
            # ended issues no start (C-6).
            async with pool.connection() as connection:
                leased = await (
                    await connection.execute(
                        "SELECT clock_timestamp() <= lease_until AS within FROM ingest_verifications "
                        "WHERE execution_id = %s AND owner_token = %s AND state = 'created'",
                        (execution, token),
                    )
                ).fetchone()
            if leased is None or not leased["within"]:
                return await not_launched(
                    "its lease ran out before it was started: no start was issued, and the use "
                    "of its grant it was admitted with is kept"
                )
            if (problem := await engine.start(timer_name)) is not None:
                return await not_launched(f"the timer could not be started: {problem}")
            await at("timer_started")
            # The subject is started only within the lease, decided where it is recorded:
            # a pause after the timer started is no authority to start it (I-10-B1.9).
            # The local count starts before the database is asked: what the round trip
            # and the commit take is counted against the lease, not after it
            # (I-10-B3.15).
            asked_at = asyncio.get_running_loop().time()
            async with pool.connection() as connection:
                started = await (
                    await connection.execute(
                        "UPDATE ingest_verifications SET state = 'started', started_at = "
                        "clock_timestamp() WHERE execution_id = %s AND owner_token = %s AND "
                        "state = 'created' AND clock_timestamp() <= lease_until "
                        "RETURNING extract(epoch FROM lease_until - clock_timestamp()) AS left",
                        (execution, token),
                    )
                ).fetchone()
                # Answered, and not yet committed: a pause here is counted (I-10-B3.15).
                await at("start_answered")
                still = await (
                    await connection.execute(
                        "SELECT 1 FROM ingest_verifications WHERE execution_id = %s "
                        "AND owner_token = %s AND state = 'created'",
                        (execution, token),
                    )
                ).fetchone()
            if started is None and still is not None:
                return await not_launched(
                    "its lease ran out after its timer was started and before the command "
                    "was: the command was not started, and the use of its grant it was "
                    "admitted with is kept"
                )
            if started is None:
                return await shown(pool, str(execution))
            # What is left of the lease, counted from here by this process's clock: a
            # pause between recording the start and issuing it is no authority either
            # (I-10-B2.14).
            issue_by = asked_at + float(started["left"]) - START_MARGIN
            await at("start_recorded")
            if asyncio.get_running_loop().time() > issue_by:
                return await not_launched(
                    "its lease ran out after its start was recorded and before it was issued: "
                    "the command was not started, and the use of its grant it was admitted "
                    "with is kept"
                )
            may_have_run = True
            attached = await engine.attach(subject_name, seconds + 30.0)
            await at("returned")
            # 7. What the engine says, recorded before anything is removed.
            try:
                subject = await engine.inspect(subject_name)
                timer = await engine.inspect(timer_name)
            except (EngineUnreachable, RuntimeError, OSError) as failed:
                return await pending(attached, failed)
            facts = facts_of(subject, timer)
            if ((subject or {}).get("State") or {}).get("Status") == "running":
                # The attachment ended, and the command has not: nothing is settled or
                # removed while it runs. Its timer ends it, and recovery records how
                # (I-5-B3.1).
                return await pending(attached, None)
            if facts["ended"] == "not launched":
                return await not_launched(
                    "the engine did not start it: its timer had ended, or it could not be "
                    "put in the timer's process namespace",
                    facts,
                )
            return await ended(
                facts["ended"], None, facts,
                settled_captures(facts, attached.exit_code, as_received(attached, secrets)),
            )  # fmt: skip
        except (Refused, EngineUnreachable, OSError, git.GitFailed) as failed:
            # An ordinary failure on the way: ended, and cleaned up, by its owner.
            if may_have_run:
                return await pending(None, failed)
            return await not_launched(f"{type(failed).__name__}: {failed}")
        finally:
            with contextlib.suppress(Exception):
                await owning.execute(
                    "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (_key(execution),)
                )


async def recover(
    pool: Pool, engine: Engine, project: str, run: uuid.UUID | None = None,
    secrets: tuple[str, ...] = (),
) -> dict[str, list[str]]:  # fmt: skip
    """Settle what earlier commands left: every execution not ended whose owner is gone,
    from its reservation on, by what the engine holds under its recorded names. What
    the engine says is recorded before anything is removed. Nothing is launched. Where
    the owner may still act, or the engine or the host is another, nothing is concluded
    and cleanup is owed (I-5-R2.5, I-5-R3.3)."""
    done: dict[str, list[str]] = {"settled": [], "live": [], "owed": [], "cleaned": []}
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                # Past its deadline: its reservation's, before admission; its owner's
                # lease, after (C-6).
                "SELECT *, CASE WHEN state IN ('staging', 'staged') "
                "THEN clock_timestamp() > reserved_until "
                "ELSE clock_timestamp() > lease_until END AS expired "
                "FROM ingest_verifications WHERE project_id = %s AND state <> 'ended' "
                "AND (%s::uuid IS NULL OR run_id = %s) ORDER BY reserved_at",
                (project, run, run),
            )
        ).fetchall()

    async def owed(row: dict[str, Any]) -> None:
        if str(row["execution_id"]) not in done["owed"]:
            done["owed"].append(str(row["execution_id"]))
        async with pool.connection() as connection:
            await connection.execute(
                "UPDATE ingest_verifications SET cleanup_owed = true WHERE execution_id = %s",
                (row["execution_id"],),
            )

    for row in rows:
        identity = row["execution_id"]
        gone = Owner(row["owner_host"], row["owner_pid"], row["owner_started"]).is_gone()
        if row["owner_token"] is None and row["owner_host"] == HOST:
            # Its caller let go of it, having been unable to ask the engine how it
            # ended: there is no owner to wait for (I-5-B2.1).
            gone = True
        if row["expired"] and not await _held(pool, identity):
            if row["state"] in ("staging", "staged"):
                # Its reservation ran out before it was admitted: fenced, and the run is
                # free for a new one. No use of its grant was taken. What it staged is
                # removed here, or owed to its host (C-6).
                if await _end(
                    pool, identity, None, ended_as="not launched",
                    reason="its reservation ran out before it was admitted: no use of its "
                    "grant was taken", secrets=secrets,
                ):  # fmt: skip
                    done["settled"].append(str(identity))
                    if row["owner_host"] != HOST or not await _tidy(
                        pool, engine, dict(row), identity
                    ):
                        done["owed"].append(str(identity))
                continue
            # Its owner's lease ended: whatever it is doing, it can settle nothing now,
            # and what the engine holds is asked, as of an owner that is gone.
            gone = True
        if await _held(pool, identity) or gone is False:
            # Its owner is there, or may still act though it has lost its session.
            done["live"].append(str(identity))
            continue
        if gone is None:
            await owed(row)
            continue
        try:
            if await engine.identity() != row["engine_id"]:
                await owed(row)
                continue
            subject = await engine.inspect(row["subject_container"])
            timer = await engine.inspect(row["timer_container"])
        except EngineUnreachable, RuntimeError:
            await owed(row)
            continue
        facts = facts_of(subject, timer)
        if subject is not None and ((subject.get("State") or {}).get("Status") == "running"):
            # Still running, with nobody attached: its timer ends it. Looked at again.
            done["live"].append(str(identity))
            continue
        if subject is None:
            never = row["state"] in ("staging", "staged", "admitted")
            ended_as = "not launched" if never else "not known"
            reason = (
                "its caller was gone before anything was created"
                if never
                else "its caller was gone, and the engine holds nothing of it"
            )
        else:
            ended_as = facts["ended"]
            reason = "settled by recovery: its caller was gone, and its output was not read"
        nothing = kept_of(Stream(), "none", ())
        nothing["text_note"] = "nothing was read of it: its caller was gone"
        records = [nothing, nothing] if subject is not None else None
        waiting = (row["facts"] or {}).get("pending")
        if waiting is not None and row["stdout"] is not None and subject is None:
            # The container is gone, and with it how the command ended. What its caller
            # counted and hashed of its output was received all the same: that is kept,
            # and the text is not, since nothing can now say whether it may stand
            # (I-5-B3.3).
            records = [
                {**each, "capture": "interrupted", "text": None,
                 "text_note": "no text is kept: the engine holds nothing of the container, "
                              "and what was read could not be reconciled with how it ended"}
                for each in (row["stdout"], row["stderr"])
            ]  # fmt: skip
        if waiting is not None and row["stdout"] is not None and subject is not None:
            # What its caller read, kept with the row, settled now by the engine's
            # account of the exit.
            records = settled_captures(
                facts, waiting.get("attached_exit_code"), [row["stdout"], row["stderr"]]
            )
            reason = "settled by recovery, once the engine could be asked how it ended"
        if (facts.get("subject") or {}).get("error"):
            # Free text of the engine's, which the caller would have redacted with what
            # it knew to be secret. Recovery does not know what that was: the text is
            # not kept, and the engine's structured account is (I-5-B2.2).
            facts = {
                **facts,
                "subject": {
                    **facts["subject"],
                    "error": "the engine reported an error, whose text is not kept on recovery",
                },
            }
        if await _end(
            pool, identity, None, ended_as=ended_as, reason=reason, facts=facts,
            stdout=records[0] if records else None, stderr=records[1] if records else None,
            secrets=secrets,
        ):  # fmt: skip
            done["settled"].append(str(identity))
            if not await _tidy(pool, engine, dict(row), identity):
                done["owed"].append(str(identity))
    # What an ended execution left behind: looked for again, and said to be gone only
    # when it is. On this host and this engine only (I-5-B1.3).
    async with pool.connection() as connection:
        left = await (
            await connection.execute(
                "SELECT * FROM ingest_verifications WHERE project_id = %s AND state = 'ended' "
                "AND cleanup_owed AND (%s::uuid IS NULL OR run_id = %s) ORDER BY reserved_at",
                (project, run, run),
            )
        ).fetchall()
    for row in left:
        identity = str(row["execution_id"])
        if identity in done["settled"] or identity in done["owed"]:
            continue
        try:
            same = row["owner_host"] == HOST and await engine.identity() == row["engine_id"]
        except EngineUnreachable, RuntimeError:
            same = False
        if same and await _tidy(pool, engine, dict(row), row["execution_id"]):
            done["cleaned"].append(identity)
        else:
            done["owed"].append(identity)
    return done


async def shown(pool: Pool, execution: str) -> dict[str, Any]:
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT * FROM ingest_verifications WHERE execution_id = %s",
                (uuid.UUID(execution),),
            )
        ).fetchone()
    assert row is not None
    return verify.as_shown_execution(dict(row))
