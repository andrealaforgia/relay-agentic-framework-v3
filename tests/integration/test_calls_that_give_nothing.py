"""Slice 5, step 2a: calls that give nothing. A call the provider refused for its rate
limit or its load is throttled; one that could not be launched never started. Neither
got anything or, as far as is known, cost anything, so neither is one of the three calls
after which a person is asked. They have a limit of their own, eight in a row, and the
work waits between them on the database's clock. A person's retry buys exactly one call."""

from __future__ import annotations

from typing import Any

import pytest
import redis.asyncio as redis

from relay.application.assignments import announce_again
from relay.application.invocations import (
    CALLS_THAT_GIVE_NOTHING,
    STOPPED_BEFORE_THE_CALL,
    Invocations,
)
from relay.cli import reading
from relay.domain.story import ActionRefused
from relay.persistence.outbox import OutboxPublisher
from relay.providers.claude import Outcome, ProviderResult
from relay.providers.stream import Terminal, read_stream
from relay.transport.streams import Streams
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    NOT_STARTED,
    RECORDED,
    Calling,
    calling,
    said,
)
from tests.integration.trunk_world import PROJECT


def throttled() -> ProviderResult:
    """What the adapter makes of a run refused for the rate limit: its terminal event,
    with what it used, kept."""
    [terminal] = [
        each
        for each in read_stream((RECORDED / "throttled.jsonl").read_text().splitlines())
        if isinstance(each, Terminal)
    ]
    return ProviderResult(Outcome.THROTTLED, terminal)


async def waiting(on: Calling) -> dict[str, Any]:
    async with on.world.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT a.state, a.parked, a.not_before, a.waiting_because, "
                "extract(epoch FROM a.not_before - (SELECT max(ended_at) FROM invocations)) "
                "AS waits FROM assignments a WHERE a.kind = 'build'"
            )
        ).fetchone()
    assert row is not None
    return dict(row)


async def elapse(on: Calling) -> None:
    """The wait is over."""
    async with on.world.database.connection() as connection:
        await connection.execute(
            "UPDATE assignments SET not_before = clock_timestamp() - interval '1 second' "
            "WHERE not_before IS NOT NULL"
        )


async def test_a_throttled_call_is_not_one_of_the_three_and_the_work_waits(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)

    assert await calling.invocations.record(invocation, throttled()) == "throttled"

    now = await waiting(calling)
    assert now["state"] == "wanted" and now["parked"] is None  # its grant is given back
    assert 29 <= now["waits"] <= 31
    assert now["waiting_because"].startswith("throttled: API Error: Request rejected (429)")
    assert await calling.world.column("SELECT usage IS NOT NULL FROM invocations") == [True]
    assert await calling.world.column(
        "SELECT event_type FROM events WHERE event_type LIKE 'invocation.%' ORDER BY sequence"
    ) == [
        "invocation.intended",
        "invocation.throttled",
    ]


async def test_work_that_waits_is_neither_claimed_nor_admitted_before_its_time(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, throttled())

    with pytest.raises(ActionRefused, match="this work waits until .*: throttled"):
        await calling.claimed(worker)
    await elapse(calling)
    assignment, grant = await calling.claimed(worker)
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE assignments SET not_before = clock_timestamp() + interval '1 hour', "
            "waiting_because = 'throttled: again' WHERE kind = 'build'"
        )
    # A retry inside a grant waits as a claim does.
    admission = await calling.invocations.admit(worker, assignment, grant, await calling.prepared())
    assert admission.outcome == "refused"
    assert admission.reason is not None and "waits until" in admission.reason


async def test_work_that_waits_is_neither_announced_nor_published_before_its_time(
    calling: Calling,  # noqa: F811
    broker: redis.Redis,
    namespace: str,
) -> None:
    """S5-2.5 and S5-3.4: a command made pending before the wait began is held all the
    same, and goes out when the time comes."""
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, throttled())
    publisher = OutboxPublisher(calling.world.database, Streams(broker, prefix=namespace))
    await publisher.publish_pending()
    [command] = await calling.world.column(
        "SELECT command_message_id FROM assignments WHERE kind = 'build'"
    )

    async def pending() -> list[object]:
        return await calling.world.column(
            f"SELECT published_at IS NULL FROM outbox WHERE message_id = '{command}'"
        )

    assert await pending() == [True]  # held back, pending still
    async with calling.world.database.connection() as connection:
        assert await announce_again(connection, PROJECT) == 0
    await elapse(calling)
    await publisher.publish_pending()
    assert await pending() == [False]
    async with calling.world.database.connection() as connection:
        assert await announce_again(connection, PROJECT) == 1


async def test_calls_that_give_nothing_wait_longer_each_time_and_eight_ask_a_person(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-1.6: throttled and never launched, mixed in any order."""
    worker = await calling.worker()
    waited = []
    for each in range(CALLS_THAT_GIVE_NOTHING):
        await elapse(calling)
        invocation = await calling.admitted(worker)
        await calling.invocations.record(invocation, throttled() if each % 2 else NOT_STARTED)
        waited.append(round((await waiting(calling))["waits"] or 0, -1))

    assert waited[:6] == [30, 60, 120, 240, 480, 900]  # at most fifteen minutes
    now = await waiting(calling)
    assert now["parked"] == "8 calls in a row gave nothing: throttled: " + (
        "API Error: Request rejected (429) · rate limit exceeded"
    )
    assert [item.invocation_id for item in await calling.invocations.parked(PROJECT)] == [
        invocation
    ]


async def test_a_call_its_worker_was_stopped_before_says_nothing_of_the_provider(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    for _ in range(2):
        invocation = await calling.admitted(worker)
        stopped = ProviderResult(Outcome.NOT_STARTED, reason=STOPPED_BEFORE_THE_CALL)
        await calling.invocations.record(invocation, stopped)

    assert (await waiting(calling))["not_before"] is None


async def test_a_call_that_returns_ends_the_wait(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), throttled())
    await elapse(calling)

    await calling.invocations.record(await calling.admitted(worker), said(), retained=KEPT)

    now = await waiting(calling)
    assert now["not_before"] is None and now["waiting_because"] is None


async def parked_after_eight(on: Calling) -> Any:
    worker = await on.worker()
    for _ in range(CALLS_THAT_GIVE_NOTHING):
        await elapse(on)
        invocation = await on.admitted(worker)
        await on.invocations.record(invocation, throttled())
    return worker, invocation


async def test_a_persons_retry_buys_exactly_one_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-2.4: the count is not cleared by a retry. The one call it allowed throttles,
    and the work is parked again at once; the same request made again buys nothing."""
    worker, parked = await parked_after_eight(calling)
    retry = calling.person(parked, "retry")
    assert (await calling.invocations.decide(retry)).outcome == "retry_authorised"
    await calling.invocations.decide(retry)  # the same request, again
    await elapse(calling)

    again = await calling.admitted(worker)
    await calling.invocations.record(again, throttled())

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    assert len(await calling.states()) == CALLS_THAT_GIVE_NOTHING + 1
    await elapse(calling)
    with pytest.raises(ActionRefused, match="parked"):
        await calling.claimed(worker)


async def test_a_retry_whose_reply_is_refused_when_applied_is_parked_again(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-3.3: the one call a person allowed returns a reply that satisfies its schema,
    Relay restarts before applying it, and the service refuses it then. The authority
    is spent with it: no further call is made, and the person is asked again."""
    worker, parked = await parked_after_eight(calling)
    await calling.invocations.decide(calling.person(parked, "retry"))
    await elapse(calling)
    again = await calling.admitted(worker)
    assert await calling.invocations.record(again, said(), retained=KEPT) == "returned"
    restarted = Invocations(calling.world.database, calling.applying.effects_for)
    calling.applying.settling_refused.append("the contract names no observation")

    try:
        assert await restarted.apply(again, worker) == "rejected"
    finally:
        await restarted.close()

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    assert len(await calling.states()) == CALLS_THAT_GIVE_NOTHING + 1
    with pytest.raises(ActionRefused, match="parked"):
        await calling.claimed(worker)


async def test_a_late_failure_of_an_overtaken_call_changes_nothing_of_its_successors(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-1.6: the first call's end was not known, a person allowed another, and that
    one has been recorded. The first one's throttled result arrives late."""
    first = await calling.worker()
    lost = await calling.admitted(first)
    await first.stop()
    await calling.invocations.recover(PROJECT)
    await calling.invocations.decide(calling.person(lost, "retry"))
    second = await calling.worker()
    successor = await calling.admitted(second)
    await calling.invocations.record(successor, throttled())
    before = await waiting(calling)

    assert await calling.invocations.record(lost, throttled()) == "overtaken"

    after = await waiting(calling)
    assert (after["parked"], after["not_before"]) == (before["parked"], before["not_before"])


async def test_status_says_how_long_work_waits_and_why(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-2.5: shown, with the provider's words made safe for a terminal."""
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), throttled())

    facts = await reading.status(calling.world.database, PROJECT)

    [build] = [each for each in facts["owed"] if each["work"] == "build"]
    assert build["state"].startswith("waiting until ")
    assert build["state"].endswith(
        "before it is tried again: throttled: API Error: Request rejected (429) · rate limit "
        "exceeded"
    )


async def test_throttled_calls_are_not_among_the_three_after_which_a_person_is_asked(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    for _ in range(3):
        await elapse(calling)
        await calling.invocations.record(await calling.admitted(worker), throttled())
    errored = said("budget_exhausted.jsonl")
    for _ in range(2):
        await elapse(calling)
        await calling.invocations.record(await calling.admitted(worker), errored)

    assert (await waiting(calling))["parked"] is None  # two calls, not five
    await elapse(calling)
    await calling.invocations.record(await calling.admitted(worker), errored)
    assert (await waiting(calling))["parked"] == "3 calls gave nothing that could be used"
