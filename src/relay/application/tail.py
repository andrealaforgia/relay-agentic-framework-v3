"""The log tail (slice 8): what a project's calls are doing, as lines a person may read
while a capture session of theirs is open (D-26), redacted where they are made (D-27),
and kept only as transport (D-28).

Three parts. **Sessions**, in PostgreSQL: the permission, with a revision and an end.
**Capture**, in the worker: an observer on every call, which makes a line only inside a
session, hands it off without waiting, and can never change the call it watches.
**Reading**: the current session's lines, and nothing of a session that has ended."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from relay.application.redaction import Unclassifiable, redact, redact_text, visible
from relay.persistence.database import Connection
from relay.persistence.ledger import append_event
from relay.providers.stream import Limit, Said, Started, ToolCall, ToolOutcome

ACTIVITY, TEXT = "activity", "text"
LEVELS = (ACTIVITY, TEXT)
# The longest a session may be enabled for, in minutes: a day.
LONGEST = 24 * 60
# How long what a worker learned of a session is good for, from when it asked (S8-3.1).
GOOD_FOR = 10.0
# How often a worker asks: often enough that permission does not lapse between asks.
EVERY = 3.0
# Everything capture retains in a worker, in bytes: queued, being redacted, and waiting
# to be published (S8-3.5).
BUDGET = 4 * 1024 * 1024
# The largest value considered for text, and the most lines one value becomes.
LARGEST, MOST_LINES = 64 * 1024, 200
# The most lines a session's stream keeps, and the longest a line is.
KEPT, LONGEST_LINE = 5000, 2000
# How long a closed session's marker lasts in Redis: longer than any session.
MARKED_FOR_MS = 2 * LONGEST * 60 * 1000
# How long a follower waits before it asks again whether its session is current.
WAIT = 2.0

# The tools Relay knows by name. Another's name is not shown at the activity level: a
# name is text somebody chose.
KNOWN_TOOLS = frozenset(
    {
        "Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "WebFetch", "WebSearch",
        "Task", "TodoWrite", "NotebookEdit", "StructuredOutput",
        "command_execution", "file_change", "mcp_tool_call", "web_search",
    }
)  # fmt: skip
KNOWN_WINDOWS = frozenset({"five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet"})

# Both scripts first ask whether this Redis is the installation's now, by the control
# plane's mark and its term: an append to, or a close acknowledged on, a broker the
# installation has left would be of the wrong Redis (S8-S1-1.2, S8-S1-1.5).
_APPEND = """
local mark = redis.call('GET', KEYS[3])
if not mark or tonumber(mark) ~= tonumber(ARGV[4]) then return -1 end
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
redis.call('XADD', KEYS[1], 'MAXLEN', ARGV[1], '*', 'line', ARGV[3])
redis.call('PEXPIREAT', KEYS[1], ARGV[2])
return 1
"""
_CLOSE = """
local mark = redis.call('GET', KEYS[3])
if not mark or tonumber(mark) ~= tonumber(ARGV[2]) then return -1 end
redis.call('SET', KEYS[2], '1', 'PX', ARGV[1])
redis.call('DEL', KEYS[1])
return 1
"""


def stream_of(installation: str, project_id: str, revision: int) -> str:
    return f"{installation}:logs:{project_id}:{revision}"


def closed_marker(installation: str, project_id: str, revision: int) -> str:
    return f"{installation}:logs-closed:{project_id}:{revision}"


# --- Sessions ----------------------------------------------------------------------


class TailRefused(ValueError):
    """A session that cannot be: said before anything is changed."""


async def latest(
    connection: Connection, project_id: str, *, lock: bool = False
) -> dict[str, Any] | None:
    """The project's latest session, with how it stands now by the database's clock:
    `active`, `ended` (it ran out) or `off` (it was turned off or replaced)."""
    return await (
        await connection.execute(
            "SELECT *, CASE WHEN ended_at IS NOT NULL THEN 'off' "
            "WHEN ends_at <= clock_timestamp() THEN 'ended' ELSE 'active' END AS standing, "
            "extract(epoch FROM ends_at - clock_timestamp()) AS remaining, "
            "(extract(epoch FROM ends_at) * 1000)::bigint AS ends_at_ms "
            "FROM capture_sessions WHERE project_id = %s ORDER BY revision DESC LIMIT 1"
            + (" FOR UPDATE" if lock else ""),
            (project_id,),
        )
    ).fetchone()


def as_shown(session: Mapping[str, Any] | None) -> str:
    """What a decision is held to: the latest revision and how it stood when shown. One
    that has run out since has the same revision, and is not as it was (S8-2.7)."""
    return "0" if session is None else f"{session['revision']}:{session['standing']}"


def facts(session: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "revision": session["revision"],
        "level": session["level"],
        "standing": session["standing"],
        "enabled_by": session["enabled_by"],
        "enabled_at": session["enabled_at"].isoformat(timespec="seconds"),
        "ends_at": session["ends_at"].isoformat(timespec="seconds"),
        "ended_because": session["ended_because"],
    }


async def enable(
    connection: Connection, project_id: str, level: str, minutes: int, by: str
) -> dict[str, Any]:
    """A new session, from now. One still active is ended by it, and is not continued:
    a change of level is another session. The caller holds the project's lock."""
    if level not in LEVELS:
        raise TailRefused(f"a tail's level is one of {', '.join(LEVELS)}")
    if not 0 < minutes <= LONGEST:
        raise TailRefused(f"a tail is enabled for between 1 and {LONGEST} minutes")
    before = await latest(connection, project_id, lock=True)
    if before is not None and before["standing"] == "active":
        await connection.execute(
            "UPDATE capture_sessions SET ended_at = clock_timestamp(), "
            "ended_because = 'replaced' WHERE project_id = %s AND revision = %s",
            (project_id, before["revision"]),
        )
    await connection.execute(
        "INSERT INTO capture_sessions (project_id, revision, level, enabled_by, ends_at) "
        "VALUES (%s, %s, %s, %s, clock_timestamp() + make_interval(mins => %s))",
        (project_id, (before["revision"] if before else 0) + 1, level, by, minutes),
    )
    now = await latest(connection, project_id)
    assert now is not None
    await append_event(connection, project_id, "logs.enabled", payload={"by": by, **facts(now)})
    return now


async def disable(connection: Connection, project_id: str, by: str) -> dict[str, Any] | None:
    """The active session is off from now. None if none was active."""
    before = await latest(connection, project_id, lock=True)
    if before is None or before["standing"] != "active":
        return None
    await connection.execute(
        "UPDATE capture_sessions SET ended_at = clock_timestamp(), ended_because = 'turned off' "
        "WHERE project_id = %s AND revision = %s",
        (project_id, before["revision"]),
    )
    now = await latest(connection, project_id)
    assert now is not None
    await append_event(connection, project_id, "logs.disabled", payload={"by": by, **facts(now)})
    return now


async def close_what_is_owed(pool: Any, broker: Any, installation: str, term: int) -> int:
    """Delete, from the broker the installation uses now, the stream of every session that
    is over and not yet closed there; and say so of that broker, by its term. Done by the
    deciding command and the control plane's pass, never by a reader (S8-3.3). A broker
    used before and no longer is left to the expiry set on it (S8-3.2)."""
    async with pool.connection() as connection:
        owed = await (
            await connection.execute(
                "SELECT project_id, revision FROM capture_sessions "
                "WHERE (ended_at IS NOT NULL OR ends_at <= clock_timestamp()) "
                "AND closed_in_broker IS DISTINCT FROM %s ORDER BY project_id, revision",
                (term,),
            )
        ).fetchall()
    closed = 0
    for each in owed:
        done = await broker.eval(
            _CLOSE,
            3,
            stream_of(installation, each["project_id"], each["revision"]),
            closed_marker(installation, each["project_id"], each["revision"]),
            f"{installation}:control",
            MARKED_FOR_MS,
            term,
        )
        if int(done) != 1:
            # Not the installation's Redis at this term: nothing was deleted that Relay
            # may say was, and the close stays owed to whoever reaches the right one.
            continue
        async with pool.connection() as connection:
            await connection.execute(
                "UPDATE capture_sessions SET closed_in_broker = %s "
                "WHERE project_id = %s AND revision = %s",
                (term, each["project_id"], each["revision"]),
            )
        closed += 1
    return closed


# --- What an event is as a line ------------------------------------------------------


def projected(event: Any, provider: str) -> tuple[str, dict[str, Any], Any] | None:
    """An event as a kind of line, its facts, and the value that may become text, if it
    has one. Cheap, and of named kinds only: an event no mapping names is omitted at both
    levels (S8-2.5). Never reasoning, a session's identity, an envelope or an error's
    text (S8-1.4)."""
    if provider == "codex":
        return _of_codex(event)
    if isinstance(event, Started):
        return "provider.started", {}, None
    if isinstance(event, ToolCall):
        return "tool.called", {"tool": _known(event.name)}, event.input
    if isinstance(event, ToolOutcome):
        outcome = "failed" if event.is_error else "succeeded"
        return "tool.answered", {"outcome": outcome}, event.content
    if isinstance(event, Said):
        # Only what the model said: a user block's text is somebody else's (S8-2.5).
        if event.by != "assistant":
            return None
        return "model.said", {"characters": len(event.text)}, event.text
    if isinstance(event, Limit):
        window = event.info.get("rateLimitType")
        return (
            "limit.noticed",
            {
                "window": window if window in KNOWN_WINDOWS else "unknown",
                "status": "rejected" if event.info.get("status") == "rejected" else "allowed",
            },
            None,
        )
    return None


def _of_codex(event: Any) -> tuple[str, dict[str, Any], Any] | None:
    if not isinstance(event, dict) or not str(event.get("type", "")).startswith("item."):
        return None
    item = event.get("item")
    if not isinstance(item, dict):
        return None
    kind, stage = item.get("type"), event["type"]
    if kind == "agent_message":
        text = item.get("text")
        if stage != "item.completed" or not isinstance(text, str):
            return None
        return "model.said", {"characters": len(text)}, text
    if kind in ("reasoning", "error") or kind not in KNOWN_TOOLS:
        return None
    if stage == "item.started":
        return "tool.called", {"tool": kind}, item.get("command")
    if stage == "item.completed":
        outcome = "failed" if item.get("status") in ("failed", "declined") else "succeeded"
        # A start is no evidence of an answer: only a completion that is seen is one.
        return "tool.answered", {"outcome": outcome}, item.get("aggregated_output")
    return None


def _known(name: str) -> str:
    return name if name in KNOWN_TOOLS else "unknown"


def _within(value: Any, limit: int) -> int | None:
    """The size of a value in bytes as text, walked no further than `limit` allows; None
    if it is larger. The work done here, in a provider's callback, is bounded by the
    limit whatever the value is: a string longer than the limit in characters is not
    encoded, and a container wider than what is left is not walked (S8-2.4, S8-S1-1.4)."""
    seen, pending = 0, [value]
    while pending:
        each = pending.pop()
        if isinstance(each, str):
            if len(each) > limit - seen:
                return None
            # As it would be written in JSON, escapes and all: bounded, since the string
            # is no longer than what is left of the limit (S8-S1-3.2).
            seen += len(json.dumps(each, ensure_ascii=False).encode("utf-8", "replace")) + 2
        elif isinstance(each, Mapping):
            if 2 * len(each) > limit - seen:
                return None
            seen += 2 * len(each)
            pending.extend(each.keys())
            pending.extend(each.values())
        elif isinstance(each, list | tuple):
            if len(each) > limit - seen:
                return None
            seen += len(each)
            pending.extend(each)
        else:
            # As it would be written: a number by its digits, with what separates it.
            seen += len(str(each)) + 2
        if seen > limit:
            return None
    return seen


def lines_of(
    value: Any, secrets: tuple[str, ...], room: int | None = None
) -> tuple[list[str], str | None]:
    """A value's text as lines, redacted whole and then split and cut; or no lines and why
    its text is omitted. Run off the loop a provider's deadline runs on."""
    # With whatever space comes before it: that is still JSON (S8-S1-3.1).
    if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
        # A structure an adapter has already written out, as Claude's does a tool's
        # structured result: read back, so that it is redacted as the structure it is
        # and a member that names a secret is masked whole (S8-S1-1.1).
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    try:
        shown = redact(value, secrets)
    except Unclassifiable as cannot:
        return [], f"text omitted: it could not be classified ({cannot})"
    text = visible(shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False))
    if room is not None and len(text.encode("utf-8", "replace")) > room:
        # More than was reserved for it: not kept, and not split into lines to be held.
        return [], "text omitted: the tail was holding too much"
    # Split no further than is kept: what is beyond the most lines a value becomes is
    # counted, and never made into a list of lines (S8-S1-3.2).
    parts = text.split("\n", MOST_LINES)
    if len(parts) > MOST_LINES:
        more = parts[MOST_LINES].count("\n") + 1
        return [_cut(each) for each in parts[:MOST_LINES]] + [
            f"… {more} more line(s) not shown"
        ], None
    return [_cut(each) for each in parts], None


def _cut(line: str) -> str:
    if len(line) <= LONGEST_LINE:
        return line
    kept = line[:LONGEST_LINE]
    # Never through a mask: a cut inside one moves to before it.
    opened = kept.rfind("[redacted")
    if opened != -1 and "]" not in kept[opened:]:
        kept = kept[:opened]
    return kept + " … (cut)"


# --- Capture, in the worker ----------------------------------------------------------


@dataclass
class _View:
    """What a worker last learned of a project's session, and until when it may act on
    it, by its own clock and from when it asked."""

    revision: int
    level: str
    ends_at_ms: int
    asked_at: float
    good_until: float
    # The installation's term when it was asked: what an append is fenced by.
    term: int


class Capture:
    """A worker's capture. `observer` gives a call the function its adapter calls for each
    event. That function makes nothing outside a session, never waits, and lets nothing it
    raises reach the adapter. `run` refreshes what the worker knows and publishes."""

    def __init__(
        self,
        pool: Any,
        broker: Any,
        installation: str,
        secrets: tuple[str, ...],
        *,
        clock: Callable[[], float] = time.monotonic,
        every: float = EVERY,
    ) -> None:
        self._pool, self._broker, self._installation = pool, broker, installation
        self._secrets, self._clock, self._every = secrets, clock, every
        self._views: dict[str, _View | None] = {}
        self._asked: dict[str, float] = {}
        self._queue: asyncio.Queue[tuple[Any, ...]] = asyncio.Queue()
        self._held = 0
        self._dropped: dict[tuple[str, int], int] = {}
        self._wanted = asyncio.Event()
        self.failures = 0

    @property
    def held(self) -> int:
        return self._held

    def _view(self, project_id: str) -> _View | None:
        if project_id not in self._views:
            # Served for the first time: asked about at once, and nothing until then.
            self._views[project_id] = None
            self._wanted.set()
        view = self._views[project_id]
        # Past what it learned is good for, it knows of no session (S8-2.1).
        return view if view is not None and self._clock() < view.good_until else None

    def observer(self, project_id: str, role: str, worker: str, call: str) -> Callable[[Any], None]:
        who = {"role": role, "worker": worker, "call": call}
        # Asked about from when the call is watched, not from its first event: a session
        # already on is known by the time anything arrives.
        self._view(project_id)

        def on_event(event: Any) -> None:
            try:
                view = self._view(project_id)
                if view is None:
                    return
                # Codex's adapter gives its events as it read them; Claude's as what it
                # made of them.
                line = projected(event, "codex" if isinstance(event, dict) else "claude")
                if line is not None:
                    self._hand_off(project_id, view, who, *line)
            except Exception:  # noqa: BLE001 - nothing of capture reaches the call
                self.failures += 1

        return on_event

    def note(
        self, project_id: str, role: str, worker: str, call: str, kind: str, **said: Any
    ) -> None:
        """A line of the worker's own making about a call: it was launched, it ended."""
        try:
            view = self._view(project_id)
            if view is not None:
                who = {"role": role, "worker": worker, "call": call}
                # What the worker says of a call is published by the same rules as
                # anything else: a configured name is text somebody chose (S8-S1-2.5).
                self._hand_off(
                    project_id, view, who, kind,
                    {name: self._plain(each) for name, each in said.items()}, None,
                )  # fmt: skip
        except Exception:  # noqa: BLE001
            self.failures += 1

    def _plain(self, said: Any) -> Any:
        if not isinstance(said, str):
            return said
        try:
            # One line of a terminal, whatever is in it: a line break in a configured
            # name is shown as one, and does not begin another line (S8-S1-3.5).
            shown = visible(redact_text(said, self._secrets))
            return _cut(shown.replace("\n", "\\n").replace("\t", "\\t"))[:200]
        except Unclassifiable:
            return "omitted"

    def _hand_off(
        self,
        project_id: str,
        view: _View,
        who: dict[str, str],
        kind: str,
        said: dict[str, Any],
        value: Any,
    ) -> None:
        omitted = None
        size = 256
        if view.level != TEXT or value is None:
            value = None
        else:
            measured = _within(value, LARGEST)
            if measured is None:
                value, omitted = None, "text omitted: it is larger than a tail shows"
            else:
                size += measured
        if self._held + size > BUDGET:
            key = (project_id, view.revision)
            self._dropped[key] = self._dropped.get(key, 0) + 1
            return
        self._held += size
        base = {"at": time.time(), "revision": view.revision, "level": view.level, **who,
                "kind": kind, **said}  # fmt: skip
        if omitted:
            base["note"] = omitted
        self._queue.put_nowait((project_id, view.revision, base, value, size))

    async def refresh(self) -> None:
        """Ask what session each project served has, and date the answer from when it was
        asked: a reply that comes after it is good for authorises nothing (S8-3.1)."""
        projects = sorted(self._views)
        if not projects:
            return
        asked_at = self._clock()
        try:
            async with self._pool.connection() as connection:
                rows = await (
                    await connection.execute(
                        "SELECT DISTINCT ON (project_id) project_id, revision, level, "
                        "ended_at IS NULL AND ends_at > clock_timestamp() AS active, "
                        "extract(epoch FROM ends_at - clock_timestamp()) AS remaining, "
                        "(extract(epoch FROM ends_at) * 1000)::bigint AS ends_at_ms, "
                        "(SELECT term FROM installation) AS term "
                        "FROM capture_sessions WHERE project_id = ANY(%s) "
                        "ORDER BY project_id, revision DESC",
                        (projects,),
                    )
                ).fetchall()
        except Exception:  # noqa: BLE001 - what it knew lapses by itself
            self.failures += 1
            return
        found = {each["project_id"]: each for each in rows}
        now = self._clock()
        for project_id in projects:
            if self._asked.get(project_id, float("-inf")) > asked_at:
                continue  # something newer is already known
            self._asked[project_id] = asked_at
            row = found.get(project_id)
            # What was lost under a session that is over is of nobody's tail now.
            for key in [each for each in self._dropped if each[0] == project_id]:
                if row is None or not row["active"] or key[1] != row["revision"]:
                    del self._dropped[key]
            if row is None or not row["active"]:
                self._views[project_id] = None
                continue
            good_until = asked_at + min(GOOD_FOR, float(row["remaining"]))
            self._views[project_id] = (
                _View(
                    row["revision"],
                    row["level"],
                    row["ends_at_ms"],
                    asked_at,
                    good_until,
                    int(row["term"]),
                )
                if now < good_until
                else None
            )

    async def ready(self, project_id: str, patience: float = 2.0) -> None:
        """Before a call is watched: learn of the project's session if it has not been
        asked about yet, so that the first call of a worker that has just started is
        tailed from its first event (S8-S1-1.7). Bounded, and never raises."""
        if project_id in self._asked:
            return
        self._views.setdefault(project_id, None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.refresh(), patience)

    async def _append(self, project_id: str, revision: int, line: dict[str, Any]) -> int:
        """One line, if this worker's permission still stands at this moment: asked again
        before each, since a value of many lines outlives the check made before it was
        redacted (S8-S1-1.5). Fenced in Redis by the session's closed marker and by the
        installation's term."""
        view = self._view(project_id)
        if view is None or view.revision != revision:
            return 0
        done = await asyncio.wait_for(
            self._broker.eval(
                _APPEND, 3,
                stream_of(self._installation, project_id, revision),
                closed_marker(self._installation, project_id, revision),
                f"{self._installation}:control",
                KEPT, view.ends_at_ms, json.dumps(line, ensure_ascii=False), view.term,
            ),
            2.0,
        )  # fmt: skip
        # 1: appended. 0: the session is closed, and the line is nobody's. -1: this Redis
        # is not the installation's at the term this worker knows: lost, under a session
        # that may well be on, and counted for it (S8-S1-2.6).
        return int(done)

    async def publish_one(self) -> None:
        """Take one handed-off line and publish it. Redaction is done in a thread; a
        failure loses this line only, and is counted for its session."""
        project_id, revision, base, value, size = await self._queue.get()
        more = 0
        key = (project_id, revision)
        try:
            if self._view(project_id) is None:
                return
            lines = [base]
            if value is not None:
                # Room for what redaction makes of it is reserved before it is made: twice
                # what was handed off, and the per-line overhead of the most lines a
                # value becomes. Without that room its text is not made at all
                # (S8-S1-1.4, S8-S1-2.4).
                more = 2 * size + 256 * (MOST_LINES + 1)
                texts: list[str] = []
                omitted: str | None = "text omitted: the tail was holding too much"
                if self._held + more > BUDGET:
                    more = 0
                else:
                    self._held += more
                    texts, omitted = await asyncio.to_thread(
                        lines_of, value, self._secrets, 2 * size
                    )
                if omitted:
                    base["note"] = omitted
                lines = [base] + [
                    {**base, "kind": f"{base['kind']}.text", "text": each} for each in texts
                ]
            lost = self._dropped.get(key, 0)
            # Said first, and forgotten only once Redis has it (S8-S1-1.10).
            if lost and 1 == await self._append(
                project_id, revision, {**base, "kind": "lines.dropped", "count": lost}
            ):
                self._dropped[key] = self._dropped.get(key, 0) - lost
                if self._dropped[key] <= 0:
                    del self._dropped[key]
            for line in lines:
                done = await self._append(project_id, revision, line)
                if done == -1:
                    self._dropped[key] = self._dropped.get(key, 0) + 1
                if done != 1:
                    break
        except Exception:  # noqa: BLE001
            self.failures += 1
            # Lost to this session's tail: counted for it, and said when it can be.
            if self._view(project_id) is not None:
                self._dropped[key] = self._dropped.get(key, 0) + 1
        finally:
            self._held -= size + more

    async def run(self, stop: asyncio.Event) -> None:
        """Until told to stop: refresh, and publish what is handed off."""

        async def refreshing() -> None:
            while not stop.is_set():
                await self.refresh()
                self._wanted.clear()
                waits = [asyncio.create_task(stop.wait()), asyncio.create_task(self._wanted.wait())]
                await asyncio.wait(waits, timeout=self._every, return_when=asyncio.FIRST_COMPLETED)
                for each in waits:
                    each.cancel()

        async def publishing() -> None:
            while not stop.is_set():
                await self.publish_one()

        tasks = [asyncio.create_task(refreshing()), asyncio.create_task(publishing())]
        await stop.wait()
        for each in tasks:
            each.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# --- Reading -------------------------------------------------------------------------


def _matches(line: Mapping[str, Any], narrowed: Mapping[str, str | None]) -> bool:
    for name in ("role", "worker", "call"):
        if narrowed.get(name) and line.get(name) != narrowed[name]:
            return False
    wanted = narrowed.get("search")
    # In what a reader sees of the line, as it is shown: its values, and not their
    # serialisation, in which a quote has a backslash before it (S8-S1-3.6).
    return not wanted or any(wanted in str(each) for each in line.values())


async def read(
    pool: Any,
    broker: Any,
    installation: str,
    project_id: str,
    *,
    cursor: str | None = None,
    connecting: Callable[[], Any] | None = None,
    **narrowed: str | None,
) -> dict[str, Any]:
    """The lines of the project's current session, after a cursor if one is given, and how
    the tail stands. The session is read from PostgreSQL here, afresh: this is the moment
    a batch is authorised, and no line of a session that is not current is returned
    (S8-2.3, S8-3.4). It changes nothing anywhere (S8-3.3).

    `state` is one of: `off` (no session is active); `on` (lines may follow, perhaps
    none yet); `unreadable` (the session is active and its lines could not be read, with
    why). A cursor is of a session and a broker as well as an entry: one of another is
    said to be replaced, and reading starts from what there is."""
    # How a connection is had for each of the two checks: the pool's own, or one a caller
    # gives that can write nothing, as the dashboard's does (S8-S2-1.3).
    connecting = connecting or pool.connection
    async with connecting() as connection:
        session = await latest(connection, project_id)
        row = await (await connection.execute("SELECT term FROM installation")).fetchone()
    term = int(row["term"]) if row else 0
    said: dict[str, Any] = {
        "session": None if session is None else facts(session),
        "lines": [],
        "cursors": [],
        "cursor": cursor,
        "replaced": False,
        "kept": None,
    }
    if session is None or session["standing"] != "active":
        return {**said, "state": "off", "cursor": None}
    try:
        marked = await asyncio.wait_for(broker.get(f"{installation}:control"), WAIT)
        if marked is None or int(marked) != term:
            return {
                **said,
                "state": "unreadable",
                "why": "this Redis is not the one the control plane uses now",
            }
        mine = f"{session['revision']}:{int(marked)}:"
        after = "-"
        if cursor is not None:
            if cursor.startswith(mine):
                # No entry yet after the stream's identity: it has examined none, which
                # is not the same as having examined one that is gone (S8-S1-2.7).
                after = "(" + cursor[len(mine) :] if cursor[len(mine) :] else "-"
            else:
                # Of another session, or of another broker: what it pointed into is gone.
                said["replaced"] = True
        stream = stream_of(installation, project_id, session["revision"])
        # The whole of what is kept, in one read: its oldest entry, how many there are,
        # and those after the cursor are all of that one moment. A trim between two
        # reads cannot pass a follower unseen (S8-S1-2.3, S8-S1-3.3).
        window = await asyncio.wait_for(broker.xrange(stream, count=KEPT), 3 * WAIT)
        kept = len(window)
        # Whether the entry this reader had got to is still there. If the oldest kept is
        # later, the stream was trimmed past it: part of the tail is not to be had, and
        # reading starts from what there is (S8-1.8).
        if after not in ("-", "(") and window and _later(window[0][0], after[1:]):
            said["replaced"], after = True, "-"
        entries = (
            window
            if after in ("-", "(")
            else [each for each in window if _later(each[0], after[1:])]
        )
        # Asked again after Redis was read: this is when the batch is authorised. If the
        # session or the installation's term changed meanwhile, what was read may be of
        # a session that is over or a Redis the installation has left, and none of it is
        # returned (S8-3.4, S8-S1-1.6).
        try:
            async with connecting() as connection:
                again = await latest(connection, project_id)
                row = await (await connection.execute("SELECT term FROM installation")).fetchone()
        except Exception as failed:  # noqa: BLE001
            # Redis answered, and the record could not be asked whether the session
            # still stands: nothing is returned, and that is the reason given, not that
            # Redis failed (S8-S2-3.1).
            return {
                **said,
                "state": "unreadable",
                "why": "Relay could not confirm the capture session in its database "
                f"({type(failed).__name__}): nothing is shown until it can",
            }
        now_term = int(row["term"]) if row else 0
        if again is None or again["standing"] != "active":
            # Off, as of the check made after Redis was read: said as that, at once, and
            # not as the session the first check saw (S8-S2-2.2).
            return {
                **said,
                "session": None if again is None else facts(again),
                "state": "off",
                "cursor": None,
            }
        if again["revision"] != session["revision"] or now_term != term:
            return {
                **said,
                "session": facts(again),
                "state": "unreadable",
                "why": "the tail or the control plane changed while it was being read: ask again",
            }
    except Exception as failed:  # noqa: BLE001
        return {
            **said,
            "state": "unreadable",
            "why": f"Redis could not be asked: {type(failed).__name__}",
        }
    lines, cursors = [], []
    for entry, fields in entries:
        try:
            line = json.loads(fields["line"])
        except KeyError, ValueError:
            continue
        if _matches(line, narrowed):
            lines.append(line)
            # Where a reader has got to once it has this line, and no further: a reader
            # cut off after it resumes at the next, and misses none (S8-S2-1.1).
            cursors.append(mine + entry)
    return {
        **said,
        "state": "on",
        "lines": lines,
        "cursors": cursors,
        # Of this stream even before its first entry, so that a quiet follower is told
        # when the session under it changes (S8-S1-1.8).
        "cursor": mine + entries[-1][0]
        if entries
        else (cursor if cursor is not None and not said["replaced"] else mine),
        "kept": kept,
    }


def _later(entry: str, than: str) -> bool:
    def parts(identity: str) -> tuple[int, int]:
        left, _, right = identity.partition("-")
        return int(left), int(right or 0)

    try:
        return parts(entry) > parts(than)
    except ValueError:
        return True


def line_text(line: Mapping[str, Any]) -> str:
    """A line for a terminal: when, who, what; and its text, if it has one."""
    at = time.strftime("%H:%M:%S", time.gmtime(float(line.get("at", 0))))
    who = f"{line.get('role', '?')} {str(line.get('call', ''))[:8]}"
    if "text" in line:
        return f"{at}  {who}  | {line['text']}"
    more = "  ".join(
        f"{name}={value}"
        for name, value in line.items()
        if name not in ("at", "revision", "level", "role", "worker", "call", "kind")
    )
    return f"{at}  {who}  {line.get('kind')}" + (f"  {more}" if more else "")


def export(destination: Any, lines: list[dict[str, Any]]) -> int:
    """Write lines, as they are kept, to a new file only its owner can read, one JSON
    object a line. Refuses a destination that exists, at the moment it is published and
    not only when it is first looked at; and leaves no partial file under the name asked
    for (S8-1.9, S8-2.8)."""
    import os
    import tempfile
    from pathlib import Path

    destination = Path(destination)
    # Owner-only from the moment it is created, beside where it is to go.
    handle, temporary = tempfile.mkstemp(prefix=".relay-logs-", dir=destination.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as writing:
            for line in lines:
                writing.write(json.dumps(line, ensure_ascii=False) + "\n")
        # A link to it under the name asked for: this fails if the name is taken.
        os.link(temporary, destination)
    finally:
        os.unlink(temporary)
    return len(lines)


def cursor_of(typed: str | None) -> str | None:
    """A cursor as a reader may give one, or None if what was given is not one: a
    revision, a term, and an entry of a stream or nothing. Nothing else that is typed is
    carried into a read or echoed back (S8-S2-1.4)."""
    import re

    shaped = r"\d{1,9}:\d{1,9}:(\d{1,20}-\d{1,20})?"
    return typed if typed and re.fullmatch(shaped, typed) else None
