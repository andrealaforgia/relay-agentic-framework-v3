"""Slice 5, step 2b: an outage of the control plane's Redis is on the ledger once, for
the projects it touched, whichever control plane sees it begin and end."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
import redis.asyncio as redis_errors
from psycopg_pool import AsyncConnectionPool

from relay.application import outages as outages_module
from relay.application.outages import Outages, TransportLedger
from relay.transport.streams import Streams


async def projects(database: AsyncConnectionPool, *names: str) -> None:
    async with database.connection() as connection:
        for name in names:
            await connection.execute(
                "INSERT INTO projects (project_id, repository) VALUES (%s, %s)",
                (name, f"unused-{name}"),
            )


async def told(database: AsyncConnectionPool, project: str) -> list[tuple[str, str]]:
    async with database.connection() as connection:
        rows = await (
            await connection.execute(
                "SELECT event_type, payload ->> 'outage_id' AS outage FROM events "
                "WHERE project_id = %s AND event_type LIKE 'transport.%%' ORDER BY sequence",
                (project,),
            )
        ).fetchall()
    return [(row["event_type"], row["outage"]) for row in rows]


async def test_an_outage_is_told_once_to_each_project_it_touched(
    database: AsyncConnectionPool,
) -> None:
    await projects(database, "a", "b")
    seen = Outages(database)

    for _ in range(3):
        await seen.unreachable("ConnectionError('refused')")
    for _ in range(3):
        await seen.reached()

    for project in ("a", "b"):
        events = await told(database, project)
        assert [kind for kind, _ in events] == ["transport.unreachable", "transport.restored"]
        assert events[0][1] == events[1][1]  # the same outage, named


async def test_a_project_registered_during_an_outage_is_told_nothing_of_it(
    database: AsyncConnectionPool,
) -> None:
    await projects(database, "a")
    seen = Outages(database)
    await seen.unreachable("down")
    await projects(database, "late")

    await seen.reached()

    assert await told(database, "late") == []
    assert len(await told(database, "a")) == 2


async def test_an_outage_begun_under_one_control_plane_is_ended_by_the_next(
    database: AsyncConnectionPool,
) -> None:
    """The record is the database's, not a process's: a control plane that starts while
    an outage is open ends the one it finds, and begins no other."""
    await projects(database, "a")
    await Outages(database).unreachable("down")

    successor = Outages(database)
    await successor.unreachable("still down")
    await successor.reached()

    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",
    ]


async def test_a_publication_cut_short_is_resumed_and_not_repeated(
    database: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await projects(database, "a", "b")
    seen = Outages(database)
    real = outages_module.append_event
    calls: list[str] = []

    async def failing_for_b(connection: Any, project: str, *arguments: Any, **named: Any) -> Any:
        calls.append(project)
        if project == "b" and calls.count("b") == 1:
            raise ConnectionError("the database went away")
        return await real(connection, project, *arguments, **named)

    monkeypatch.setattr(outages_module, "append_event", failing_for_b)
    with pytest.raises(ConnectionError):
        await seen.unreachable("down")

    await seen.tell()
    await seen.reached()

    for project in ("a", "b"):
        assert [kind for kind, _ in await told(database, project)] == [
            "transport.unreachable",
            "transport.restored",
        ]


async def test_two_tellers_at_once_tell_each_project_once(
    database: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two passes of the same control plane, or a control plane and its successor, find
    the same events owed. Each is written by one of them."""
    import asyncio

    await projects(database, "a", "b", "c")
    seen = Outages(database)
    tell = Outages.tell

    async def not_yet(self: Outages) -> None:
        return None

    monkeypatch.setattr(Outages, "tell", not_yet)
    await seen.unreachable("down")
    monkeypatch.setattr(Outages, "tell", tell)

    await asyncio.gather(seen.tell(), Outages(database).tell(), Outages(database).tell())

    for project in ("a", "b", "c"):
        assert [kind for kind, _ in await told(database, project)] == ["transport.unreachable"]


async def test_an_outage_is_recorded_under_the_terms_that_saw_it_begin_and_end(
    database: AsyncConnectionPool,
) -> None:
    """Begun under one control plane's term and ended under its successor's."""
    from relay.application import leadership

    await projects(database, "a")
    async with database.connection() as connection:
        await connection.execute("UPDATE installation SET term = 7")
    token = leadership._TERM.set(7)
    try:
        await Outages(database).unreachable("down")
    finally:
        leadership._TERM.reset(token)
    async with database.connection() as connection:
        await connection.execute("UPDATE installation SET term = 8")
    token = leadership._TERM.set(8)
    try:
        await Outages(database).reached()
    finally:
        leadership._TERM.reset(token)

    async with database.connection() as connection:
        row = await (
            await connection.execute("SELECT began_term, ended_term FROM transport_outages")
        ).fetchone()
    assert row is not None and (row["began_term"], row["ended_term"]) == (7, 8)


class FailingOnce(Outages):
    """A recorder whose first write of each kind fails."""

    def __init__(self, database: AsyncConnectionPool, failing: set[str]) -> None:
        super().__init__(database)
        self.failing = failing

    async def unreachable(self, why: str, at: float | None = None) -> None:
        if "unreachable" in self.failing:
            self.failing.discard("unreachable")
            raise ConnectionError("the database went away")
        await super().unreachable(why, at)

    async def reached(self, at: float | None = None) -> None:
        if "reached" in self.failing:
            self.failing.discard("reached")
            raise ConnectionError("the database went away")
        await super().reached(at)


async def outage_ids(database: AsyncConnectionPool) -> list[Any]:
    async with database.connection() as connection:
        rows = await (
            await connection.execute("SELECT outage_id FROM transport_outages ORDER BY began_at")
        ).fetchall()
    return [row["outage_id"] for row in rows]


async def test_a_failure_to_record_an_outage_is_said_once_and_stops_nothing(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-1.8."""
    said: list[str] = []
    await projects(database, "a")
    ledger = TransportLedger(FailingOnce(database, {"unreachable"}), said.append)

    await ledger.observe("down")
    await ledger.observe("down")

    assert len(said) == 1 and "could not be put on the ledger yet" in said[0]
    assert [kind for kind, _ in await told(database, "a")] == ["transport.unreachable"]


async def test_an_onset_that_could_not_be_written_is_told_though_redis_is_back(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-2.4: the outage's beginning was not written, and Redis was back before the
    next turn. Both are told, in order."""
    await projects(database, "a")
    ledger = TransportLedger(FailingOnce(database, {"unreachable"}), lambda _: None)

    await ledger.observe("down")
    await ledger.observe(None)

    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",
    ]


async def test_an_end_that_could_not_be_written_is_told_before_the_next_outage(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-2.4: two outages, with the end of the first not written in its turn."""
    await projects(database, "a")
    ledger = TransportLedger(FailingOnce(database, {"reached"}), lambda _: None)

    await ledger.observe("down")
    await ledger.observe(None)
    await ledger.observe("down again")
    await ledger.observe(None)

    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",
        "transport.unreachable",
        "transport.restored",
    ]
    assert len(await outage_ids(database)) == 2


async def test_a_publication_that_reached_redis_ends_an_outage(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-2.6: a failed append, a confirmed one, a failure again, then the marker:
    two outages, not one."""
    await projects(database, "a")
    ledger = TransportLedger(Outages(database), lambda _: None)

    await ledger.observe("an append failed")
    ledger.observed(None)  # as a publisher notes an append that returned
    await ledger.observe("an append failed again")
    await ledger.observe(None)

    assert len(await outage_ids(database)) == 2
    ledger.observed(None)  # nothing new to say
    await ledger.record()
    assert len(await told(database, "a")) == 4


class Answering(Streams):
    """A Redis that answers each append as it is told to."""

    def __init__(self, broker: Any, namespace: str, answers: list[BaseException | None]) -> None:
        super().__init__(broker, prefix=namespace)
        self.answers = answers

    async def append(self, *arguments: Any) -> None:
        answer = self.answers.pop(0)
        if answer is not None:
            raise answer
        await super().append(*arguments)


async def pending_message(database: AsyncConnectionPool) -> None:
    from relay.persistence.outbox import enqueue
    from relay.transport.envelope import Envelope, MessageKind

    async with database.connection() as connection:
        await enqueue(
            connection,
            "relay:a:cmd:builder",
            Envelope(
                message_kind=MessageKind.COMMAND,
                event_type="build.requested",
                project_id="a",
                sender="relay/control-plane",
                recipient="builder",
                idempotency_key=str(uuid.uuid4()),
                correlation_id=uuid.uuid7(),
            ),
        )


async def test_a_refusal_from_redis_is_redis_answering_and_a_lost_connection_is_an_outage(
    database: AsyncConnectionPool, broker: Any, namespace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """S5-S2B-2.5 and 3.4: noted by the publisher where the append returns or raises."""
    from relay.persistence.outbox import OutboxPublisher
    from relay.processes import publish

    await projects(database, "a")
    await pending_message(database)
    ledger = TransportLedger(Outages(database), lambda _: None)
    answers: list[BaseException | None] = [
        redis_errors.ConnectionError("Connection refused"),
        redis_errors.ResponseError("WRONGTYPE Operation against a key"),
        None,
    ]
    publisher = OutboxPublisher(
        database, Answering(broker, namespace, answers), observed=ledger.observed
    )

    await publish(publisher, ledger)
    assert len(await outage_ids(database)) == 1  # lost: an outage begins
    await publish(publisher, ledger)
    assert "Redis refused a publication" in capsys.readouterr().err
    await ledger.record()
    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",  # it answered, refusing: it can be reached
    ]
    await publish(publisher, ledger)
    assert await database_published(database) == 1


async def database_published(database: AsyncConnectionPool) -> int:
    async with database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT count(*) AS n FROM outbox WHERE published_at IS NOT NULL"
            )
        ).fetchone()
    assert row is not None
    return int(row["n"])


async def test_one_consumer_records_what_two_observers_noted(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-3.1: the marker's onset is being written when a publisher notes Redis back
    and records. One onset, one restoration, and both callers finish."""
    await projects(database, "a")

    class Slow(Outages):
        async def unreachable(self, why: str, at: float | None = None) -> None:
            await asyncio.sleep(0.3)
            await super().unreachable(why, at)

    ledger = TransportLedger(Slow(database), lambda _: None)

    async def publisher_sees_it_back() -> None:
        await asyncio.sleep(0.1)
        ledger.observed(None)
        await ledger.record()

    await asyncio.gather(ledger.observe("down"), publisher_sees_it_back())

    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",
    ]


async def test_an_outage_begins_when_it_was_seen_and_touches_the_projects_there_were_then(
    database: AsyncConnectionPool,
) -> None:
    """S5-S2B-3.5: its onset could not be written at first, and a project registered
    meanwhile. That project was not there when it began, and is told nothing of it."""
    await projects(database, "a")
    await asyncio.sleep(0.05)
    seen_at = float((await column(database, "SELECT extract(epoch FROM clock_timestamp())"))[0])
    await asyncio.sleep(0.05)
    ledger = TransportLedger(
        FailingOnce(database, {"unreachable"}), lambda _: None, clock=lambda: seen_at
    )
    await ledger.observe("down")
    await projects(database, "late")

    await ledger.record()

    assert await told(database, "late") == []
    assert len(await told(database, "a")) == 1
    [began] = await column(database, "SELECT extract(epoch FROM began_at) FROM transport_outages")
    assert abs(float(began) - seen_at) < 1


async def column(database: AsyncConnectionPool, query: str) -> list[Any]:
    async with database.connection() as connection:
        rows = await (await connection.execute(query)).fetchall()  # type: ignore[arg-type]
    return [next(iter(row.values())) for row in rows]


async def test_a_new_control_plane_tells_what_its_predecessor_left_owed(
    database: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The predecessor recorded an outage and its end, and stopped before telling the
    projects. Its successor sees Redis reached, which is no change to record, and tells
    what is owed all the same."""
    await projects(database, "a")
    tell = Outages.tell

    async def stopped_before_telling(self: Outages) -> None:
        return None

    monkeypatch.setattr(Outages, "tell", stopped_before_telling)
    predecessor = Outages(database)
    await predecessor.unreachable("down")
    await predecessor.reached()
    monkeypatch.setattr(Outages, "tell", tell)
    assert await told(database, "a") == []

    await TransportLedger(Outages(database), lambda _: None).observe(None)

    assert [kind for kind, _ in await told(database, "a")] == [
        "transport.unreachable",
        "transport.restored",
    ]
