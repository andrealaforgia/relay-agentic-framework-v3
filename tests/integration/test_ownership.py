"""Slice 5, step 3: who may take an effect, and scenarios 10 and 11 by name.

Ownership of work is a grant held by a worker whose PostgreSQL session holds its lock.
Authority ends with that session. What a worker that has lost it still has in its hands
is kept, and never acted on by that worker."""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import DATABASE_URL
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    Calling,
    calling,
    said,
)
from tests.integration.test_review_task import NOTHING_FOUND, Reviewer
from tests.integration.test_worker_stream import Served, served  # noqa: F401
from tests.integration.trunk_world import PROJECT


async def test_a_worker_that_lost_its_lock_takes_no_effect_and_recovery_applies_the_result(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-2.9: the lock session has ended, the call is still on record as in flight, and
    the provider's reply reaches the old worker. It records the result, with its usage,
    and starts no effect. The pass applies it once: one call, one effect each."""
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await worker.stop()  # its lock is gone; recovery has not yet seen that

    assert await calling.invocations.record(invocation, said(), retained=KEPT) == "returned"
    assert await calling.invocations.apply(invocation, worker) == "lost"
    assert calling.applying.ran == []

    await calling.invocations.recover(PROJECT)

    assert await calling.states() == ["applied"]
    assert calling.applying.ran == ["first:1", "second:1"]
    assert await calling.world.column("SELECT usage IS NOT NULL FROM invocations") == [True]


async def test_scenario_10_a_stale_result_from_a_lost_worker_is_kept_and_applied_to_nothing(
    calling: Calling,  # noqa: F811
) -> None:
    """Scenario 10, stale: the worker is gone, its call is parked as uncertain, a person
    allows one more call and it is admitted. Then the lost worker's result arrives. It
    is kept as evidence, overtaken, and has no effect."""
    lost_worker = await calling.worker()
    lost = await calling.admitted(lost_worker)
    await lost_worker.stop()
    await calling.invocations.recover(PROJECT)
    [parked] = await calling.invocations.parked(PROJECT)
    assert parked.invocation_id == lost
    await calling.invocations.decide(calling.person(lost, "retry"))
    successor_worker = await calling.worker()
    successor = await calling.admitted(successor_worker)

    assert await calling.invocations.record(lost, said(), retained=KEPT) == "overtaken"

    assert calling.applying.ran == []
    await calling.invocations.record(successor, said(), retained=KEPT)
    assert await calling.invocations.apply(successor, successor_worker) == "applied"
    assert await calling.states() == ["overtaken", "applied"]
    assert calling.applying.ran == ["first:1", "second:1"]  # one effect each, the successor's


async def test_scenario_10_a_result_that_arrives_before_any_successor_is_adopted_once(
    calling: Calling,  # noqa: F811
) -> None:
    """Scenario 10, adopted: the same, but the lost worker's result arrives before any
    successor call is admitted. The work has been claimed again; the result is adopted
    under that grant and applied once, and no further call is made. This holds for work
    whose reply is all there is; a review bound to its checkout is done again instead
    (S5-3.8, `test_a_review_adopted_under_another_grant_is_done_again_from_its_announcement`)."""
    lost_worker = await calling.worker()
    lost = await calling.admitted(lost_worker)
    await lost_worker.stop()
    await calling.invocations.recover(PROJECT)
    await calling.invocations.decide(calling.person(lost, "retry"))
    holder = await calling.worker()
    _, fresh_grant = await calling.claimed(holder)

    assert await calling.invocations.record(lost, said(), retained=KEPT) == "returned"

    [under] = await calling.world.column("SELECT applied_under FROM invocations")
    assert under == fresh_grant
    assert await calling.invocations.apply(lost, holder) == "applied"
    assert await calling.states() == ["applied"]  # one call in all
    assert calling.applying.ran == ["first:1", "second:1"]


async def test_scenario_11_a_command_delivered_again_after_its_effect_completes_nothing_twice(
    served: Served,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scenario 11, through a worker and a stand-in provider: the call's result and its
    effect are committed, and the acknowledgement is lost. Another worker reclaims the
    same Redis entry. One launch, one effect, one completion; the ledger has the reclaim,
    and the durable result is what stops the second."""
    provider = Reviewer(NOTHING_FOUND)
    first = await served.worker("qa", provider)
    acknowledge = served.streams.acknowledge

    async def lost(*_: Any) -> None:
        raise ConnectionError("the acknowledgement was lost")

    monkeypatch.setattr(served.streams, "acknowledge", lost)
    with pytest.raises(ConnectionError):
        await first.serve_once(served.streams, PROJECT)
    monkeypatch.setattr(served.streams, "acknowledge", acknowledge)
    assert (await served.owed("qa"))["state"] == "done"

    again = Reviewer()
    second = await served.worker("qa", again)
    [left] = await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert left.startswith(("refused", "finished"))
    assert len(provider.asked) == 1 and again.asked == []
    assert await served.world.column("SELECT state FROM invocations") == ["applied"]
    assert await served.world.column(
        "SELECT count(*) FROM events WHERE event_type = 'delivery.reclaimed'"
    ) == [1]
    # One completion: each effect of the one call done on its first try.
    effects = await served.world.column("SELECT state || ':' || try FROM invocation_effects")
    assert effects and all(each == "done:1" for each in effects)
    assert (await served.owed("qa"))["state"] == "done"


async def test_a_view_derived_from_the_ledger_is_the_same_read_again_and_writes_nothing(
    calling: Calling,  # noqa: F811
    namespace: str,
) -> None:
    """D-21: no stored projection is rebuilt by replaying events, and what is derived
    from the ledger is read, not replayed. The pause a feature is closed by is found from
    its events: after a pause, a resume and a pause again, it is the second pause, read
    twice and from a fresh pool, and reading it leaves every table as it was."""
    from relay.application.stories import closure_in
    from relay.persistence.database import open_pool

    await calling.world.close("pause", reason="first")
    await calling.world.close("resume")
    await calling.world.close("pause", reason="second")

    async def counts(connection: Any) -> list[Any]:
        return [
            (await (await connection.execute(f"SELECT count(*) AS n FROM {table}")).fetchone())["n"]
            for table in ("events", "outbox", "invocations", "assignments", "gates", "features")
        ]

    async with calling.world.database.connection() as connection:
        before = await counts(connection)
        first = await closure_in(connection, PROJECT, "F1")
    async with (
        open_pool(DATABASE_URL, schema=namespace) as restarted,
        restarted.connection() as connection,
    ):
        second = await closure_in(connection, PROJECT, "F1")
        after = await counts(connection)

    pauses = await calling.world.column(
        "SELECT sequence FROM events WHERE event_type = 'feature.paused' ORDER BY sequence"
    )
    assert first == second == pauses[1] and len(pauses) == 2
    assert before == after


async def test_a_worker_records_what_is_in_force_for_noticing_it_lost(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-2.8: read by the worker from the connection its lock is on, and shown by doctor
    for each live worker."""
    from relay.application.workers import DETECTION
    from relay.cli import doctor

    worker = await calling.worker()

    [seen] = await calling.world.column(
        f"SELECT detection FROM workers WHERE worker_id = '{worker.worker_id}'"
    )
    # Over TCP to this server, the target asked for is what is in force.
    assert seen == DETECTION
    [found] = await doctor._detection(calling.world.database)
    assert found.ok and "is noticed" in found.what
    assert "probed after 15s idle, every 5s" in found.saw and "30000ms" in found.saw
    await worker.stop()
    assert await doctor._detection(calling.world.database) == []
