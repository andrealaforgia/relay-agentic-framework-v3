"""Slice 8, step 1: the log tail. A capture session is the permission; a worker makes a
line only inside one; and no fresh read returns a line of a session that is over."""

from __future__ import annotations

from typing import Any

import pytest
import redis.asyncio as redis

from relay.application import tail
from relay.application.leadership import installation_of
from relay.application.stories import set_logs
from relay.domain.story import HumanAction
from relay.providers.stream import Said, ToolCall, ToolOutcome
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    Calling,
    calling,
)
from tests.integration.trunk_world import PROJECT

SECRET = 'known"secret\\value-0123456789'


class Tailing:
    """A project, its broker, and a worker's capture with a clock the test moves."""

    def __init__(self, world: Any, broker: Any, installation: str, term: int) -> None:
        self.pool, self.broker, self.installation, self.term = (
            world.database,
            broker,
            installation,
            term,
        )
        self.now = 1000.0
        self.capture = tail.Capture(
            self.pool, broker, installation, (SECRET,), clock=lambda: self.now
        )
        self.see = self.capture.observer(PROJECT, "builder", "w-1", "call-1")

    async def decide(self, request: str, action: str, **said: str) -> Any:
        async with self.pool.connection() as connection:
            shown = tail.as_shown(await tail.latest(connection, PROJECT))
        return await set_logs(
            self.pool,
            PROJECT,
            HumanAction(PRODUCT_OWNER, request, "logs", action, {"as_shown": shown, **said}),
        )

    async def on(self, request: str, level: str = "activity", minutes: str = "30") -> Any:
        return await self.decide(request, "logs_on", level=level, minutes=minutes)

    async def off(self, request: str) -> Any:
        return await self.decide(request, "logs_off")

    async def settle(self) -> None:
        """What a worker's two loops do, once each: learn, and publish what was handed off."""
        await self.capture.refresh()
        while not self.capture._queue.empty():
            await self.capture.publish_one()

    async def read(self, **more: Any) -> dict[str, Any]:
        return await tail.read(self.pool, self.broker, self.installation, PROJECT, **more)

    async def close(self) -> int:
        return await tail.close_what_is_owed(self.pool, self.broker, self.installation, self.term)


@pytest.fixture
async def tailing(calling: Calling, broker: redis.Redis) -> Tailing:  # noqa: F811
    async with calling.world.database.connection() as connection:
        installation = await installation_of(connection)
        row = await (await connection.execute("SELECT term FROM installation")).fetchone()
    term = int(row["term"]) if row else 0
    await broker.set(f"{installation}:control", str(term))
    return Tailing(calling.world, broker, installation, term)


def kinds(found: dict[str, Any]) -> list[str]:
    return [each["kind"] for each in found["lines"]]


async def test_one_call_is_tailed_only_inside_a_session_and_at_that_sessions_level(
    tailing: Tailing,
) -> None:
    """S8-1.1: off, then activity, then text, then off, across one call. Each interval
    has an event that says which it was."""
    tailing.see(Said("said while OFF-BEFORE"))
    await tailing.settle()
    assert (await tailing.read())["state"] == "off"

    assert (await tailing.on("l-1")).disposition == "effective"
    await tailing.settle()
    tailing.see(Said("said in ACTIVITY"))
    tailing.see(ToolCall("t-1", "Bash", {"command": "echo ACTIVITY-INPUT"}))
    await tailing.settle()
    first = await tailing.read()
    assert first["state"] == "on" and kinds(first) == ["model.said", "tool.called"]
    assert "ACTIVITY" not in str(first["lines"]) and first["lines"][1]["tool"] == "Bash"
    assert first["lines"][0]["characters"] == len("said in ACTIVITY")

    assert (await tailing.on("l-2", "text")).disposition == "effective"  # a new session
    await tailing.settle()
    tailing.see(Said(f"said in TEXT with {SECRET} beside it"))
    tailing.see(ToolOutcome("t-1", False, "line one\nline two"))
    await tailing.settle()
    second = await tailing.read()
    assert second["session"]["revision"] == 2 and "ACTIVITY" not in str(second["lines"])
    texts = [each["text"] for each in second["lines"] if "text" in each]
    assert texts == [
        "said in TEXT with [redacted: a value of this worker's environment] beside it",
        "line one",
        "line two",
    ]
    assert SECRET not in str(second["lines"])
    # As it is stored: nothing unredacted is kept anywhere.
    stored = await tailing.broker.xrange(tail.stream_of(tailing.installation, PROJECT, 2))
    assert SECRET not in str(stored) and "known" not in str(stored)

    assert (await tailing.off("l-3")).disposition == "effective"
    await tailing.settle()
    tailing.see(Said("said while OFF-AFTER"))
    await tailing.settle()
    after = await tailing.read()
    assert after["state"] == "off" and after["lines"] == []
    assert await tailing.close() == 2
    for revision in (1, 2):
        assert not await tailing.broker.exists(
            tail.stream_of(tailing.installation, PROJECT, revision)
        )
    assert await tailing.pool_events() == [
        "logs.enabled",
        "logs.enabled",
        "logs.disabled",
    ]


async def _events(pool: Any) -> list[str]:
    async with pool.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT event_type FROM events WHERE event_type LIKE 'logs.%' ORDER BY sequence"
            )
        ).fetchall()
    return [each["event_type"] for each in rows]


Tailing.pool_events = lambda self: _events(self.pool)  # type: ignore[attr-defined]


async def test_what_a_worker_learned_is_good_for_ten_seconds_from_when_it_asked(
    tailing: Tailing,
) -> None:
    """S8-2.1, S8-3.1: it stops collecting when it cannot ask, and a reply that comes
    late authorises nothing."""
    await tailing.on("l-1", "text", "1440")
    await tailing.settle()
    tailing.now += 9
    tailing.see(Said("within what it learned"))
    tailing.now += 2  # eleven seconds after it asked, and it has not asked again
    tailing.see(Said("past what it learned"))
    assert tailing.capture._queue.qsize() == 1

    # A reply that takes twelve seconds: dated from when it was asked, it is over already.
    real = tailing.pool.connection

    class Slow:
        def __init__(self) -> None:
            self._inner = real()

        async def __aenter__(self) -> Any:
            found = await self._inner.__aenter__()
            tailing.now += 12
            return found

        async def __aexit__(self, *told: object) -> Any:
            return await self._inner.__aexit__(*told)

    tailing.pool.connection = lambda: Slow()  # type: ignore[method-assign]
    try:
        await tailing.capture.refresh()
    finally:
        tailing.pool.connection = real  # type: ignore[method-assign]
    tailing.see(Said("after a reply that came too late"))
    assert tailing.capture._queue.qsize() == 1
    await tailing.settle()
    tailing.see(Said("after asking again"))
    assert tailing.capture._queue.qsize() == 1  # the first was published; this is the next


async def test_capture_never_reaches_the_call_and_keeps_within_its_budget(
    tailing: Tailing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S8-1.2, S8-2.4, S8-3.5: whatever capture does wrong, the observer returns; and
    with nothing published, what it holds stays bounded, and what it drops is counted for
    its own session."""
    await tailing.on("l-1", "text")
    await tailing.settle()

    def broken(*_: Any) -> Any:
        raise RuntimeError("projection failed")

    monkeypatch.setattr(tail, "projected", broken)
    tailing.see(Said("the terminal event, say"))  # returns, and raises nothing
    assert tailing.capture.failures == 1
    monkeypatch.undo()

    huge = {"content": "x" * (tail.LARGEST + 1)}
    tailing.see(ToolCall("t", "Write", huge))  # too large to be text: its activity only
    for _ in range(200):
        tailing.see(Said("y" * 60_000))  # Redis is not being written to: these pile up
    assert tailing.capture.held <= tail.BUDGET
    assert tailing.capture._dropped[(PROJECT, 1)] > 100
    other = tailing.capture.observer("another-project", "qa", "w-1", "call-2")
    other(Said("nothing: that project has no session"))
    await tailing.settle()

    found = await tailing.read()
    [lost] = [each for each in found["lines"] if each["kind"] == "lines.dropped"]
    assert lost["count"] > 100 and lost["revision"] == 1
    [large] = [each for each in found["lines"] if each["kind"] == "tool.called"]
    assert large["note"] == "text omitted: it is larger than a tail shows"
    assert tailing.capture.held == 0
    assert (PROJECT, 1) not in tailing.capture._dropped


async def test_a_line_handed_off_before_off_cannot_bring_the_stream_back(
    tailing: Tailing,
) -> None:
    """S8-2.2: the publisher has passed its last check; `off` commits and the stream is
    closed; the publisher goes on. And a close that Redis did not hear is done later."""
    await tailing.on("l-1", "text")
    await tailing.settle()
    tailing.see(Said("published before"))
    await tailing.settle()
    tailing.see(Said("handed off, and not yet published"))
    stream = tail.stream_of(tailing.installation, PROJECT, 1)

    await tailing.off("l-2")
    assert await tailing.close() == 1  # deleted, and marked closed
    await tailing.capture.publish_one()  # the worker still thinks its session is on

    assert not await tailing.broker.exists(stream)
    assert await tailing.close() == 0  # said of this broker once

    # Another session, turned off while Redis cannot be told.
    await tailing.on("l-3", "text")
    await tailing.settle()
    tailing.see(Said("in the second"))
    await tailing.settle()
    second = tail.stream_of(tailing.installation, PROJECT, 2)
    assert await tailing.broker.exists(second)
    await tailing.off("l-4")
    assert (await tailing.read())["lines"] == []  # denied at once, though it is still there
    assert await tailing.broker.exists(second)
    assert await tailing.close() == 1 and not await tailing.broker.exists(second)
    # Asked to close on a Redis that is not the installation's at that term: nothing is
    # deleted there in Relay's name, and nothing is said to be closed (S8-3.2, S8-S1-1.2).
    assert (
        await tail.close_what_is_owed(
            tailing.pool, tailing.broker, tailing.installation, tailing.term + 1
        )
        == 0
    )
    async with tailing.pool.connection() as connection:
        closed_in = await (
            await connection.execute("SELECT closed_in_broker FROM capture_sessions ORDER BY 1")
        ).fetchall()
    assert [each["closed_in_broker"] for each in closed_in] == [tailing.term, tailing.term]


async def test_a_decision_is_held_to_the_session_as_it_was_shown(tailing: Tailing) -> None:
    """S8-1.7, S8-2.7: a stale off; an on prepared against a session that has since run
    out; and a replay that extends nothing."""
    first = await tailing.on("l-1")
    async with tailing.pool.connection() as connection:
        shown = tail.as_shown(await tail.latest(connection, PROJECT))  # 1:active
        before = (await tail.latest(connection, PROJECT))["ends_at"]
    await tailing.on("l-2", "text")

    stale = await set_logs(
        tailing.pool,
        PROJECT,
        HumanAction(PRODUCT_OWNER, "l-3", "logs", "logs_off", {"as_shown": shown}),
    )
    assert stale.disposition == "stale"
    async with tailing.pool.connection() as connection:
        now = await tail.latest(connection, PROJECT)
        assert (now["revision"], now["standing"]) == (2, "active")
        shown = tail.as_shown(now)  # 2:active
        await connection.execute(
            "UPDATE capture_sessions SET enabled_at = enabled_at - interval '2 hours', "
            "ends_at = clock_timestamp() - interval '1 second' WHERE revision = 2"
        )
    ran_out = await set_logs(
        tailing.pool,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER, "l-4", "logs", "logs_on",
            {"level": "text", "minutes": "30", "as_shown": shown},
        ),
    )  # fmt: skip
    assert ran_out.disposition == "stale"
    # The first request, sent again: its receipt, and nothing extended or turned on.
    again = await set_logs(
        tailing.pool,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER, "l-1", "logs", "logs_on",
            {"level": "activity", "minutes": "30", "as_shown": "0"},
        ),
    )  # fmt: skip
    assert again == first
    async with tailing.pool.connection() as connection:
        assert (await tail.latest(connection, PROJECT))["standing"] == "ended"
        [kept] = await (
            await connection.execute("SELECT ends_at FROM capture_sessions WHERE revision = 1")
        ).fetchall()
    assert kept["ends_at"] == before
    assert (await tailing.read())["state"] == "off"
    assert await tailing.pool_events() == ["logs.enabled", "logs.enabled"]
    for bad in ({"level": "loud", "minutes": "5"}, {"level": "text", "minutes": "0"},
                {"level": "text", "minutes": "1441"}):  # fmt: skip
        with pytest.raises(Exception, match="tail"):
            await tailing.decide("bad", "logs_on", **bad)


async def test_a_reader_resumes_from_its_cursor_and_is_told_when_it_cannot(
    tailing: Tailing,
) -> None:
    """S8-1.8, S8-2.3, S8-3.4: history to live; trimming past the reader; another
    session; a broker that is not the installation's; and filters."""
    await tailing.on("l-1", "text")
    await tailing.settle()
    for number in range(3):
        tailing.see(Said(f"line {number}"))
    await tailing.settle()
    history = await tailing.read()
    assert len(history["lines"]) == 6 and history["kept"] == 6

    assert (await tailing.read(cursor=history["cursor"]))["lines"] == []
    tailing.see(Said("line 3"))
    qa = tailing.capture.observer(PROJECT, "qa", "w-2", "call-2")
    qa(Said("from another role"))
    await tailing.settle()
    live = await tailing.read(cursor=history["cursor"])
    assert [each.get("text") for each in live["lines"] if "text" in each] == [
        "line 3",
        "from another role",
    ]
    assert not live["replaced"]
    assert kinds(await tailing.read(role="qa")) == ["model.said", "model.said.text"]
    # Each matching line has where a reader has got to with it: cut off after the first
    # of two, a reader resumes at the second, once (S8-S2-1.1).
    filtered = await tailing.read(search="line")
    assert len(filtered["cursors"]) == len(filtered["lines"]) == 4
    assert len(set(filtered["cursors"])) == 4 and filtered["cursors"][-1] != filtered["cursor"]
    resumed = await tailing.read(search="line", cursor=filtered["cursors"][0])
    assert [each["text"] for each in resumed["lines"]] == ["line 1", "line 2", "line 3"]
    for typed, taken in (
        (filtered["cursor"], filtered["cursor"]), (f"1:{tailing.term}:", f"1:{tailing.term}:"),
        ("1:2:3-4\nevent: forged", None), ("../etc", None), ("", None), (None, None),
    ):  # fmt: skip
        assert tail.cursor_of(typed) == taken
    assert len((await tailing.read(search="line 2"))["lines"]) == 1
    assert (await tailing.read(call="call-2", search="line"))["lines"] == []

    # Trimmed past where a reader was.
    await tailing.broker.xtrim(
        tail.stream_of(tailing.installation, PROJECT, 1), maxlen=2, approximate=False
    )
    overtaken = await tailing.read(cursor=history["cursor"])
    assert overtaken["replaced"] is True and len(overtaken["lines"]) == 2
    assert not (await tailing.read(cursor=overtaken["cursor"]))["replaced"]

    # Another session: the old cursor points into what is gone.
    await tailing.on("l-2", "activity")
    await tailing.settle()
    tailing.see(Said("in the new one"))
    await tailing.settle()
    changed = await tailing.read(cursor=live["cursor"])
    assert changed["replaced"] is True and kinds(changed) == ["model.said"]
    assert changed["session"]["revision"] == 2

    # A Redis that is not the installation's: unreadable, not empty.
    await tailing.broker.set(f"{tailing.installation}:control", str(tailing.term - 1))
    async with tailing.pool.connection() as connection:
        await connection.execute("UPDATE installation SET term = term + 1")
    unreadable = await tailing.read()
    assert unreadable["state"] == "unreadable" and unreadable["kept"] is None
    assert "not the one the control plane uses" in unreadable["why"]
    away = redis.from_url("redis://127.0.0.1:1", decode_responses=True)
    try:
        gone = await tail.read(tailing.pool, away, tailing.installation, PROJECT)
    finally:
        await away.aclose()
    assert gone["state"] == "unreadable" and gone["lines"] == []


async def test_the_command_says_what_a_tail_shows_who_reads_it_and_what_off_does_not_undo(
    tailing: Tailing,
) -> None:
    """D-26 to D-28, as the Product Owner reads them before the passphrase."""
    from types import SimpleNamespace

    from relay.cli import deciding

    relay: Any = SimpleNamespace(
        pool=tailing.pool,
        installation=tailing.installation,
        streams=SimpleNamespace(client=tailing.broker),
        features=SimpleNamespace(
            logs=lambda project, action: set_logs(tailing.pool, project, action)
        ),
    )
    quiet = await deciding.resolve(relay, PROJECT, "logs", "logs", "on|activity|30")
    assert "nothing anyone wrote" in quiet.shown and "WHAT IS WRITTEN" not in quiet.shown
    loud = await deciding.resolve(relay, PROJECT, "logs", "logs", "on|text|45")
    for said in (
        "for 45 minute(s), at the text level",
        "source code, the contents of files, and the output of commands",
        "This is best effort",
        "anyone who can open this project's dashboard, a published one included",
        "up to ten seconds",
    ):
        assert said in loud.shown, said
    receipt = await loud.carry_out("cli-1")
    assert receipt.disposition == "effective" and "as session 1" in receipt.outcome
    for bad in ("on|loud|5", "on|text|0", "on|text|soon", "sideways"):
        with pytest.raises(deciding.CannotDecide):
            await deciding.resolve(relay, PROJECT, "logs", "logs", bad)
    # Sent again as typed it is that request; with another level, another.
    again = await deciding.receipt_on_record(
        tailing.pool, "cli-1", PROJECT, "logs", "logs", "on|text|45", None
    )
    assert again == receipt
    with pytest.raises(deciding.CannotDecide, match="something else"):
        await deciding.receipt_on_record(
            tailing.pool, "cli-1", PROJECT, "logs", "logs", "on|activity|45", None
        )

    await tailing.settle()
    tailing.see(Said("something"))
    await tailing.settle()
    stream = tail.stream_of(tailing.installation, PROJECT, 1)
    assert await tailing.broker.exists(stream)
    replacing = await deciding.resolve(relay, PROJECT, "logs", "logs", "on|activity|5")
    assert "This replaces session 1, at the text level, whose lines are deleted" in replacing.shown
    turning_off = await deciding.resolve(relay, PROJECT, "logs", "logs", "off")
    assert "stay with whoever has them" in turning_off.shown
    assert "keeps what it had until this session's original end" in turning_off.shown
    assert (await turning_off.carry_out("cli-2")).disposition == "effective"
    # The command itself closed what was over: the lines are gone from Redis.
    assert not await tailing.broker.exists(stream)
    assert (await replacing.carry_out("cli-3")).disposition == "stale"  # shown while it was on
    with pytest.raises(deciding.CannotDecide, match="no tail is on"):
        await deciding.resolve(relay, PROJECT, "logs", "logs", "off")
    # Typed another way, the same number of minutes is the same request (S8-S1-1.9).
    assert (
        await deciding.receipt_on_record(
            tailing.pool, "cli-1", PROJECT, "logs", "logs", "on|text|045", None
        )
        == receipt
    )


async def test_a_search_is_of_all_that_is_kept_and_a_quiet_follower_learns_of_a_change(
    tailing: Tailing,
) -> None:
    """S8-S1-1.3, S8-S1-1.8."""
    await tailing.on("l-1", "activity")
    await tailing.settle()
    quiet = await tailing.read()
    assert quiet["lines"] == [] and quiet["cursor"] == f"1:{tailing.term}:"
    # Its first ordinary line is a line, and no loss (S8-S1-2.7).
    tailing.capture.note(PROJECT, "builder", "w-1", "call-first", "call.launched")
    await tailing.settle()
    first = await tailing.read(cursor=quiet["cursor"])
    assert first["replaced"] is False and len(first["lines"]) == 1

    for number in range(1500):
        tailing.capture.note(PROJECT, "builder", "w-1", f"call-{number}", "call.launched")
    await tailing.settle()
    found = await tailing.read(search="call-1499")
    assert found["kept"] == 1501 and [each["call"] for each in found["lines"]] == ["call-1499"]
    assert len((await tailing.read())["lines"]) == 1501

    # The level changes under a follower that had seen nothing: it is told.
    await tailing.on("l-2", "text")
    changed = await tailing.read(cursor=quiet["cursor"])
    assert changed["replaced"] is True and changed["session"]["revision"] == 2


async def test_what_was_lost_is_said_once_redis_can_be_told_and_a_first_call_is_tailed(
    tailing: Tailing,
) -> None:
    """S8-S1-1.10, S8-S1-1.7."""
    await tailing.on("l-1", "activity")
    # A worker that has just started, with the tail already on: ready before its first
    # event, with no refresh loop having run.
    fresh = tail.Capture(tailing.pool, tailing.broker, tailing.installation, (), clock=lambda: 5.0)
    await fresh.ready(PROJECT)
    fresh.observer(PROJECT, "qa", "w-9", "first-call")(Said("its first event"))
    assert fresh._queue.qsize() == 1

    await tailing.settle()
    real, tailing.capture._broker = (
        tailing.capture._broker,
        redis.from_url("redis://127.0.0.1:1", decode_responses=True),
    )
    try:
        tailing.see(Said("lost while Redis is away"))
        await tailing.capture.publish_one()
    finally:
        await tailing.capture._broker.aclose()
        tailing.capture._broker = real
    assert tailing.capture._dropped == {(PROJECT, 1): 1}
    tailing.see(Said("after it is back"))
    await tailing.capture.publish_one()
    assert kinds(await tailing.read()) == ["lines.dropped", "model.said"]
    assert tailing.capture._dropped == {}
    # Refused because this Redis is not the installation's at the term the worker knows,
    # with the session still on: lost, and counted for it (S8-S1-2.6).
    await tailing.broker.set(f"{tailing.installation}:control", str(tailing.term + 5))
    tailing.see(Said("refused by a Redis of another term"))
    await tailing.capture.publish_one()
    assert tailing.capture._dropped == {(PROJECT, 1): 1}
    await tailing.broker.set(f"{tailing.installation}:control", str(tailing.term))
    # What the worker says of a call goes by the same rules as anything else (S8-S1-2.5).
    tailing.capture.note(
        PROJECT, "builder", "w-1", "call-x", "call.launched", asked_for=f"model {SECRET}\x1b[2J"
    )
    await tailing.capture.publish_one()
    stored = str(await tailing.broker.xrange(tail.stream_of(tailing.installation, PROJECT, 1)))
    assert "known" not in stored and "\\x1b" in stored and "\x1b" not in stored
    tailing.capture.note(
        PROJECT, "builder", "w-1", "call-y", "call.launched", asked_for="two\nlines"
    )
    await tailing.capture.publish_one()
    [named] = [each for each in (await tailing.read())["lines"] if each["call"] == "call-y"]
    assert "\n" not in tail.line_text(named) and "two\\nlines" in tail.line_text(named)


async def test_a_tail_turned_off_while_it_is_read_is_said_to_be_off(tailing: Tailing) -> None:
    """S8-S2-2.2: by the check made after Redis was read."""
    await tailing.on("l-1", "text")
    await tailing.settle()
    tailing.see(Said("a line"))
    await tailing.settle()
    real = tailing.broker.xrange

    async def then_off(*told: Any, **named: Any) -> Any:
        found = await real(*told, **named)
        await tailing.off("l-2")
        return found

    tailing.broker.xrange = then_off  # type: ignore[method-assign]
    try:
        found = await tailing.read()
    finally:
        tailing.broker.xrange = real  # type: ignore[method-assign]

    assert found["state"] == "off" and found["lines"] == [] and found["cursor"] is None
    assert found["session"]["standing"] == "off"


async def test_a_session_that_cannot_be_confirmed_is_not_blamed_on_redis(tailing: Tailing) -> None:
    """S8-S2-3.1: Redis is read; the check after it fails. Nothing is returned, and the
    reason is the database's."""
    await tailing.on("l-1", "text")
    await tailing.settle()
    tailing.see(Said("a line"))
    await tailing.settle()
    asked = 0

    def failing_the_second() -> Any:
        nonlocal asked
        asked += 1
        if asked == 2:
            raise ConnectionError("the database is away")
        return tailing.pool.connection()

    found = await tail.read(
        tailing.pool, tailing.broker, tailing.installation, PROJECT, connecting=failing_the_second
    )

    assert found["state"] == "unreadable" and found["lines"] == []
    assert "could not confirm the capture session" in found["why"] and "Redis" not in found["why"]
