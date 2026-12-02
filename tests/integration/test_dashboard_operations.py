"""Slice 7, step 3: operations. The record is whole whatever becomes of Redis; Redis is
looked at and never changed; and every command the page gives is of its own project."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import redis.asyncio as redis

from relay.application import budgets
from relay.application.budgets import Limits
from relay.application.closure import lock_gate
from relay.cli.selection import select_project
from relay.dashboard import access, operations
from relay.dashboard.app import create
from tests.integration.test_dashboard import local
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    Calling,
    calling,
)
from tests.integration.trunk_world import PROJECT


async def recorded(calling: Calling) -> dict[str, Any]:  # noqa: F811
    async with calling.world.database.connection() as connection:
        return await operations.record(connection, PROJECT)


def browser(calling: Calling, broker: Any) -> httpx.AsyncClient:  # noqa: F811
    serving = access.settle(
        bind=None, port=8787, public_origin=None, token=None, require_token=False
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            create(calling.world.database, PROJECT, serving, broker=broker),
            client=("127.0.0.1", 50000),
        ),
        base_url="http://127.0.0.1:8787",
    )


async def test_the_record_says_who_works_what_is_owed_and_what_waits_with_its_command(
    calling: Calling,  # noqa: F811
    tmp_path: Path,
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "feature", "F1", Limits(1), "product-owner")
        await budgets.set_limits(connection, PROJECT, "feature", "F1", Limits(0), "product-owner")

    facts = await recorded(calling)

    [alive] = facts["workers"]
    assert (alive["worker"], alive["role"], alive["alive"]) == (
        str(worker.worker_id),
        "builder",
        True,
    )
    assert "builder" not in facts["roles_with_no_worker"] and "qa" in facts["roles_with_no_worker"]
    [flying] = facts["calls_in_flight"]
    assert (flying["call"], flying["role"]) == (str(invocation), "builder")
    assert [each["work"] for each in facts["owed"]] == ["build"]
    [budget] = facts["budgets"]
    assert budget["exhausted"] and budget["scope_id"] == "F1"
    # What waits is given with what can be done, each command naming its project and
    # the item's whole identity (S7-2.9).
    [waiting] = facts["waiting_for_you"]
    assert waiting["kind"] == "budget_used_up"
    assert waiting["commands"] == [
        f"relay budget raise {waiting['item']} --calls N --project {PROJECT}",
        f"relay show {waiting['item']} --project {PROJECT}",
    ]
    # Run from another project's checkout, a command that names its project is of the
    # project it names: nothing of where it is run is asked.
    assert (
        await select_project(calling.world.database, PROJECT, {"RELAY_PROJECT": "other"}, tmp_path)
        == PROJECT
    )

    async with local(calling.world.database) as without_redis:
        page = await without_redis.get("/operations")
    assert page.status_code == 200 and waiting["commands"][0] in page.text
    assert (
        "Transport health is unknown" in page.text
        and "is from the record and is whole" in page.text
    )
    assert str(worker.worker_id) in page.text and "used up (calls)" in page.text


async def test_the_queues_are_observed_and_nothing_in_redis_is_made_or_read(
    calling: Calling,  # noqa: F811
    broker: redis.Redis,
    namespace: str,
) -> None:
    """S7-1.9, S7-2.8: a fresh installation; a stream with no group yet; an entry
    acknowledged and still retained; a stale marker."""
    facts = await recorded(calling)
    installation, term = facts["installation"], facts["term"]

    async def keys() -> set[str]:
        return {key async for key in broker.scan_iter(f"{installation}:*")}

    # Nothing of the control plane's in it: its health is not known, and it is not touched.
    before = await keys()
    unmarked = await operations.transport(broker, installation, term, PROJECT)
    assert unmarked["known"] is False and "no mark" in unmarked["why"]
    assert await keys() == before

    await broker.set(f"{installation}:control", str(term))
    marked = await keys()
    fresh = await operations.transport(broker, installation, term, PROJECT)
    assert fresh["known"] is True and {each["there"] for each in fresh["streams"]} == {False}
    assert await keys() == marked  # no stream and no group was made by looking

    # A stream nobody has read: entries retained, and no group to count for.
    stream = f"{installation}:relay:{PROJECT}:cmd:builder"
    first = await broker.xadd(stream, {"n": "1"})
    await broker.xadd(stream, {"n": "2"})
    [unread] = [
        each
        for each in (await operations.transport(broker, installation, term, PROJECT))["streams"]
        if each["role"] == "builder"
    ]
    assert (unread["retained"], unread["has_a_group"], unread["unacknowledged"]) == (2, False, None)
    assert await broker.xinfo_groups(stream) == []  # looking made none

    # Read by a worker, one acknowledged: it is still retained, and one is unacknowledged.
    await broker.xgroup_create(stream, "builder", id="0")
    await broker.xreadgroup("builder", "w-1", {stream: ">"}, count=2)
    await broker.xack(stream, "builder", first)
    [read] = [
        each
        for each in (await operations.transport(broker, installation, term, PROJECT))["streams"]
        if each["role"] == "builder"
    ]
    assert (read["retained"], read["has_a_group"], read["unacknowledged"]) == (2, True, 1)
    assert read["undelivered"] in (0, None)
    async with browser(calling, broker) as reading:
        page = await reading.get("/operations")
    assert "Transport, not record" in page.text and "Transport health is unknown" not in page.text

    # Marked by an earlier term's control plane: not the Redis Relay uses now.
    stale = await operations.transport(broker, installation, term + 1, PROJECT)
    assert stale["known"] is False and f"term {term}" in stale["why"]


async def test_with_redis_away_the_record_is_whole_and_transport_is_unknown(
    calling: Calling,  # noqa: F811
) -> None:
    await calling.admitted(await calling.worker())
    away = redis.from_url("redis://127.0.0.1:1", decode_responses=True)
    try:
        async with browser(calling, away) as reading:
            page = await reading.get("/operations")
        unknown = await operations.transport(away, "any", 0, PROJECT)
    finally:
        await away.aclose()

    assert page.status_code == 200 and "Transport health is unknown" in page.text
    assert "Calls in flight" in page.text and "builder" in page.text
    assert unknown["known"] is False and unknown["streams"] == []
