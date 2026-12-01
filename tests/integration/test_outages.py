"""Slice 5, step 2b: an outage of the control plane's Redis is on the ledger once, for
the projects it touched, whichever control plane sees it begin and end."""

from __future__ import annotations

from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import outages as outages_module
from relay.application.outages import Outages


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


async def test_a_failure_to_record_an_outage_is_said_and_stops_nothing(
    database: AsyncConnectionPool, capsys: pytest.CaptureFixture[str]
) -> None:
    """S5-S2B-1.8: the control plane's loop goes on, and the next turn tries again."""
    from relay.processes import note_transport

    class Failing(Outages):
        async def unreachable(self, why: str) -> None:
            raise ConnectionError("the database went away")

    said: dict[str, str] = {}
    await note_transport(Failing(database), "down", said)
    await note_transport(Failing(database), "down", said)

    assert capsys.readouterr().err.count("could not be put on the ledger yet") == 1
    await projects(database, "a")
    await note_transport(Outages(database), "down", said)
    assert said == {}
    assert [kind for kind, _ in await told(database, "a")] == ["transport.unreachable"]
