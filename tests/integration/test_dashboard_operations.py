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


async def budgets_raised(calling: Calling) -> None:  # noqa: F811
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "feature", "F1", Limits(9), "product-owner")
    async with calling.world.database.connection() as connection:
        await connection.execute("DELETE FROM budgets WHERE scope = 'project'")


async def budgets_lowered(calling: Calling) -> dict[str, Any]:  # noqa: F811
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "feature", "F1", Limits(0), "product-owner")
    return await recorded(calling)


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
    # The feature itself can be paused or cancelled, whatever waits (S7-S3-1.6); and a
    # session's turn still being answered is a call in flight (S7-S3-1.7).
    [feature] = facts["features"]
    assert feature["commands"] == [
        f'relay pause F1 --reason "..." --project {PROJECT}',
        f'relay cancel F1 --reason "..." --project {PROJECT}',
    ]
    from relay.application import conversations

    await budgets_raised(calling)
    talk = await conversations.open_conversation(calling.world.database, PROJECT)
    await conversations.begin_turn(calling.world.database, talk, "hello", "claude-haiku-5-5")
    assert sorted(each["role"] for each in (await recorded(calling))["calls_in_flight"]) == [
        "builder",
        "interpreter",
    ]
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE conversation_turns SET gives_up_at = clock_timestamp()")
    assert [each["role"] for each in (await recorded(calling))["calls_in_flight"]] == ["builder"]
    facts = await budgets_lowered(calling)
    [waiting] = facts["waiting_for_you"]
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


def test_each_thing_that_can_be_done_has_the_command_the_command_line_takes() -> None:
    """S7-S3-1.1, S7-S3-1.2: by the inbox's own names for its actions, for every kind of
    item; a refused push is retried with a reason and a parked call with none; and a
    budget is raised by each limit it reached."""
    from relay.application.inbox import ACTIONS

    for kind, actions in ACTIONS.items():
        commands = operations.commands_for("P", "item-1", kind, actions, ("cost", "tokens"))
        assert len(commands) == len(actions) + 1, kind
        assert all("--project P" in each and "item-1" in each for each in commands), kind
        assert not [each for each in commands if each.startswith("(")], kind  # none unknown
    of = operations.commands_for
    assert of("P", "i", "parked_call", ACTIONS["parked_call"])[:2] == [
        "relay retry i --project P",
        "relay set-aside i --project P",
    ]
    assert of("P", "i", "refused_push", ("retry",))[0] == 'relay retry i --reason "..." --project P'
    assert of("P", "i", "gate", ("approve", "request-changes", "reject"))[1:3] == [
        'relay request-changes i --reason "..." --project P',
        'relay reject i --reason "..." --project P',
    ]
    assert of("P", "i", "budget_used_up", ("raise",), ("cost", "tokens"))[0] == (
        "relay budget raise i --cost X --tokens N --project P"
    )
    assert of("P", "i", "new_kind", ("unheard-of",))[0].startswith("(unheard-of: see `relay show i")
    # A review with no call left is allowed more first, and then retried (S7-S3-2.5).
    assert of("P", "i", "counterpart_needed", ("retry", "waive"), (), "F1") == [
        "relay extend F1 N --project P",
        "relay retry i --project P",
        "relay waive i --project P",
        "relay show i --project P",
    ]


async def test_owed_work_is_said_in_relays_words_whatever_stops_it_or_holds_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S7-S3-2.1, S7-S3-2.2, S7-S3-2.3, S7-S3-2.6."""
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER

    marker = "session 11111111-1111-7111-8111-111111111111 said slow down"
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE assignments SET not_before = clock_timestamp() + interval '1 hour', "
            "waiting_because = %s",
            (marker,),
        )
    [waiting] = (await recorded(calling))["owed"]
    assert waiting["state"].startswith("waiting until ") and "gave nothing" in waiting["state"]
    async with local(calling.world.database) as reading:
        page = (await reading.get("/operations")).text
    # When, and never what a provider said of it; and no command without its project.
    assert "11111111-1111-7111-8111-111111111111" not in page and "slow down" not in page
    assert "relay inbox`" not in page and "relay budget show`" not in page

    # Paused, and unclaimed: it is stopped, not waiting for a worker.
    await calling.world.features.close(
        PROJECT, HumanAction(PRODUCT_OWNER, "p-1", "F1", "pause", {"reason": "wait"})
    )
    facts = await recorded(calling)
    assert [each["state"] for each in facts["owed"]] == ["stopped: paused"]
    [feature] = facts["features"]
    assert feature["commands"][0] == f"relay resume F1 --project {PROJECT}"
    await calling.world.features.close(
        PROJECT, HumanAction(PRODUCT_OWNER, "p-2", "F1", "resume", {})
    )
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE assignments SET not_before = NULL")

    # Held by a worker that has gone, before recovery: said as that, on the work and
    # on its call.
    worker = await calling.worker()
    await calling.admitted(worker)
    await worker.stop()
    facts = await recorded(calling)
    [held] = facts["owed"]
    assert held["state"] == (
        "taken up by a worker whose lock has since gone: its call may still answer"
    )
    assert held["held_by"] == str(worker.worker_id)
    [flying] = facts["calls_in_flight"]
    assert flying["worker_gone"] is True
    # Recovery then finds it: the call's end is not known, and the person is asked. The
    # page promised nothing else (S7-S3-3.2).
    await calling.invocations.recover(PROJECT)
    after = await recorded(calling)
    assert [each["kind"] for each in after["waiting_for_you"]] == ["parked_call"]
    assert [each["state"] for each in after["owed"]] == ["stopped, waiting for you"]


async def test_redis_looked_at_while_the_control_plane_changed_is_not_said_to_be_known(
    calling: Calling,  # noqa: F811
    broker: redis.Redis,
) -> None:
    """S7-S3-3.5: the term moves on between the record and the look at Redis."""
    facts = await recorded(calling)
    await broker.set(f"{facts['installation']}:control", str(facts["term"]))

    class Changing:
        """A Redis that is the old control plane's by the time it has been asked."""

        def __getattr__(self, name: str) -> Any:
            return getattr(broker, name)

        async def get(self, key: str) -> Any:
            said = await broker.get(key)
            async with calling.world.database.connection() as connection:
                await connection.execute("UPDATE installation SET term = term + 1")
            return said

    async with browser(calling, Changing()) as reading:
        page = await reading.get("/operations")

    assert page.status_code == 200 and "Transport health is unknown" in page.text
    assert "the control plane changed while Redis was being looked at" in page.text


def test_an_expected_output_is_shown_whole_from_its_first_character() -> None:
    """S7-S3-3.3: parsed as a browser parses it, the text is the contract's."""
    from html.parser import HTMLParser

    from jinja2 import Environment, FileSystemLoader

    from relay.dashboard.app import HERE

    expected = "\n" + "x" * 205 + "\n  tail<&>"
    item = {
        "about": "the final check of F1 failed", "kind": "final_check", "since": "now",
        "commands": [], "in_this_order": False, "item": "i",
        "checks": [{"check": "c", "execution": "e-1", "satisfied": False, "exit_code": 1,
                    "why_the_run_does_not_count": None, "expected_exit_code": 0,
                    "expected_output": expected}],
    }  # fmt: skip
    environment = Environment(loader=FileSystemLoader(str(HERE / "templates")), autoescape=True)
    page = environment.get_template("operations.html").render(
        project="P", asks_for_token=False,
        operating={"waiting_for_you": [item], "features": [], "roles_with_no_worker": [],
                   "workers": [], "owed": [], "calls_in_flight": [], "budgets": [], "policies": [],
                   "unpublished": 0, "dead_letters": 0},
        queues={"known": False, "why": "not asked", "streams": []},
    )  # fmt: skip

    class Pre(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.inside, self.text = False, ""

        def handle_starttag(self, tag: str, attrs: Any) -> None:
            self.inside = self.inside or tag == "span"

        def handle_endtag(self, tag: str) -> None:
            if tag == "span":
                self.inside = False

        def handle_data(self, data: str) -> None:
            if self.inside:
                self.text += data

    parsed = Pre()
    parsed.feed(page[page.index("<pre><span>") :].split("</pre>")[0] + "</pre>")
    assert parsed.text == expected and "e-1" in page
