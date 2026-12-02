"""Slice 5, step 3: who may take an effect, and scenarios 10 and 11 by name.

Ownership of work is a grant held by a worker whose PostgreSQL session holds its lock.
Authority ends with that session. What a worker that has lost it still has in its hands
is kept, and never acted on by that worker."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from psycopg.types.json import Jsonb

from relay.domain.story import HumanAction
from tests.integration.conftest import DATABASE_URL
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    Calling,
    calling,
    said,
)
from tests.integration.test_review_task import NOTHING_FOUND, Reviewer, replying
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
    async with calling.world.database.connection() as connection, connection.transaction():
        # In a transaction that may write nothing: a derivation that wrote would fail.
        await connection.execute("SET TRANSACTION READ ONLY")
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


async def test_recovery_replaces_a_carrier_whose_own_connection_has_gone(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-1.1: the control plane lives on, and the session it carries effects under
    has lost its connection. The pass retires it and applies what is known under
    another: one call, each effect once."""
    from relay.application.workers import WorkerSession

    carrier = await WorkerSession.start(calling.world.database, "control-plane")
    await carrier.stop()  # its connection has gone; the process has not
    calling.invocations._session = carrier
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said(), retained=KEPT)
    await worker.stop()

    await calling.invocations.recover(PROJECT)

    assert calling.invocations._session is not carrier
    assert await calling.states() == ["applied"]
    assert calling.applying.ran == ["first:1", "second:1"]


async def test_a_control_plane_whose_lock_on_the_installation_is_gone_takes_no_effect(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-1.2: its carrier is alive and no successor has opened a term, so the term
    still reads as its own; but nobody holds the installation. It starts nothing. A
    control plane that takes the installation then does."""
    from relay.application import leadership
    from relay.application.workers import WorkerSession

    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said(), retained=KEPT)
    carrier = await WorkerSession.start(calling.world.database, "control-plane")
    calling.sessions.append(carrier)
    [now] = await calling.world.column("SELECT term FROM installation")
    token = leadership._TERM.set(int(now))
    try:
        assert await calling.invocations.apply(invocation, carrier) == "lost"
        # S5-S3-2.1: a successor has taken the installation's lock and not yet opened
        # its term. The lock is held, by a session that is not this term's: still lost.
        async with calling.world.database.connection() as successor:
            await successor.set_autocommit(True)
            key = leadership.lock_key(await leadership.installation_of(successor))
            await successor.execute("SELECT pg_advisory_lock(%s, 1)", (key,))
            try:
                assert await calling.invocations.apply(invocation, carrier) == "lost"
            finally:
                await successor.execute("SELECT pg_advisory_unlock(%s, 1)", (key,))
        assert calling.applying.ran == []
    finally:
        leadership._TERM.reset(token)

    leading = await leadership.Leadership.take(calling.world.database)
    try:
        assert await calling.invocations.apply(invocation, carrier) == "applied"
    finally:
        await leading.release()
        leadership._TERM.set(None)


async def test_a_try_that_was_taken_over_is_refused_where_a_service_would_act_on_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-1.3: a review's submission, and a green run, decide inside the service's own
    transaction. Asked there, the try that was taken over is refused, and the current
    one is not."""
    from relay.application.invocations import EffectRun, Overtaken, require_current_try

    one, other = await calling.worker(), await calling.worker()
    invocation = await calling.admitted(one)
    await calling.invocations.record(invocation, said(), retained=KEPT)
    calling.applying.waiting["first:1"] = asyncio.Event()
    calling.applying.waiting["first:2"] = asyncio.Event()
    first_try = asyncio.create_task(calling.invocations.apply(invocation, one))
    await calling.applying.reached.wait()
    await one.stop()
    calling.applying.reached.clear()
    second_try = asyncio.create_task(calling.invocations.apply(invocation, other))
    await calling.applying.reached.wait()
    grant = uuid.uuid7()

    async with calling.world.database.connection() as connection, connection.transaction():
        with pytest.raises(Overtaken, match="taken over"):
            await require_current_try(connection, EffectRun({}, f"{invocation}:first", 1, grant))
    async with calling.world.database.connection() as connection, connection.transaction():
        await require_current_try(connection, EffectRun({}, f"{invocation}:first", 2, grant))

    for name in ("first:1", "first:2"):
        calling.applying.waiting[name].set()
    await asyncio.gather(first_try, second_try)


async def test_doctor_holds_what_is_in_force_to_the_target_and_says_what_it_does_not_know(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-1.4: a first probe two hours away is not the target; a live worker with
    nothing on record is unknown, not passed over. The pass's interval is said apart."""
    from relay.cli import doctor

    slow, unknown = await calling.worker(), await calling.worker()
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE workers SET detection = jsonb_set(detection, '{tcp_keepalives_idle}', "
            "to_jsonb(%s::text)) WHERE worker_id = %s",
            ("7200", slow.worker_id),
        )
        await connection.execute(
            "UPDATE workers SET detection = NULL WHERE worker_id = %s", (unknown.worker_id,)
        )

    found = await doctor._detection(calling.world.database)

    assert [each.ok for each in found] == [False, False]
    said_of = " | ".join(each.saw for each in found)
    assert "tcp_keepalives_idle is 7200" in said_of and "unknown" in said_of
    assert "next pass takes its work back: every 15s by default" in said_of


async def test_a_worker_start_that_fails_leaves_no_lock_and_no_connection_checked_out(
    calling: Calling,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S3-1.5: the lock is taken, and the answer saying so never arrives."""
    import psycopg

    from relay.application.workers import WorkerSession, is_alive

    pool = calling.world.database
    before = pool.get_stats()["pool_available"]
    real = psycopg.AsyncConnection.execute

    async def answer_lost(self: Any, query: Any, *more: Any, **named: Any) -> Any:
        result = await real(self, query, *more, **named)
        if "pg_advisory_lock(" in str(query):
            raise ConnectionError("the answer was lost")
        return result

    with monkeypatch.context() as patched:
        patched.setattr(psycopg.AsyncConnection, "execute", answer_lost)
        with pytest.raises(ConnectionError):
            await WorkerSession.start(pool, "builder")

    # Nobody holds a worker's lock: the failed start's went with its connection.
    async with pool.connection() as connection:
        started = await (await connection.execute("SELECT worker_id FROM workers")).fetchall()
        assert [each for each in started if await is_alive(connection, each["worker_id"])] == []
    again = await WorkerSession.start(pool, "builder")
    calling.sessions.append(again)
    # The pool makes a connection in place of the one that broke, a moment after it is
    # given up: counted when that has had a few seconds to happen, not in the same instant.
    async with asyncio.timeout(10):
        while pool.get_stats()["pool_available"] < before - 1:
            await asyncio.sleep(0.05)


async def test_a_review_whose_try_is_taken_over_as_it_is_accepted_decides_nothing(
    served: Served,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S3-1.3, through the production review task: the try submitting the review is
    taken over while the review's own transaction is accepting it. The acceptance is
    rolled back: the stale try made no decision."""
    from relay.application.reviews import Reviews

    accept = Reviews._accept
    taken_over: list[bool] = []

    async def taken_over_meanwhile(self: Reviews, connection: Any, *more: Any) -> Any:
        if not taken_over:
            taken_over.append(True)
            # As recovery's take of the next try would leave the effect.
            async with served.world.database.connection() as other:
                await other.execute("UPDATE invocation_effects SET try = try + 1")
        return await accept(self, connection, *more)

    monkeypatch.setattr(Reviews, "_accept", taken_over_meanwhile)
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))

    left = await worker.carry_out(await served.owed("qa"))

    assert taken_over and left != "applied"
    assert (await served.owed("qa"))["state"] != "done"


async def test_a_reconfirmation_is_held_to_its_try_in_the_transaction_that_decides(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-2.2: the reconfirmation effect names its check, and each deciding
    transaction asks it before changing anything. A try that was taken over leaves the
    reconfirmation owed as it was; the current one completes it."""
    from relay.application.acting import FENCE
    from relay.application.authoring import ReconfirmTask
    from relay.application.invocations import EffectRun, Overtaken

    await calling.world.answer(await calling.world.ask("S1"))
    owed = "SELECT count(*) FROM assignments WHERE kind = 'reconfirm' AND state <> 'done'"
    [before] = await calling.world.column(owed)
    assert before

    async def taken_over(connection: Any) -> None:
        raise Overtaken("this try of the effect was taken over while it ran")

    token = FENCE.set(taken_over)
    try:
        with pytest.raises(Overtaken):
            await calling.world.reconfirm_everything()
    finally:
        FENCE.reset(token)
    assert await calling.world.column(owed) == [before]

    await calling.world.reconfirm_everything()
    assert await calling.world.column(owed) == [0]

    # And the effect is what names the check, for the try it is.
    seen: list[Any] = []

    class Probe(ReconfirmTask):
        def __init__(self) -> None:
            pass

        async def _reconfirmed(self, run: EffectRun) -> None:
            seen.append(FENCE.get())

    run = EffectRun({}, f"{uuid.uuid7()}:reconfirm", 1, uuid.uuid7())
    await Probe()._reconfirm(run)
    assert FENCE.get() is None
    async with calling.world.database.connection() as connection:
        with pytest.raises(Overtaken, match="taken over"):
            await seen[0](connection)  # no such try is current: refused


async def lost_reviewer(on: Served) -> Any:
    """A reviewer whose call was admitted, who was then lost: the pass has found the call
    uncertain, parked the work and taken its grant back."""
    await on.worker("qa", Reviewer())
    one = on.sessions[-1]
    owed = await on.owed("qa")
    grant = await on.world.claims.claim(one.principal, owed["assignment_id"], one.worker_id)
    call = await on.task.prepare(owed, grant, None)
    admission = await on.invocations.admit(one, owed["assignment_id"], grant, call.prepared)
    assert admission.invocation_id is not None
    await one.stop()
    await on.invocations.recover(PROJECT)
    assert (await on.owed("qa"))["grant_id"] is None
    return admission.invocation_id


A_REVIEW = {"findings": [], "carried": []}


async def test_a_late_review_of_a_checkout_whose_grant_was_taken_back_is_kept_and_unusable(
    served: Served,  # noqa: F811
) -> None:
    """S5-S3-2.4 and 3.3: its reply arrives before anybody has claimed the work again. It
    is kept as evidence, overtaken from the moment it is recorded, and the person is
    still asked. Their retry has the review done again, by one launch."""
    lost = await lost_reviewer(served)

    assert await served.invocations.record(lost, replying(A_REVIEW)) == "overtaken"

    now = await served.owed("qa")
    assert (now["state"], now["grant_id"]) == ("wanted", None) and now["parked"] is not None
    [asked] = await served.invocations.parked(PROJECT)
    assert asked.invocation_id == lost
    await served.invocations.decide(HumanAction(PRODUCT_OWNER, "again", str(lost), "retry", {}))
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)
    assert await second.carry_out(await served.owed("qa")) == "applied"
    assert len(provider.asked) == 1


async def test_a_late_review_leaves_a_set_aside_as_the_person_left_it(
    served: Served,  # noqa: F811
) -> None:
    """S5-S3-3.1: set aside, and then its reply arrives. No further call is launched."""
    lost = await lost_reviewer(served)
    await served.invocations.decide(
        HumanAction(PRODUCT_OWNER, "leave-it", str(lost), "set_aside", {})
    )

    assert await served.invocations.record(lost, replying(A_REVIEW)) == "overtaken"
    await served.invocations.recover(PROJECT)

    assert (await served.owed("qa"))["parked"] is not None
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)
    assert (await second.carry_out(await served.owed("qa"))).startswith("refused")
    assert provider.asked == []


async def test_a_retrys_own_lost_review_buys_no_call_without_another_decision(
    served: Served,  # noqa: F811
) -> None:
    """S5-S3-3.2: the call a retry allowed loses its worker too, and its reply arrives
    late. The person is still asked about it; nothing is launched until they say."""
    first = await lost_reviewer(served)
    await served.invocations.decide(HumanAction(PRODUCT_OWNER, "again", str(first), "retry", {}))
    retry = await lost_reviewer(served)
    assert retry != first

    assert await served.invocations.record(retry, replying(A_REVIEW)) == "overtaken"
    await served.invocations.recover(PROJECT)

    assert (await served.owed("qa"))["parked"] is not None
    provider = Reviewer(NOTHING_FOUND)
    another = await served.worker("qa", provider)
    assert (await another.carry_out(await served.owed("qa"))).startswith("refused")
    assert provider.asked == []


async def test_a_reviewers_late_question_is_put_whichever_side_of_the_claim_it_arrives(
    served: Served,  # noqa: F811
) -> None:
    """S5-S3-3.4: a question needs no checkout. Arriving before any claim, it is used as
    any late reply is, and put to the Product Owner."""
    lost = await lost_reviewer(served)
    question = {
        "question": {
            "text": "Is VAT shown to two decimal places?",
            "why": "the criteria do not say",
            "options": ["yes", "no"],
        }
    }

    assert await served.invocations.record(lost, replying(question)) == "returned"
    await served.invocations.recover(PROJECT)

    assert len(await served.world.decisions.open_questions(PROJECT)) == 1


async def test_a_review_stored_under_a_grant_the_ledger_says_was_taken_back_is_not_submitted(
    served: Served,  # noqa: F811
) -> None:
    """S5-S3-3.5: what the build before could leave: the late reply recorded as returned
    and its revoked grant put back on the work. The pass does not submit it."""
    lost = await lost_reviewer(served)
    async with served.world.database.connection() as connection:
        # As that build's `record` left it.
        await connection.execute(
            "UPDATE invocations SET state = 'returned', reply = %s WHERE invocation_id = %s",
            (Jsonb(replying(A_REVIEW).terminal.structured_output), lost),  # type: ignore[union-attr]
        )
        await connection.execute(
            "UPDATE assignments a SET state = 'granted', parked = NULL, grant_id = v.grant_id, "
            "granted_worker = v.worker_id, granted_to = 'qa@' || v.worker_id "
            "FROM invocations v WHERE v.invocation_id = %s AND a.assignment_id = v.assignment_id",
            (lost,),
        )

    await served.invocations.recover(PROJECT)

    assert await served.world.column("SELECT state FROM invocations") == ["overtaken"]
    assert (await served.owed("qa"))["state"] != "done"


async def test_doctor_names_relay_up_for_the_control_planes_own_carrier(
    calling: Calling,  # noqa: F811
) -> None:
    """S5-S3-2.6."""
    from relay.application.workers import WorkerSession
    from relay.cli import doctor

    carrier = await WorkerSession.start(calling.world.database, "control-plane")
    calling.sessions.append(carrier)
    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE workers SET detection = NULL")

    [found] = await doctor._detection(calling.world.database)

    assert not found.ok and "relay up" in found.do and "worker start" not in found.do
