"""Slice 5, step 2a: calls that give nothing. A call the provider refused for its rate
limit or its load is throttled; one that could not be launched never started. Neither
got anything or, as far as is known, cost anything, so neither is one of the three calls
after which a person is asked. They have a limit of their own, eight in a row, and the
work waits between them on the database's clock. A person's retry buys exactly one call."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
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

MIGRATIONS = Path(__file__).parents[2] / "src" / "relay" / "persistence" / "migrations"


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


async def retried(on: Calling) -> Any:
    """Eight throttles, a park, and a person's retry: the work is the retry's to make."""
    worker, parked = await parked_after_eight(on)
    await on.invocations.decide(on.person(parked, "retry"))
    await elapse(on)
    return worker, parked


async def test_a_retry_spent_on_a_result_the_work_moved_past_is_parked_again(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.1: the one call returns a valid reply, and what it was about changes
    before it is applied. The work is not released for another call."""
    worker, _ = await retried(calling)
    again = await calling.admitted(worker)
    await calling.invocations.record(again, said(), retained=KEPT)
    await calling.world.answer(await calling.world.ask("S1"))
    await calling.world.reconfirm_everything()

    assert await calling.invocations.apply(again, worker) == "overtaken"

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    with pytest.raises(ActionRefused, match="parked"):
        await calling.claimed(worker)


async def test_a_retry_whose_worker_was_stopped_before_launching_keeps_its_one_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.1: stopped after admission and before launch, which spends nothing. The
    next admission is the retry's call still, and if it gives nothing the work is parked
    again: one launch for the retry."""
    worker, parked = await retried(calling)
    stopped = ProviderResult(Outcome.NOT_STARTED, reason=STOPPED_BEFORE_THE_CALL)
    await calling.invocations.record(await calling.admitted(worker), stopped)
    other = await calling.worker()

    again = await calling.admitted(other)
    await calling.invocations.record(again, throttled())

    [retry_of] = await calling.world.column(
        f"SELECT retry_of FROM invocations WHERE invocation_id = '{again}'"
    )
    assert retry_of == parked
    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )


async def test_a_late_throttle_of_a_call_set_aside_leaves_it_set_aside(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.2: the call's end was not known, the person set it aside, and then the
    provider's refusal arrives. It is kept, and nothing is taken up again."""
    first = await calling.worker()
    lost = await calling.admitted(first)
    await first.stop()
    await calling.invocations.recover(PROJECT)
    await calling.invocations.decide(calling.person(lost, "set_aside"))
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]

    assert await calling.invocations.record(lost, limited("rejected", float(resets))) == (
        "throttled"
    )

    now = await waiting(calling)
    assert now["parked"] is not None and now["not_before"] is None
    await elapse(calling)
    with pytest.raises(ActionRefused, match="parked"):
        await calling.claimed(await calling.worker())
    assert await calling.world.column("SELECT limits IS NOT NULL FROM invocations") == [True]


async def test_a_late_never_launched_retry_leaves_one_item_for_its_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.3: the retry's call is uncertain, and a person is asked about it; then
    it is found never to have launched. One open item for it, whatever follows."""
    worker, _ = await retried(calling)
    again = await calling.admitted(worker)
    await worker.stop()
    await calling.invocations.recover(PROJECT)

    await calling.invocations.record(again, NOT_STARTED)

    assert await calling.world.column(
        f"SELECT count(*) FROM inbox_items WHERE invocation_id = '{again}' AND state = 'open'"
    ) == [1]


async def test_a_retry_admitted_before_retry_of_was_kept_is_found_by_the_upgrade(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.4: the statement 0040 runs on calls admitted by the build before it."""
    worker, _ = await retried(calling)
    again = await calling.admitted(worker)
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE invocations SET retry_of = NULL")
        migration = (MIGRATIONS / "0040_retries_and_limits.sql").read_text()
        [backfill] = [each for each in migration.split(";") if "SET retry_of" in each]
        await connection.execute(backfill)
    await calling.invocations.record(again, said(), retained=KEPT)
    calling.applying.settling_refused.append("the contract names no observation")

    assert await calling.invocations.apply(again, worker) == "rejected"

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    assert len(await calling.states()) == CALLS_THAT_GIVE_NOTHING + 1


def limited(status: str, resets_at: float) -> ProviderResult:
    return replace(
        throttled(),
        limits=({"status": status, "rateLimitType": "five_hour", "resetsAt": resets_at},),
    )


async def test_a_refusal_whose_window_resets_later_is_waited_out_to_then(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-1.5: the provider said which window refused the run, and when it resets."""
    worker = await calling.worker()
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]

    await calling.invocations.record(
        await calling.admitted(worker), limited("rejected", float(resets))
    )

    now = await waiting(calling)
    assert 7190 <= now["waits"] <= 7210
    assert now["waiting_because"].endswith("(the provider's window resets then)")


async def test_a_window_the_provider_allowed_puts_no_wait_beyond_the_usual(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]

    await calling.invocations.record(
        await calling.admitted(worker), limited("allowed", float(resets))
    )

    assert 29 <= (await waiting(calling))["waits"] <= 31


async def test_a_park_carries_the_reset_so_a_retry_does_not_launch_into_a_shut_window(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]
    for each in range(CALLS_THAT_GIVE_NOTHING):
        await elapse(calling)
        invocation = await calling.admitted(worker)
        last = each == CALLS_THAT_GIVE_NOTHING - 1
        await calling.invocations.record(
            invocation, limited("rejected", float(resets)) if last else throttled()
        )
    await calling.invocations.decide(calling.person(invocation, "retry"))

    with pytest.raises(ActionRefused, match="waits until"):
        await calling.claimed(worker)


async def test_a_wait_that_commits_during_a_publication_comes_after_it(
    calling: Calling,  # noqa: F811
    broker: redis.Redis,
    namespace: str,
) -> None:
    """S5-S2A-1.8: the publisher has chosen the work's command and is about to append it
    when a throttle is recorded for the work. The throttle waits for the publication, so
    nothing is published after the wait has committed."""
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE outbox SET published_at = now() WHERE message_id NOT IN "
            "(SELECT command_message_id FROM assignments WHERE kind = 'build')"
        )
        await connection.execute(
            "UPDATE outbox SET published_at = NULL WHERE message_id IN "
            "(SELECT command_message_id FROM assignments WHERE kind = 'build')"
        )
    appending, go_on = asyncio.Event(), asyncio.Event()

    class Held(Streams):
        async def append(self, *arguments: Any) -> None:
            appending.set()
            await go_on.wait()
            await super().append(*arguments)

    publisher = OutboxPublisher(calling.world.database, Held(broker, prefix=namespace))
    publishing = asyncio.create_task(publisher.publish_pending())
    await appending.wait()

    recording = asyncio.create_task(calling.invocations.record(invocation, throttled()))
    await asyncio.sleep(0.5)
    assert not recording.done()  # held by the publication

    go_on.set()
    assert await publishing == 1
    assert await recording == "throttled"
    async with calling.world.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT o.published_at < (SELECT ended_at FROM invocations) AS before "
                "FROM outbox o JOIN assignments a ON a.command_message_id = o.message_id "
                "WHERE a.kind = 'build'"
            )
        ).fetchone()
    assert row is not None and row["before"]


async def test_a_late_throttle_before_the_retry_is_made_leaves_the_retry_one_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-2.1: the call's end was not known, a person allowed a retry, and before
    the retry is made the first call's throttle arrives. The retry is still to be made,
    and is still the one call."""
    first = await calling.worker()
    lost = await calling.admitted(first)
    await first.stop()
    await calling.invocations.recover(PROJECT)
    await calling.invocations.decide(calling.person(lost, "retry"))

    assert await calling.invocations.record(lost, throttled()) == "throttled"
    await elapse(calling)
    again = await calling.admitted(await calling.worker())
    await calling.invocations.record(again, throttled())

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    assert len(await calling.states()) == 2


async def test_a_retry_refused_until_a_later_reset_keeps_the_next_retry_out_until_then(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-2.2: the one call the first retry allowed is refused, its window resetting
    later. A second retry is not admitted before then."""
    worker, _ = await retried(calling)
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]
    again = await calling.admitted(worker)
    await calling.invocations.record(again, limited("rejected", float(resets)))
    await calling.invocations.decide(calling.person(again, "retry"))

    with pytest.raises(ActionRefused, match="waits until"):
        await calling.claimed(worker)
    assert 7190 <= (await waiting(calling))["waits"] <= 7210


async def test_the_upgrade_finds_a_retry_its_marker_was_cleared_on_and_one_behind_a_stop(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-2.3: on the build before, a late result cleared the marker of the call a
    person retried, and the retry's first admission was stopped before launch. The event
    the decision wrote still names the call."""
    worker, parked = await retried(calling)
    stopped = ProviderResult(Outcome.NOT_STARTED, reason=STOPPED_BEFORE_THE_CALL)
    await calling.invocations.record(await calling.admitted(worker), stopped)
    again = await calling.admitted(worker)
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE invocations SET retry_of = NULL, retry_authorised_by = NULL"
        )
        migration = (MIGRATIONS / "0040_retries_and_limits.sql").read_text()
        [backfill] = [each for each in migration.split(";") if "SET retry_of" in each]
        await connection.execute(backfill)
    [retry_of] = await calling.world.column(
        f"SELECT retry_of FROM invocations WHERE invocation_id = '{again}'"
    )
    assert retry_of == parked
    await calling.invocations.record(again, said(), retained=KEPT)
    calling.applying.settling_refused.append("the contract names no observation")

    assert await calling.invocations.apply(again, worker) == "rejected"
    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )


async def test_the_latest_window_refused_is_waited_out_wherever_the_notice_names_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-2.5: the notice's own window and the windows it names, as the recorded
    notice is shaped; a window allowed adds nothing."""
    now = float((await calling.world.column("SELECT extract(epoch FROM now())"))[0])
    notice = {
        "status": "rejected",
        "rateLimitType": "five_hour",
        "resetsAt": now + 3600,
        "unifiedWindows": {
            "five_hour": {"status": "rejected", "resetsAt": now + 3600},
            "seven_day": {"status": "rejected", "resetsAt": now + 7200},
            "monthly": {"status": "allowed", "resetsAt": now + 99_999},
        },
    }
    worker = await calling.worker()

    await calling.invocations.record(
        await calling.admitted(worker), replace(throttled(), limits=(notice,))
    )

    assert 7190 <= (await waiting(calling))["waits"] <= 7210


@pytest.mark.parametrize("resets", [10**400, 10**30, True, "soon", float("nan")])
async def test_a_reset_time_that_cannot_be_used_is_kept_and_the_usual_wait_applies(
    calling: Calling,  # noqa: F811
    resets: Any,
) -> None:
    """S5-S2A-2.7: the throttle is recorded, with its notice, whatever the notice says."""
    worker = await calling.worker()
    notice = {"status": "rejected", "resetsAt": resets}

    assert (
        await calling.invocations.record(
            await calling.admitted(worker), replace(throttled(), limits=(notice,))
        )
        == "throttled"
    )

    assert 29 <= (await waiting(calling))["waits"] <= 31
    assert await calling.world.column("SELECT limits IS NOT NULL FROM invocations") == [True]


LATER = {"status": "rejected", "rateLimitType": "seven_day"}


@pytest.mark.parametrize("later", [(), (LATER,)])
async def test_limit_notices_are_kept_whichever_report_of_the_call_comes_first(
    calling: Calling,  # noqa: F811
    later: tuple[dict[str, str], ...],
) -> None:
    """S5-S2A-2.6: recovery has found the call uncertain; the worker then hands over its
    cut-off stream, with a notice, and later the definite result arrives, with none or
    with one of its own. Nothing said is lost."""
    first = await calling.worker()
    lost = await calling.admitted(first)
    await first.stop()
    await calling.invocations.recover(PROJECT)
    notice = {"status": "allowed", "rateLimitType": "five_hour"}
    cut_off = ProviderResult(Outcome.UNCERTAIN, reason="cut off", limits=(notice,))

    assert await calling.invocations.record(lost, cut_off) == "uncertain"
    await calling.invocations.record(lost, replace(throttled(), limits=later))

    assert await calling.world.column("SELECT limits FROM invocations") == [[notice, *later]]


async def test_a_command_whose_work_is_busy_is_passed_over_and_those_behind_it_go_out(
    calling: Calling,  # noqa: F811
    broker: redis.Redis,
    namespace: str,
) -> None:
    """S5-S2A-2.8: the build's work is locked by its recorder; another command behind it
    in the outbox is published all the same, and the build's goes on a later pass."""
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE outbox SET published_at = now()")
        [first, behind] = await (
            await connection.execute(
                "SELECT o.position FROM outbox o ORDER BY (o.message_id IN (SELECT "
                "command_message_id FROM assignments WHERE kind = 'build')) DESC, o.position "
                "LIMIT 2"
            )
        ).fetchall()
        await connection.execute(
            "UPDATE outbox SET published_at = NULL WHERE position = ANY(%s)",
            ([first["position"], behind["position"]],),
        )
    publisher = OutboxPublisher(calling.world.database, Streams(broker, prefix=namespace))
    async with calling.world.database.connection() as holding, holding.transaction():
        await holding.execute("SELECT 1 FROM assignments WHERE kind = 'build' FOR UPDATE")
        assert await publisher.publish_pending() == 1

    assert await calling.world.column(
        f"SELECT published_at IS NULL FROM outbox WHERE position = {first['position']}"
    ) == [True]
    assert await publisher.publish_pending() == 1


async def uncertain_then_retried(on: Calling) -> Any:
    """A call whose end was not known, and a person's retry of it."""
    first = await on.worker()
    lost = await on.admitted(first)
    await first.stop()
    await on.invocations.recover(PROJECT)
    await on.invocations.decide(on.person(lost, "retry"))
    return lost


async def test_a_late_reply_refused_when_applied_leaves_the_retry_one_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-3.1: after the retry, the first call's reply arrives and satisfies its
    schema, and the service refuses it when it is applied. The retry is still to be
    made, and is one call."""
    lost = await uncertain_then_retried(calling)
    assert await calling.invocations.record(lost, said(), retained=KEPT) == "returned"
    calling.applying.settling_refused.append("the contract names no observation")
    other = await calling.worker()
    await calling.invocations.apply(lost, other)
    await calling.invocations.recover(PROJECT)
    await elapse(calling)

    again = await calling.admitted(await calling.worker())
    await calling.invocations.record(again, throttled())

    assert (await waiting(calling))["parked"] == (
        "the call a person allowed gave nothing that could be used"
    )
    assert len(await calling.states()) == 2


async def test_a_late_throttle_of_a_retried_retry_honours_the_newer_decision(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-3.2: the call a retry allowed became uncertain itself, the person retried
    it too, and its throttle arrives before the newer retry is made. The newer decision
    stands, with the provider's window, and its one call is made then."""
    lost = await uncertain_then_retried(calling)
    second = await calling.worker()
    retry = await calling.admitted(second)
    await second.stop()
    await calling.invocations.recover(PROJECT)
    await calling.invocations.decide(calling.person(retry, "retry"))
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]

    await calling.invocations.record(retry, limited("rejected", float(resets)))

    now = await waiting(calling)
    assert now["parked"] is None and 7190 <= now["waits"] <= 7210
    await elapse(calling)
    again = await calling.admitted(await calling.worker())
    [retry_of] = await calling.world.column(
        f"SELECT retry_of FROM invocations WHERE invocation_id = '{again}'"
    )
    assert retry_of == retry and lost != retry


async def test_a_window_reported_shut_after_another_worker_claimed_is_shut_to_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-3.3: worker B holds the work, not yet admitted a call, when A's call is
    refused with a reset. B keeps its grant, and its call is not admitted until then."""
    await uncertain_then_retried(calling)
    [lost] = await calling.world.column("SELECT invocation_id FROM invocations")
    b = await calling.worker()
    assignment, grant = await calling.claimed(b)
    resets = (await calling.world.column("SELECT extract(epoch FROM now()) + 7200"))[0]

    await calling.invocations.record(lost, limited("rejected", float(resets)))

    assert (await calling.assignment())[0] == "granted"
    admission = await calling.invocations.admit(b, assignment, grant, await calling.prepared())
    assert admission.outcome == "refused"
    assert admission.reason is not None and "waits until" in admission.reason


async def test_the_upgrade_restores_a_retry_not_yet_made_whose_marker_was_cleared(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S2A-3.5: on the build before, the late result cleared the marker, and no call
    had been admitted since. 0041 restores it from the decision's event."""
    lost = await uncertain_then_retried(calling)
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE invocations SET retry_authorised_by = NULL")
        await connection.execute((MIGRATIONS / "0041_outstanding_retries.sql").read_text())

    again = await calling.admitted(await calling.worker())

    [retry_of] = await calling.world.column(
        f"SELECT retry_of FROM invocations WHERE invocation_id = '{again}'"
    )
    assert retry_of == lost
