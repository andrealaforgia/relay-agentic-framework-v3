"""One piece of work carried out by a worker: claimed, called for, recorded, applied.
The provider here is scripted, or is the stand-in for the CLI replaying a real stream."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application.boundaries import Boundaries, BoundaryNotShown
from relay.application.invocations import Effect, EffectRun, Invocations
from relay.application.worker import Call, Worker
from relay.application.workers import WorkerSession
from relay.domain.story import ActionRefused, HumanAction
from relay.providers.boundary_suite import Observation, SuiteResult
from relay.providers.claude import (
    ClaudeAdapter,
    Confinement,
    ProviderResult,
    ProviderUnavailable,
    Request,
)
from relay.providers.confinement import boundary_digest
from tests.integration.decision_world import DecisionWorld
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.story_world import STANDARD_RATE
from tests.integration.test_invocations import KEPT, NOT_STARTED, PREPARED, UNCERTAIN, said
from tests.integration.trunk_world import PROJECT

RECORDED = Path(__file__).parent.parent / "fixtures" / "claude"


RUNTIME = {"cli": "9.9.9 (stub)", "os": "test", "remote_policy": "none, says the operator"}


class SeenToHold:
    """Stands in for the record of boundary passes: every boundary holds, until told not."""

    def __init__(self) -> None:
        self.holding = True
        self.asked: list[str] = []

    async def authorising(self, connection: Any, digest: str) -> uuid.UUID | None:
        self.asked.append(digest)
        return uuid.uuid7() if self.holding else None


class Scripted:
    """A provider that gives what it was told to, in order, and remembers what it was asked."""

    def __init__(self, *results: ProviderResult | BaseException, then_waits: bool = False) -> None:
        self._results = list(results)
        self.asked: list[Request] = []
        # Reports what it has, and then never returns: a run that lingers after its result.
        self.then_waits = then_waits
        self.waiting = asyncio.Event()
        # Never gets as far as launching anything: a check of the CLI that hangs.
        self.waits_before_launch = False

    async def invoke(
        self, request: Request, *, on_result: Any = None, on_start: Any = None
    ) -> ProviderResult:
        self.asked.append(request)
        if self.waits_before_launch:
            self.waiting.set()
            await asyncio.Event().wait()
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        if on_start is not None:
            on_start(4242)
        if result.terminal is not None and on_result is not None:
            on_result(result)
        if self.then_waits:
            self.waiting.set()
            await asyncio.Event().wait()
        return result


class Summing:
    """A task whose reply must be a sum, and which refuses a wrong one."""

    def __init__(self, workdir: Path, invocations: Invocations) -> None:
        self._workdir = workdir
        self._invocations = invocations
        self.problems: list[str | None] = []
        # Set to make the next preparation read what the work is about too early.
        self.reads_too_early = False
        self.schema: dict[str, Any] = {"type": "object"}
        self.check_faults = False
        self.cannot_keep: Exception | None = None
        self.keeping: asyncio.Event | None = None
        self.at_keeping = asyncio.Event()
        self.during_preparation: Any = None
        self.discarded: list[Call] = []

    async def prepare(
        self, assignment: Mapping[str, Any], grant: uuid.UUID, last_problem: str | None
    ) -> Call:
        self.problems.append(last_problem)
        if self.during_preparation is not None:
            await self.during_preparation()
        read_on = await self._invocations.as_it_stands(assignment["assignment_id"])
        if self.reads_too_early:
            self.reads_too_early = False
            read_on = {**read_on, "basis": read_on["basis"] - 1}
        return Call(
            replace(PREPARED, read_on=read_on, schema=self.schema),
            self._workdir,
            Confinement((), {}),
            timeout=30.0,
        )

    async def retain(
        self, assignment: Mapping[str, Any], call: Call, invocation_id: uuid.UUID
    ) -> str | None:
        if self.keeping is not None:
            self.at_keeping.set()
            await self.keeping.wait()
        if self.cannot_keep is not None:
            raise self.cannot_keep
        return KEPT

    def discard(self, call: Call) -> None:
        self.discarded.append(call)

    def problem_with(self, reply: Any) -> str | None:
        if self.check_faults:
            raise RuntimeError("the check is broken")
        return None if isinstance(reply.get("sum"), int) else "the reply has no sum"


class Bench:
    def __init__(self, world: DecisionWorld, tmp_path: Path) -> None:
        self.world = world
        self.applied: list[Any] = []
        self.refusing: list[str] = []
        self.invocations = Invocations(world.database, self._effects)
        self.task = Summing(tmp_path, self.invocations)
        self.session: WorkerSession | None = None
        self.boundaries = SeenToHold()
        self.stated: dict[str, str] = dict(RUNTIME)

    def runtime(self) -> dict[str, str]:
        return self.stated

    def _effects(self, invocation: dict[str, Any]) -> list[Effect]:
        async def use(run: EffectRun) -> None:
            if self.refusing:
                raise ActionRefused(self.refusing.pop(0))
            self.applied.append(run.invocation["reply"])

        return [Effect("use", use)]

    async def worker(self, provider: Any, **asked: Any) -> Worker:
        self.session = self.session or await WorkerSession.start(self.world.database, "builder")
        return Worker(
            self.session,
            self.world.claims,
            self.invocations,
            provider,
            {"build": self.task},
            self.boundaries,
            self.runtime,
            **asked,
        )

    async def owed(self) -> dict[str, Any]:
        async with self.world.database.connection() as connection:
            row = await (
                await connection.execute("SELECT * FROM assignments WHERE kind = 'build'")
            ).fetchone()
        assert row is not None
        return row

    async def states(self) -> list[object]:
        return await self.world.column("SELECT state FROM invocations ORDER BY attempt")


@pytest.fixture
async def bench(
    database: AsyncConnectionPool, tmp_path: Path, runner_image: str
) -> AsyncIterator[Bench]:
    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    await world.decide(await world.roadmap(STANDARD_RATE))
    await world.awaiting_builder("B1")
    bench = Bench(world, tmp_path)
    yield bench
    await bench.invocations.close()
    if bench.session is not None:
        await bench.session.stop()


async def test_work_is_claimed_called_for_recorded_and_applied(bench: Bench) -> None:
    provider = Scripted(said())
    worker = await bench.worker(provider)

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert bench.applied == [{"sum": 5}]
    assert await bench.states() == ["applied"]
    [asked] = provider.asked
    assert await bench.world.column("SELECT invocation_id FROM invocations") == [
        asked.invocation_id
    ]  # the provider's session is the call Relay recorded first
    assert (asked.briefing, asked.model) == ("Make B1 pass.", "claude-haiku-5-5")


async def test_the_grant_a_worker_works_under_is_recorded_as_that_workers(bench: Bench) -> None:
    """So that the pass can tell whose it was if the worker is gone (S3-19.3)."""
    worker = await bench.worker(Scripted(UNCERTAIN))
    owed = await bench.owed()
    assert bench.session is not None

    seen: list[object] = []
    real = bench.invocations.admit

    async def admit_and_look(*arguments: Any, **named: Any) -> Any:
        seen.extend(
            await bench.world.column("SELECT granted_worker FROM assignments WHERE kind = 'build'")
        )
        return await real(*arguments, **named)

    bench.invocations.admit = admit_and_look  # type: ignore[method-assign]
    await worker.carry_out(owed)

    assert seen == [bench.session.worker_id]


async def test_the_same_work_delivered_again_calls_nothing(bench: Bench) -> None:
    provider = Scripted(said())
    worker = await bench.worker(provider)
    owed = await bench.owed()
    await worker.carry_out(owed)

    assert await worker.carry_out(owed) == "finished"

    assert (len(provider.asked), bench.applied) == (1, [{"sum": 5}])


async def test_a_reply_that_cannot_be_used_is_asked_for_again_saying_what_was_wrong(
    bench: Bench,
) -> None:
    unusable = said()
    assert unusable.terminal is not None
    unusable.terminal.envelope["structured_output"] = {"total": 5}
    provider = Scripted(unusable, said())
    worker = await bench.worker(provider)

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert await bench.states() == ["rejected", "applied"]
    assert bench.task.problems == [None, "the reply has no sum"]
    assert bench.applied == [{"sum": 5}]


async def test_a_reply_with_no_structured_answer_is_not_handed_to_the_task(bench: Bench) -> None:
    bare = said()
    assert bare.terminal is not None
    del bare.terminal.envelope["structured_output"]
    worker = await bench.worker(Scripted(bare, said()))

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert bench.task.problems == [
        None,
        "the reply did not carry the structured answer it was asked for",
    ]


async def test_a_reply_the_service_refuses_is_asked_for_again_with_the_refusal(
    bench: Bench,
) -> None:
    bench.refusing.append("the commit does not descend from the red")
    worker = await bench.worker(Scripted(said(), said()))

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert await bench.states() == ["rejected", "applied"]
    assert bench.task.problems == [None, "the commit does not descend from the red"]


async def test_a_run_that_ended_in_an_error_is_tried_again_and_only_so_often(bench: Bench) -> None:
    failed = said("budget_exhausted.jsonl")
    provider = Scripted(failed, failed, failed, said())
    worker = await bench.worker(provider)

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused") and "not the current one" in left  # parked: grant gone
    assert await bench.states() == ["errored", "errored", "errored"]
    assert len(provider.asked) == 3
    assert bench.task.problems[1] == "error_max_budget_usd"
    assert len(await bench.invocations.parked(PROJECT)) == 1


async def test_a_call_whose_result_is_not_known_is_not_made_again(bench: Bench) -> None:
    provider = Scripted(UNCERTAIN, said())
    worker = await bench.worker(provider)
    owed = await bench.owed()

    assert await worker.carry_out(owed) == "uncertain"
    assert (await worker.carry_out(owed)).startswith("refused: this work is parked")

    assert len(provider.asked) == 1
    assert bench.applied == []


async def test_a_call_that_could_not_be_launched_leaves_the_work_for_another_time(
    bench: Bench,
) -> None:
    provider = Scripted(NOT_STARTED, said())
    worker = await bench.worker(provider)
    owed = await bench.owed()

    assert await worker.carry_out(owed) == "not_started"
    assert (await worker.carry_out(owed)).startswith("refused: this work waits until")
    async with bench.world.database.connection() as connection:
        await connection.execute(
            "UPDATE assignments SET not_before = clock_timestamp() - interval '1 second'"
        )
    assert await worker.carry_out(owed) == "applied"

    assert await bench.states() == ["not_started", "applied"]


async def test_work_that_cannot_start_is_not_called_for(bench: Bench) -> None:
    provider = Scripted(said())
    worker = await bench.worker(provider)
    await bench.world.close("pause", reason="wait")

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused") and "paused" in left
    assert provider.asked == []


async def test_a_result_already_known_is_applied_and_nothing_is_called(bench: Bench) -> None:
    """The worker stopped after the record. The same worker, delivered the work again."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    owed = await bench.owed()
    assert bench.session is not None
    grant = await bench.world.claims.claim(
        bench.session.principal, owed["assignment_id"], bench.session.worker_id
    )
    admission = await bench.invocations.admit(
        bench.session,
        owed["assignment_id"],
        grant,
        replace(PREPARED, read_on=await bench.invocations.as_it_stands(owed["assignment_id"])),
    )
    assert admission.invocation_id is not None
    await bench.invocations.record(admission.invocation_id, said(), retained=KEPT)

    assert await worker.carry_out(owed) == "applied"

    assert provider.asked == []
    assert bench.applied == [{"sum": 5}]


async def test_a_run_that_starts_on_another_cli_than_its_pass_was_for_is_not_carried_through(
    bench: Bench, tmp_path: Path
) -> None:
    """3B-S4-2.2: the worker says which CLI the admitting pass was of, and the run's own
    start event is held to it."""
    adapter = ClaudeAdapter(
        str(RECORDED / "stub_claude.py"),
        {
            "PATH": os.environ["PATH"],
            "STUB_STREAM": str(RECORDED / "success.jsonl"),
            "STUB_HANG": "1",
        },
    )
    bench.stated["cli"] = "2.2.0 (Claude Code)"  # and the recorded run says 2.1.330
    worker = await bench.worker(adapter)

    assert await worker.carry_out(await bench.owed()) == "uncertain"

    assert bench.applied == []
    [reason] = await bench.world.column("SELECT reason FROM invocations")
    assert "is of CLI 2.1.330" in str(reason)


async def test_with_the_cli_itself_standing_in_a_recorded_run_is_carried_through(
    bench: Bench, tmp_path: Path
) -> None:
    adapter = ClaudeAdapter(
        str(RECORDED / "stub_claude.py"),
        {
            "PATH": os.environ["PATH"],
            "STUB_STREAM": str(RECORDED / "success.jsonl"),
            "STUB_RECORD": str(tmp_path / "call.json"),
        },
    )
    # The recorded run says it is of this CLI, and that is the one the pass was for:
    # a run that started and said another would be ended (3B-S4-2.2).
    bench.stated["cli"] = "2.1.330 (Claude Code)"
    worker = await bench.worker(adapter)

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert bench.applied == [{"sum": 5}]
    [invocation] = await bench.world.column("SELECT invocation_id FROM invocations")
    assert isinstance(invocation, uuid.UUID)
    assert str(invocation) in (tmp_path / "call.json").read_text()
    assert await bench.world.column("SELECT estimated_cost_usd FROM invocations") == [
        Decimal("0.0008912")
    ]


async def test_a_cli_that_cannot_be_used_is_known_not_to_have_been_called(bench: Bench) -> None:
    """3B-S1-1.4: established before anything was launched, so nothing was spent and
    nobody is asked about it, with the worker still alive."""
    provider = Scripted(ProviderUnavailable("the installed Claude CLI does not offer --tools"))
    worker = await bench.worker(provider)
    owed = await bench.owed()

    assert await worker.carry_out(owed) == "not_started"

    assert await bench.states() == ["not_started"]
    assert await bench.invocations.parked(PROJECT) == []
    assert await bench.world.column("SELECT state FROM assignments WHERE kind = 'build'") == [
        "wanted"
    ]


async def test_a_call_cut_short_with_nothing_read_is_recorded_as_not_known(bench: Bench) -> None:
    """3B-S1-1.4: cancelled after launch. The worker lives, so nobody else would say so."""
    provider = Scripted(UNCERTAIN, then_waits=True)
    worker = await bench.worker(provider)
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await provider.waiting.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying

    assert await bench.states() == ["uncertain"]
    assert len(await bench.invocations.parked(PROJECT)) == 1


async def test_a_call_cut_short_after_its_result_was_read_keeps_that_result(bench: Bench) -> None:
    """3B-S1-1.4: the terminal event had arrived; the process was being waited for."""
    provider = Scripted(said(), then_waits=True)
    worker = await bench.worker(provider)
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await provider.waiting.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying

    assert await bench.states() == ["returned"]
    assert await bench.world.column("SELECT retained FROM invocations") == [KEPT]
    await bench.invocations.recover(PROJECT)  # the pass carries it on; nothing is called
    assert (await bench.states(), bench.applied) == (["applied"], [{"sum": 5}])
    assert len(provider.asked) == 1


async def test_a_briefing_written_from_what_has_moved_is_written_again(bench: Bench) -> None:
    """3B-S1-1.5."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    bench.task.reads_too_early = True

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert bench.task.problems == [None, None]  # prepared twice, called once
    assert len(provider.asked) == 1
    assert await bench.states() == ["applied"]


async def until(bench: Bench, *states: str) -> None:
    async with asyncio.timeout(30):
        while await bench.states() != list(states):
            await asyncio.sleep(0.05)


async def test_a_reply_whose_tree_could_not_be_kept_is_recorded_with_what_it_used(
    bench: Bench,
) -> None:
    """3B-S1-2.1."""
    bench.task.cannot_keep = OSError("no space left on device")
    worker = await bench.worker(Scripted(said(), UNCERTAIN))

    await worker.carry_out(await bench.owed())

    async with bench.world.database.connection() as connection:
        row = await (
            await connection.execute("SELECT * FROM invocations WHERE attempt = 1")
        ).fetchone()
    assert row is not None
    assert row["state"] == "rejected"
    assert row["reason"] == "what the call left could not be kept: no space left on device"
    assert (row["envelope"]["subtype"], row["retained"]) == ("success", None)
    assert row["provider_cost_usd"] is not None


async def test_a_caller_cancelled_while_the_tree_is_being_kept_still_has_its_call_recorded(
    bench: Bench,
) -> None:
    """3B-S1-2.1: the provider has returned; the handoff to the record is not the caller's
    to lose."""
    bench.task.keeping = asyncio.Event()
    worker = await bench.worker(Scripted(said()))
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await bench.task.at_keeping.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying
    assert await bench.states() == ["intended"]
    assert bench.task.discarded == []  # what is being kept from is not thrown away yet
    bench.task.keeping.set()

    await until(bench, "returned")
    assert await bench.world.column("SELECT retained FROM invocations") == [KEPT]
    await asyncio.sleep(0)
    assert len(bench.task.discarded) == 1


async def test_a_caller_cancelled_while_the_record_is_being_made_still_has_it_made(
    bench: Bench,
) -> None:
    """3B-S1-2.1: the record transaction is waiting, for a lock say, when the caller goes."""
    worker = await bench.worker(Scripted(said()))
    real = bench.invocations.record
    waiting, go_on = asyncio.Event(), asyncio.Event()

    async def waits_first(*arguments: Any, **named: Any) -> str:
        waiting.set()
        await go_on.wait()
        return await real(*arguments, **named)

    bench.invocations.record = waits_first  # type: ignore[method-assign]
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await waiting.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying
    assert await bench.states() == ["intended"]
    go_on.set()

    await until(bench, "returned")


async def test_a_call_cut_short_after_a_result_that_must_not_be_used_does_not_use_it(
    bench: Bench,
) -> None:
    """3B-S1-2.2: what the adapter decided about the result is what is recorded, also
    when the caller is cancelled while the adapter waits for the process."""
    unverified = replace(said(), unusable="the run reported a result without saying what it had")
    provider = Scripted(unverified, then_waits=True)
    worker = await bench.worker(provider)
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await provider.waiting.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying

    assert await bench.states() == ["rejected"]
    assert await bench.world.column("SELECT provider_cost_usd IS NOT NULL FROM invocations") == [
        True
    ]
    await bench.invocations.recover(PROJECT)
    assert bench.applied == []


async def test_a_worker_that_lost_its_connection_while_preparing_makes_no_call(
    bench: Bench,
) -> None:
    """3B-S1-2.8."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    assert bench.session is not None
    bench.task.during_preparation = bench.session.stop

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused") and "no longer known to be running" in left
    assert provider.asked == []
    assert await bench.states() == []


async def test_a_reply_the_check_itself_cannot_cope_with_is_still_recorded(bench: Bench) -> None:
    """3B-S1-3.3: the task's own check of the reply raises. The call and what it used are
    on record all the same, as a reply that gave nothing, and the reason says it was the
    check that failed."""
    bench.task.check_faults = True
    worker = await bench.worker(Scripted(said(), UNCERTAIN))

    await worker.carry_out(await bench.owed())

    async with bench.world.database.connection() as connection:
        row = await (
            await connection.execute("SELECT * FROM invocations WHERE attempt = 1")
        ).fetchone()
    assert row is not None
    assert row["state"] == "rejected"
    assert row["reason"].startswith("the reply could not be checked: RuntimeError")
    assert row["envelope"]["subtype"] == "success" and row["provider_cost_usd"] is not None


async def test_a_call_cut_short_before_anything_was_launched_cost_nothing(bench: Bench) -> None:
    """3B-S1-3.8: cancelled while the CLI was still being checked."""
    provider = Scripted(said())
    provider.waits_before_launch = True
    worker = await bench.worker(provider)
    carrying = asyncio.create_task(worker.carry_out(await bench.owed()))
    await provider.waiting.wait()

    carrying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await carrying

    assert await bench.states() == ["not_started"]
    assert await bench.invocations.parked(PROJECT) == []
    assert await bench.world.column("SELECT state FROM assignments WHERE kind = 'build'") == [
        "wanted"
    ]


async def test_no_call_is_made_within_bounds_that_have_not_been_shown_to_hold(
    bench: Bench,
) -> None:
    """S3-18.6 and S3-19.7."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    bench.boundaries.holding = False

    left = await worker.carry_out(await bench.owed())

    assert left == "refused: the bounds of this run have not been shown to hold on this host"
    assert provider.asked == []
    assert await bench.states() == []
    assert bench.boundaries.asked == [
        boundary_digest(Confinement((), {}), RUNTIME)
    ]  # asked about exactly the bounds the call would have had


async def test_no_call_is_made_until_someone_has_stated_the_policy_this_host_is_given(
    bench: Bench,
) -> None:
    """3B-S2-1.1: asked at the launch, not when the worker started."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    del bench.stated["remote_policy"]

    left = await worker.carry_out(await bench.owed())

    assert left == "refused: nobody has stated what policy this host is given from elsewhere"
    assert provider.asked == [] and bench.boundaries.asked == []


async def test_a_runtime_that_changed_since_the_worker_started_is_asked_about_as_it_is_now(
    bench: Bench,
) -> None:
    """3B-S2-1.1: a policy file that changed is another boundary, with no pass."""
    worker = await bench.worker(Scripted(said(), said()))
    bench.boundaries.holding = False  # so that the work is still there to be asked about
    owed = await bench.owed()
    await worker.carry_out(owed)
    # As a policy file changing on the host would show: what is read now is other than
    # what was read when the worker started.
    bench.stated = {**RUNTIME, "local_policy": "a digest that was not there before"}

    await worker.carry_out(owed)

    first, second = bench.boundaries.asked
    assert first != second


async def test_work_refused_before_any_call_is_handed_back_to_be_taken_up_later(
    bench: Bench,
) -> None:
    """3B-S2-1.6: the bounds had no pass. The grant is given back, so that when they have
    one the work is announced and claimed again, with the same worker still alive."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    bench.boundaries.holding = False
    owed = await bench.owed()
    async with bench.world.database.connection() as connection:
        await connection.execute("UPDATE outbox SET published_at = now()")  # it was delivered

    await worker.carry_out(owed)

    assert await bench.world.column(
        "SELECT state || ':' || (grant_id IS NULL)::text FROM assignments WHERE kind = 'build'"
    ) == ["wanted:true"]
    assert await bench.world.column(
        "SELECT published_at IS NULL FROM outbox o JOIN assignments a "
        "ON a.command_message_id = o.message_id WHERE a.kind = 'build'"
    ) == [True]  # to be announced again
    bench.boundaries.holding = True
    assert await worker.carry_out(owed) == "applied"


async def test_a_reply_that_does_not_satisfy_its_recorded_schema_is_not_handed_to_the_task(
    bench: Bench,
) -> None:
    """3B-S2-1.11."""
    strict = {
        "type": "object",
        "properties": {"sum": {"type": "integer"}},
        "required": ["sum"],
        "additionalProperties": False,
    }
    bench.task.schema = strict
    wrong = said()
    assert wrong.terminal is not None
    wrong.terminal.envelope["structured_output"] = {"sum": "five", "also": 1}
    worker = await bench.worker(Scripted(wrong, said()))

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert await bench.states() == ["rejected", "applied"]
    assert bench.task.problems[1] == "the reply has also, which was not asked for"
    assert await bench.world.column("SELECT schema FROM invocations WHERE attempt = 1") == [strict]


async def test_a_reply_that_does_not_satisfy_its_schema_is_not_shown_to_the_task(
    bench: Bench,
) -> None:
    """3B-S2-1.11 and 3B-S2-2.6: checked before the task reads any of it. Here the
    task's own check would fault on being asked at all."""
    bench.task.schema = {"type": "object", "properties": {"sum": {"type": "string"}}}
    bench.task.check_faults = True
    worker = await bench.worker(Scripted(said(), UNCERTAIN))

    await worker.carry_out(await bench.owed())

    reasons = await bench.world.column("SELECT reason FROM invocations ORDER BY attempt")
    assert reasons[0] == "sum of the reply is not a string"


async def test_work_whose_last_call_gave_nothing_is_handed_back_when_the_bounds_stop_holding(
    bench: Bench,
) -> None:
    """3B-S2-2.4: the first reply could not be used, and before the next call the pass
    of the boundary has gone. The worker will make no call, and the grant has nothing
    of its own to keep: the work is wanted and announced again, and is done when the
    boundary has been shown to hold."""
    provider = Scripted(said(), said())
    worker = await bench.worker(provider)
    bench.refusing.append("the service would not have it")
    prepared = 0

    async def the_pass_goes_before_the_second_call() -> None:
        nonlocal prepared
        prepared += 1
        if prepared == 2:
            bench.boundaries.holding = False

    bench.task.during_preparation = the_pass_goes_before_the_second_call
    async with bench.world.database.connection() as connection:
        await connection.execute("UPDATE outbox SET published_at = now()")  # it was delivered

    left = await worker.carry_out(await bench.owed())

    assert left == "refused: the bounds of this run have not been shown to hold on this host"
    owed = await bench.owed()
    assert (owed["state"], owed["grant_id"]) == ("wanted", None)
    assert await bench.world.column(
        "SELECT count(*) FROM outbox o JOIN assignments a ON a.command_message_id = o.message_id "
        "WHERE a.kind = 'build' AND o.published_at IS NULL"
    ) == [1]
    bench.boundaries.holding = True
    assert await worker.carry_out(await bench.owed()) == "applied"
    assert await bench.states() == ["rejected", "applied"]
    assert bench.task.problems[-1] == "the service would not have it"


def shown(digest: str, passed: bool = True) -> SuiteResult:
    return SuiteResult("builder", digest, RUNTIME, (Observation("every probe", passed, ""),), None)


async def test_a_launch_is_allowed_by_an_assessment_of_its_boundary_which_is_recorded(
    bench: Bench,
) -> None:
    """3B-S2-3.6."""
    bench.boundaries = Boundaries(bench.world.database)  # type: ignore[assignment]
    allowed = shown(boundary_digest(Confinement((), {}), RUNTIME))
    await bench.boundaries.record(allowed)  # type: ignore[attr-defined]
    worker = await bench.worker(Scripted(said()))

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert await bench.world.column(
        "SELECT admitted_on->>'boundary_assessment' FROM invocations"
    ) == [str(allowed.run_id)]


async def test_a_boundary_that_failed_while_admission_waited_launches_nothing(
    bench: Bench,
) -> None:
    """3B-S2-3.6: whether the boundary holds is asked where the call is admitted, after
    admission has waited for its locks. Here the suite fails on this boundary while
    admission waits, and the answer from before the wait would have been yes."""
    database = bench.world.database
    bench.boundaries = Boundaries(database)  # type: ignore[assignment]
    digest = boundary_digest(Confinement((), {}), RUNTIME)
    await bench.boundaries.record(shown(digest))  # type: ignore[attr-defined]
    provider = Scripted(said())
    worker = await bench.worker(provider)
    held, background = asyncio.Event(), []

    async def holding_the_work() -> None:
        async with database.connection() as connection, connection.transaction():
            await connection.execute("SELECT 1 FROM assignments WHERE kind = 'build' FOR UPDATE")
            held.set()
            waiting = 0
            while not waiting:  # until admission is waiting for this lock
                await asyncio.sleep(0.05)
                async with database.connection() as other:
                    [waiting] = [
                        row["waiting"]
                        for row in await (
                            await other.execute(
                                "SELECT count(*) AS waiting FROM pg_stat_activity "
                                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                            )
                        ).fetchall()
                    ]
            with pytest.raises(BoundaryNotShown):
                await bench.boundaries.record(shown(digest, passed=False))  # type: ignore[attr-defined]

    async def once_the_call_is_prepared() -> None:
        background.append(asyncio.create_task(holding_the_work()))
        await held.wait()

    bench.task.during_preparation = once_the_call_is_prepared

    left = await worker.carry_out(await bench.owed())
    await background[0]

    assert left == "refused: the bounds of this run have not been shown to hold on this host"
    assert provider.asked == []
    assert await bench.states() == []
    assert (await bench.owed())["state"] == "wanted"


async def test_work_whose_call_could_not_be_prepared_is_not_left_with_the_worker(
    bench: Bench,
) -> None:
    """3B-S2-3.3: a failure nobody planned for, while the call was being prepared. It is
    not swallowed, and the grant does not stay with a worker that is alive and doing
    nothing under it."""

    async def fails() -> None:
        raise RuntimeError("the disk is full")

    bench.task.during_preparation = fails
    worker = await bench.worker(Scripted(said()))

    with pytest.raises(RuntimeError, match="the disk is full"):
        await worker.carry_out(await bench.owed())

    owed = await bench.owed()
    assert (owed["state"], owed["grant_id"]) == ("wanted", None)


async def test_what_was_set_up_for_a_call_is_let_go_of_whatever_became_of_the_call(
    bench: Bench,
) -> None:
    """3B-S2-3.8: once for each call prepared, used or not."""
    worker = await bench.worker(Scripted(said(), said()))
    bench.refusing.append("the service would not have it")

    assert await worker.carry_out(await bench.owed()) == "applied"
    assert len(bench.task.discarded) == 2

    bench.boundaries.holding = False
    assert (await worker.carry_out(await bench.owed())).startswith(("refused", "finished"))


async def test_a_host_whose_policy_cannot_be_read_launches_nothing_and_keeps_no_grant(
    bench: Bench,
) -> None:
    """3B-S4-3.7: a managed settings file that became unreadable says nothing of what
    bounds a run. The work goes back to be taken up when it can be read."""
    provider = Scripted(said())
    worker = await bench.worker(provider)

    def unreadable() -> dict[str, str]:
        raise PermissionError(13, "Permission denied", "/Library/managed-settings.json")

    worker._runtime = unreadable

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused: what bounds a run on this host cannot be read")
    assert provider.asked == []
    assert await bench.world.column(
        "SELECT state || ':' || (grant_id IS NULL) FROM assignments WHERE kind = 'build'"
    ) == ["wanted:true"]


async def test_a_worker_told_it_may_launch_nothing_makes_no_call_and_keeps_no_grant(
    bench: Bench,
) -> None:
    """3C-S1A-1.5: the process is stopping, or the Redis it reads is no longer the control
    plane's. Asked before the call."""
    provider = Scripted(said())

    async def not_now(admitting: Any = None) -> str | None:
        return "this worker is stopping"

    worker = await bench.worker(provider, may_launch=not_now)

    assert await worker.carry_out(await bench.owed()) == "refused: this worker is stopping"

    assert provider.asked == []
    assert (await bench.owed())["state"] == "wanted"


async def test_a_worker_is_asked_again_before_the_call_that_follows_a_reply_it_could_not_use(
    bench: Bench,
) -> None:
    """3C-S1A-1.5: a retry is a call like any other. What changed while the first call ran
    stops the second."""
    unusable = said()
    assert unusable.terminal is not None
    unusable.terminal.envelope["structured_output"] = {"total": 5}
    provider = Scripted(unusable, said())

    async def until_the_first_call_is_made(admitting: Any = None) -> str | None:
        return "this worker is stopping" if provider.asked else None

    worker = await bench.worker(provider, may_launch=until_the_first_call_is_made)

    assert await worker.carry_out(await bench.owed()) == "refused: this worker is stopping"

    assert len(provider.asked) == 1
    assert await bench.states() == ["rejected"]
    assert (await bench.owed())["state"] == "wanted"


async def test_a_call_worked_out_from_a_statement_that_has_since_changed_is_not_launched(
    bench: Bench,
) -> None:
    """3C-S1A-1.7: the statement of policy is read again in the transaction that admits
    the call. A pass of bounds worked out from another statement admits nothing."""
    provider = Scripted(said(), said())
    now = ["restated since"]

    async def stated(connection: Any) -> str | None:
        assert connection is not None  # asked within admission's own transaction
        return now[0]

    worker = await bench.worker(provider, stated=stated)

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused:")
    assert provider.asked == [] and await bench.states() == []
    now[0] = RUNTIME["remote_policy"]
    assert await worker.carry_out(await bench.owed()) == "applied"


async def test_a_worker_told_to_stop_while_it_prepares_a_call_does_not_make_it(
    bench: Bench,
) -> None:
    """3C-S1A-2.3: preparing can wait on Git, and admission on PostgreSQL. What counts is
    what is true where the call becomes one: asked there, in admission's transaction."""
    provider = Scripted(said())
    stopping: list[bool] = []
    asked_with: list[object] = []
    prepare = bench.task.prepare

    async def prepared_slowly(*arguments: Any) -> Any:
        call = await prepare(*arguments)
        stopping.append(True)  # told to stop while it was preparing
        return call

    bench.task.prepare = prepared_slowly  # type: ignore[method-assign]

    async def may_launch(admitting: Any = None) -> str | None:
        asked_with.append(admitting)
        return "this worker is stopping" if stopping else None

    worker = await bench.worker(provider, may_launch=may_launch)

    left = await worker.carry_out(await bench.owed())

    assert left.startswith("refused:")
    assert provider.asked == [] and await bench.states() == []
    assert asked_with[0] is None and asked_with[-1] is not None
    assert (await bench.owed())["state"] == "wanted"


async def test_a_reply_the_database_would_not_take_is_kept_and_recorded_by_the_same_worker(
    bench: Bench,
) -> None:
    """3C-S1A-3.1: the provider has answered and been paid, and the record of it fails on
    its way to the database. The worker is alive, so nobody takes the call for lost and
    nobody will ask again. It keeps the reply and records it: one call, applied once."""
    import psycopg

    provider = Scripted(said(), said())
    worker = await bench.worker(provider)
    worker.recording_again_after = 0.01
    record, failures = bench.invocations.record, [2]

    async def fails_and_then_takes_it(*arguments: Any, **more: Any) -> str:
        if failures[0]:
            failures[0] -= 1
            raise psycopg.OperationalError("the connection is closed")
        return await record(*arguments, **more)

    bench.invocations.record = fails_and_then_takes_it  # type: ignore[method-assign]

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert len(provider.asked) == 1 and failures == [0]
    assert await bench.states() == ["applied"]
    assert bench.applied == [{"sum": 5}]


async def test_a_worker_told_to_stop_as_its_call_is_admitted_calls_nothing_and_says_so(
    bench: Bench,
) -> None:
    """3C-S1A-3.4: the last check before a call waits on PostgreSQL and on Redis, and the
    stop can arrive during that wait. Asked once more, waiting on nothing, where the
    provider would be called. The call on record is one that never started."""
    provider = Scripted(said(), said())
    told: list[bool] = []

    async def may_launch(admitting: Any = None) -> str | None:
        if admitting is not None:
            told.append(True)  # told to stop while this was being asked
        return None

    worker = await bench.worker(provider, may_launch=may_launch, stopping=lambda: bool(told))
    owed = await bench.owed()

    assert await worker.carry_out(owed) == "not_started"

    assert provider.asked == []
    assert await bench.states() == ["not_started"]
    told.clear()
    assert await (await bench.worker(provider)).carry_out(owed) == "applied"  # the next worker
    assert len(provider.asked) == 1


async def test_a_control_plane_started_on_another_redis_while_a_call_is_prepared_stops_the_call(
    bench: Bench,
) -> None:
    """3C-3.2 and 3C-S1A-2.3, with two Redis databases: the worker reads one, where the
    first control plane left its term. While the worker prepares its call a second
    control plane takes the installation and publishes to the other. Asked where the
    call is admitted, this Redis is no longer the control plane's: nothing is launched."""
    import contextvars
    from types import SimpleNamespace

    import redis.asyncio as redis

    from relay import processes
    from relay.application.leadership import Leadership, installation_of
    from tests.integration.conftest import REDIS_URL

    database = bench.world.database
    async with database.connection() as connection:
        installation = await installation_of(connection)
    relay: Any = SimpleNamespace(pool=database, installation=installation)
    server = REDIS_URL.rsplit("/", 1)[0]
    the_workers = redis.from_url(f"{server}/14", decode_responses=True)
    the_successors = redis.from_url(f"{server}/15", decode_responses=True)
    await the_workers.set("which", "the worker's")
    assert await the_successors.get("which") is None  # two databases, not one twice
    await the_workers.delete("which")

    async def led_on(broker: Any) -> None:
        mine = await Leadership.take(database)
        assert await processes.mark(broker, installation, mine.term, 60)
        await mine.release()

    async def as_another_process(broker: Any) -> None:
        await asyncio.create_task(led_on(broker), context=contextvars.copy_context())

    provider = Scripted(said(), said())
    prepare = bench.task.prepare

    async def prepared_across_the_switch(*arguments: Any) -> Any:
        call = await prepare(*arguments)
        await as_another_process(the_successors)
        return call

    async def may_launch(admitting: Any = None) -> str | None:
        return (
            await processes.transport_is_the_control_planes(relay, the_workers, admitting) or None
        )

    try:
        await as_another_process(the_workers)
        assert await may_launch() is None
        bench.task.prepare = prepared_across_the_switch  # type: ignore[method-assign]
        worker = await bench.worker(provider, may_launch=may_launch)

        left = await worker.carry_out(await bench.owed())

        assert left.startswith("refused:")
        assert provider.asked == [] and await bench.states() == []
        assert "another Redis" in str(await may_launch())
        # On the Redis the control plane now uses, the same check lets a call through.
        assert await processes.transport_is_the_control_planes(relay, the_successors) == ""
    finally:
        for broker in (the_workers, the_successors):
            await broker.delete(processes._marker(installation))
            await broker.aclose()


async def test_a_call_that_could_not_be_set_up_is_one_that_gave_nothing(bench: Bench) -> None:
    """S5-S2A-1.6: admitted, and failed before launch for want of something the call
    needed here. It is waited after and counted, unlike a worker being stopped."""
    provider = Scripted(OSError("no space left for the run's files"))
    worker = await bench.worker(provider)

    with pytest.raises(OSError):
        await worker.carry_out(await bench.owed())

    assert await bench.world.column("SELECT reason FROM invocations") == [
        'the call could not be set up: OSError("no space left for the run\'s files")'
    ]
    assert await bench.world.column(
        "SELECT not_before > clock_timestamp() FROM assignments WHERE kind = 'build'"
    ) == [True]


async def faults_of(bench: Bench) -> list[dict[str, Any]]:
    async with bench.world.database.connection() as connection:
        return await (
            await connection.execute(
                "SELECT boundary, executable, kind, cleared_at IS NULL AS open "
                "FROM worker_faults ORDER BY boundary"
            )
        ).fetchall()


async def events_of(bench: Bench, kind: str) -> list[Any]:
    return await bench.world.column(
        f"SELECT payload FROM events WHERE event_type = '{kind}' ORDER BY sequence"
    )


async def looked_at_a_minute_ago(bench: Bench) -> None:
    async with bench.world.database.connection() as connection:
        await connection.execute(
            "UPDATE worker_faults SET checked_at = clock_timestamp() - interval '2 minutes'"
        )


class Hosts:
    """Stands in for working out a runtime as it is now, and for the boundary of it."""

    def __init__(self, bench: Bench) -> None:
        self.cli = "9.9.9"
        self.boundary = "A"
        self._bench = bench

    async def discover(self, model: str | None, effort: str | None) -> dict[str, str]:
        return {**self._bench.stated, "cli": self.cli}

    def digest_of(self, confinement: Any, runtime: Any) -> str:
        return self.boundary if runtime.get("cli") != "unavailable" else f"{self.boundary}-none"


async def hosted(bench: Bench, provider: Any) -> tuple[Worker, Hosts]:
    hosts = Hosts(bench)
    worker = await bench.worker(provider, discover=hosts.discover, digest_of=hosts.digest_of)
    return worker, hosts


async def test_a_runtime_with_no_pass_is_a_fault_of_the_host_kept_once_and_cleared_by_a_check(
    bench: Bench,
) -> None:
    """S5-3.5: refused for want of a pass, the worker records why, once, with its
    remedy; a check with no model call clears it when a pass is on record."""
    bench.stated["executable"] = "/opt/claude"
    bench.boundaries.holding = False
    worker, _ = await hosted(bench, Scripted(said(), said()))

    for _ in range(2):
        assert (await worker.carry_out(await bench.owed())).startswith("refused")

    assert await faults_of(bench) == [
        {"boundary": "A", "executable": "/opt/claude", "kind": "no_pass", "open": True}
    ]
    [said_once] = await events_of(bench, "worker.cannot_launch")
    assert said_once["remedy"] == (
        f"run the boundary suite on this host: `relay doctor --boundary --project {PROJECT}`"
    )
    bench.boundaries.holding = True
    await worker.recheck()  # looked at less than a minute ago: not looked at again
    assert (await faults_of(bench))[0]["open"]

    await looked_at_a_minute_ago(bench)
    await worker.recheck()

    assert not (await faults_of(bench))[0]["open"]
    [cleared] = await events_of(bench, "worker.can_launch")
    assert cleared["how"] == "checked again"


async def test_a_cli_repaired_is_checked_for_its_pass_and_not_cleared_without_one(
    bench: Bench,
) -> None:
    """S5-S2B-1.4: the CLI answers again, with no pass for the runtime it now is. The
    fault becomes the other one, said with its remedy; with a pass, it is cleared."""
    bench.stated.update({"executable": "/opt/claude", "cli": "unavailable"})
    bench.boundaries.holding = False
    worker, hosts = await hosted(bench, Scripted(said()))
    await worker.carry_out(await bench.owed())
    assert [each["kind"] for each in await faults_of(bench)] == ["missing"]

    hosts.cli = "unavailable"
    await looked_at_a_minute_ago(bench)
    await worker.recheck()
    assert [(each["kind"], each["open"]) for each in await faults_of(bench)] == [("missing", True)]

    hosts.cli = "9.9.9"
    await looked_at_a_minute_ago(bench)
    await worker.recheck()
    assert [(each["kind"], each["open"]) for each in await faults_of(bench)] == [("no_pass", True)]
    assert [each["kind"] for each in await events_of(bench, "worker.cannot_launch")] == [
        "missing",
        "no_pass",
    ]

    bench.boundaries.holding = True
    await looked_at_a_minute_ago(bench)
    await worker.recheck()
    assert [each["open"] for each in await faults_of(bench)] == [False]


async def test_an_admission_clears_its_own_boundarys_fault_and_no_other(bench: Bench) -> None:
    """S5-S2B-1.3: two reviews through one executable are two boundaries."""
    bench.stated["executable"] = "/opt/codex"
    bench.boundaries.holding = False
    worker, hosts = await hosted(bench, Scripted(said()))
    await worker.carry_out(await bench.owed())
    hosts.boundary = "B"
    await worker.carry_out(await bench.owed())
    bench.boundaries.holding = True

    assert await worker.carry_out(await bench.owed()) == "applied"

    assert [(each["boundary"], each["open"]) for each in await faults_of(bench)] == [
        ("A", True),
        ("B", False),
    ]


async def test_a_clear_that_fails_admits_nothing_and_strands_no_call(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5-S2B-1.1: the clear is part of the admission: one fails with the other."""
    from relay.application import invocations

    bench.stated["executable"] = "/opt/claude"
    bench.boundaries.holding = False
    provider = Scripted(said())
    worker, _ = await hosted(bench, provider)
    await worker.carry_out(await bench.owed())
    bench.boundaries.holding = True

    async def failing(*_: Any, **__: Any) -> None:
        raise ConnectionError("the database went away")

    monkeypatch.setattr(invocations, "clear", failing)
    with pytest.raises(ConnectionError):
        await worker.carry_out(await bench.owed())

    assert await bench.states() == []  # no call admitted, so none left in flight
    assert provider.asked == []


async def test_applying_a_known_result_clears_no_fault(bench: Bench) -> None:
    """S5-S2B-1.1: applying what is known launches nothing and asks for no pass."""
    bench.stated["executable"] = "/opt/claude"
    worker, _ = await hosted(bench, Scripted(said()))
    owed = await bench.owed()
    assert bench.session is not None
    grant = await bench.world.claims.claim(
        bench.session.principal, owed["assignment_id"], bench.session.worker_id
    )
    admission = await bench.invocations.admit(
        bench.session,
        owed["assignment_id"],
        grant,
        replace(PREPARED, read_on=await bench.invocations.as_it_stands(owed["assignment_id"])),
    )
    assert admission.invocation_id is not None
    await bench.invocations.record(admission.invocation_id, said(), retained=KEPT)
    async with bench.world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO worker_faults (worker_id, boundary, executable, confinement, kind, "
            "why, remedy, counterpart, project_id) VALUES (%s, 'A', '/opt/claude', '{}', "
            "'no_pass', 'none', 'run it', false, %s)",
            (bench.session.worker_id, owed["project_id"]),
        )

    assert await worker.carry_out(owed) == "applied"

    assert [each["open"] for each in await faults_of(bench)] == [True]


async def test_doctor_shows_a_live_workers_fault_and_a_gone_workers_as_history(
    bench: Bench,
) -> None:
    """S5-S2B-1.5 and 1.11: alive, it is something to put right; gone, it is what its
    worker last found. Names from elsewhere are made safe for a terminal."""
    from relay.cli import doctor

    bench.stated["executable"] = "/opt/odd\nname"
    bench.boundaries.holding = False
    worker, _ = await hosted(bench, Scripted(said()))
    await worker.carry_out(await bench.owed())

    [alive] = await doctor._faults(bench.world.database)
    assert not alive.ok and alive.do.startswith("run the boundary suite")
    # Kept as found, for JSON; made safe where it is shown (S5-S2B-2.9).
    assert "/opt/odd\nname" in alive.what
    assert "/opt/odd\\x0aname" in doctor.report([alive]).splitlines()[0]

    assert bench.session is not None
    await bench.session.stop()
    bench.session = None
    [gone] = await doctor._faults(bench.world.database)
    assert gone.ok and gone.saw.endswith("that worker's lock is not held: gone to Relay")


def test_a_counterparts_remedy_names_its_own_suite_and_review() -> None:
    """S5-S2B-1.6."""
    from relay.application.faults import MISSING, NO_PASS, remedy

    assert remedy(NO_PASS, True, "F1", "vat") == (
        "run its boundary suite: "
        "`relay doctor --boundary --counterpart --calls 1 --project vat --review F1`"
    )
    assert remedy(MISSING, True, None, "vat") == "install or repair the Codex CLI on this host"
    assert remedy(MISSING, False, None, "vat") == "install or repair the Claude CLI on this host"


async def test_the_board_shows_a_live_workers_fault_and_whether_any_worker_can_serve(
    bench: Bench,
) -> None:
    """S5-S2B-1.7: one faulty worker, and then a healthy peer."""
    from relay.cli.watching import board, board_text

    bench.stated["executable"] = "/opt/claude"
    bench.boundaries.holding = False
    worker, _ = await hosted(bench, Scripted(said()))
    owed = await bench.owed()
    await worker.carry_out(owed)

    facts = await board(bench.world.database, owed["project_id"])
    [profile] = facts["profiles_no_live_worker_can_serve"]
    assert profile["role"] == "builder"
    [faulty] = [each for each in facts["workers"] if each["cannot_launch"]]
    assert faulty["cannot_launch"][0]["kind"] == "no_pass"
    assert "cannot launch /opt/claude (no_pass)" in board_text(facts)

    peer = await WorkerSession.start(bench.world.database, "builder")
    try:
        facts = await board(bench.world.database, owed["project_id"])
        assert facts["profiles_no_live_worker_can_serve"] == []
    finally:
        await peer.stop()


async def test_an_admission_whose_answer_was_lost_is_found_and_said_never_launched(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5-3.2: the admission committed and its answer was lost. The worker named the
    call before asking, finds it, and records that nothing was launched, which says
    nothing of the provider and puts no wait on the work."""
    provider = Scripted(said())
    worker = await bench.worker(provider)
    real = Invocations.admit

    async def unheard(self: Invocations, *arguments: Any, **named: Any) -> Any:
        await real(self, *arguments, **named)
        raise ConnectionError("the answer was lost")

    monkeypatch.setattr(Invocations, "admit", unheard)
    with pytest.raises(ConnectionError):
        await worker.carry_out(await bench.owed())
    monkeypatch.setattr(Invocations, "admit", real)

    assert await bench.states() == ["not_started"]
    [reason] = await bench.world.column("SELECT reason FROM invocations")
    assert isinstance(reason, str) and reason.startswith("its admission was not heard")
    assert await bench.world.column(
        "SELECT not_before IS NULL FROM assignments WHERE kind = 'build'"
    ) == [True]
    assert provider.asked == []
    assert await worker.carry_out(await bench.owed()) == "applied"


async def test_a_lost_admission_still_committing_is_found_once_its_commit_is_seen(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5-S2B-1.2: the connection goes while the admission is still committing. The
    worker's lookup waits on the work's lock, which the admission holds, and so finds
    the call once it commits, and records that it was never launched."""
    from relay.application import invocations

    provider = Scripted(said())
    worker = await bench.worker(provider)
    real_admit, real_note = Invocations.admit, invocations._note
    committing = asyncio.Event()
    background: list[asyncio.Task[Any]] = []

    async def slow_to_commit(connection: Any, assignment: Any, kind: str, *more: Any) -> None:
        await real_note(connection, assignment, kind, *more)
        if kind == "invocation.intended":
            committing.set()
            await asyncio.sleep(0.5)

    async def lost(self: Invocations, *arguments: Any, **named: Any) -> Any:
        background.append(asyncio.create_task(real_admit(self, *arguments, **named)))
        await committing.wait()
        raise ConnectionError("the connection went before the answer")

    monkeypatch.setattr(invocations, "_note", slow_to_commit)
    monkeypatch.setattr(Invocations, "admit", lost)
    with pytest.raises(ConnectionError):
        await worker.carry_out(await bench.owed())
    await background[0]

    assert await bench.states() == ["not_started"]
    assert provider.asked == []


class Passing:
    """Stands in for the record of passes: these boundaries hold, and no others."""

    def __init__(self) -> None:
        self.held: set[str] = set()

    async def authorising(self, connection: Any, digest: str) -> uuid.UUID | None:
        return uuid.uuid7() if digest in self.held else None


async def test_a_check_works_the_runtime_out_as_admission_does_under_the_policy_stated_now(
    bench: Bench,
) -> None:
    """S5-S2B-2.1 and 2.2: a worker whose runtime depends on the call (a counterpart's
    does, on its review's model) is checked through that same discovery, for the call's
    model, and under the policy stated now. A pass for the policy it had is not enough."""
    passes = Passing()
    bench.boundaries = passes  # type: ignore[assignment]
    bench.stated.update({"executable": "/opt/codex", "remote_policy": "A"})

    def runtime_for(call: Any) -> dict[str, str]:
        return {**bench.stated, "model": call.prepared.model}

    def digest_of(_: Any, runtime: Any) -> str:
        return f"{runtime['model']}|{runtime['remote_policy']}"

    worker = await bench.worker(Scripted(said()), runtime_for=runtime_for, digest_of=digest_of)
    await worker.carry_out(await bench.owed())
    [fault] = await faults_of(bench)
    model = fault["boundary"].split("|")[0]
    assert fault["boundary"] == f"{model}|A"

    bench.stated["remote_policy"] = "B"  # the operator states another policy
    passes.held = {f"{model}|A"}
    await looked_at_a_minute_ago(bench)
    await worker.recheck()
    assert (await faults_of(bench))[0]["open"]  # A's pass is not B's

    passes.held = {f"{model}|B"}
    await looked_at_a_minute_ago(bench)
    await worker.recheck()
    assert not (await faults_of(bench))[0]["open"]


async def test_a_fault_seen_in_two_projects_is_opened_and_cleared_on_each_ledger(
    bench: Bench,
) -> None:
    """S5-S2B-2.8: a worker serves its role in every project."""
    from relay.application.faults import NO_PASS, Fault, Faults, clear

    assert bench.session is None
    worker, _ = await hosted(bench, Scripted())
    assert bench.session is not None and worker is not None
    async with bench.world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository) VALUES ('other', 'unused-other')"
        )
    faults = Faults(bench.world.database)
    for project, feature in ((PROJECT, "F1"), ("other", "F9")):
        await faults.found(
            Fault(
                bench.session.worker_id,
                "A",
                {"executable": "/opt/codex"},
                {"tools": [], "settings": {}},
                NO_PASS,
                "no pass",
                True,
                feature,
                project,
            )
        )

    async with bench.world.database.connection() as connection, connection.transaction():
        await clear(connection, bench.session.worker_id, "A", "admitted")

    for project in (PROJECT, "other"):
        kinds = await bench.world.column(
            f"SELECT event_type FROM events WHERE project_id = '{project}' "
            "AND event_type LIKE 'worker.%' ORDER BY sequence"
        )
        assert kinds == ["worker.cannot_launch", "worker.can_launch"]
    remedies = await bench.world.column("SELECT remedy FROM worker_faults ORDER BY project_id")
    assert [("--project other --review F9" in str(r)) for r in remedies] == [True, False]


async def test_two_workers_faulty_for_different_profiles_leave_no_profile_unserved(
    bench: Bench,
) -> None:
    """S5-S2B-2.3: each profile has a live worker without a fault for it."""
    from relay.application.faults import NO_PASS, Fault, Faults
    from relay.cli.watching import board

    first = await WorkerSession.start(bench.world.database, "builder")
    second = await WorkerSession.start(bench.world.database, "builder")
    try:
        faults = Faults(bench.world.database)
        for session, model in ((first, "model-a"), (second, "model-b")):
            await faults.found(
                Fault(
                    session.worker_id,
                    model,
                    {"executable": "/opt/claude"},
                    {"tools": [], "settings": {}},
                    NO_PASS,
                    "no pass",
                    False,
                    None,
                    PROJECT,
                    model,
                    None,
                )
            )

        facts = await board(bench.world.database, PROJECT)

        assert facts["profiles_no_live_worker_can_serve"] == []
    finally:
        await first.stop()
        await second.stop()


async def test_a_check_under_a_policy_no_longer_stated_clears_nothing(bench: Bench) -> None:
    """S5-S2B-3.6: the worker's cached policy is A; the database states B. A pass for A
    does not clear the fault, as admission would not launch under it."""
    passes = Passing()
    bench.boundaries = passes  # type: ignore[assignment]
    bench.stated.update({"executable": "/opt/claude", "remote_policy": "A"})

    async def stated_now(connection: Any) -> str:
        return "B"

    def digest_of(_: Any, runtime: Any) -> str:
        return f"d|{runtime['remote_policy']}"

    worker = await bench.worker(Scripted(said()), digest_of=digest_of)
    await worker.carry_out(await bench.owed())
    [fault] = await faults_of(bench)
    worker._stated = stated_now  # what the database says now
    passes.held = {"d|A"}

    await looked_at_a_minute_ago(bench)
    await worker.recheck()

    assert [each["open"] for each in await faults_of(bench)] == [True]
    assert fault["boundary"] == "d|A"


def test_a_counterparts_remedy_is_bound_to_its_review_and_refused_once_replaced() -> None:
    """S5-S2B-3.8."""
    from relay.application.faults import NO_PASS, remedy
    from relay.cli.main import stale_review

    assert remedy(NO_PASS, True, "F1", "vat", "x-1").endswith(
        "--project vat --review F1 --exchange x-1`"
    )
    assert stale_review(None, None, "F1") is None
    assert stale_review("x-1", {"exchange_id": "x-1"}, "F1") is None
    assert stale_review("x-1", {"exchange_id": "x-2"}, "F1") == (
        "the review x-1 of F1 has been replaced by x-2, whose profile may be another"
    )
    assert stale_review("x-1", None, "F1") == "the review x-1 of F1 is no longer under way"


class HeldOpen:
    """A provider that has launched and says nothing until it is let go."""

    def __init__(self, result: ProviderResult) -> None:
        self._result = result
        self.launched = asyncio.Event()
        self.let_go = asyncio.Event()
        self.asked: list[Request] = []

    async def invoke(
        self, request: Request, *, on_result: Any = None, on_start: Any = None
    ) -> ProviderResult:
        self.asked.append(request)
        if on_start is not None:
            on_start(4242)
        self.launched.set()
        await self.let_go.wait()
        if on_result is not None:
            on_result(self._result)
        return self._result


async def lost_with_its_call_open(bench: Bench) -> tuple[HeldOpen, asyncio.Task[str], Any]:
    """A worker's call is launched and open when only the connection its lock is on is
    lost; the pass finds the call's end unknown, and a person allows one more."""
    provider = HeldOpen(said())
    worker = await bench.worker(provider)
    owed = await bench.owed()
    serving = asyncio.create_task(worker.carry_out(owed))
    await provider.launched.wait()
    assert bench.session is not None and bench.session._held is not None
    await bench.session._held.close()  # the partition: nothing else of the worker stops
    await bench.invocations.recover(PROJECT)
    [parked] = await bench.invocations.parked(PROJECT)
    await bench.invocations.decide(
        HumanAction(PRODUCT_OWNER, "allow-one-more", str(parked.invocation_id), "retry", {})
    )
    bench.session = None  # the next worker is another process
    return provider, serving, owed


async def test_scenario_10_through_a_worker_the_lost_workers_late_result_changes_nothing(
    bench: Bench,
) -> None:
    """Scenario 10, stale, by delivery: the successor's call is admitted and applied
    while the lost worker's provider is still open. Its result then arrives, is kept as
    overtaken, and what was applied is the successor's alone."""
    lost_provider, serving, owed = await lost_with_its_call_open(bench)
    successor_provider = Scripted(said())
    successor = await bench.worker(successor_provider)

    assert await successor.carry_out(owed) == "applied"
    applied = list(bench.applied)
    lost_provider.let_go.set()
    await serving

    assert await bench.states() == ["overtaken", "applied"]
    assert bench.applied == applied and len(applied) == 1
    assert len(lost_provider.asked) == 1 and len(successor_provider.asked) == 1


async def test_scenario_10_through_a_worker_a_result_before_any_successor_call_is_adopted(
    bench: Bench,
) -> None:
    """Scenario 10, adopted, by delivery: the work has been claimed again, and no call
    made under that grant, when the lost worker's provider answers. The lost worker
    records it and starts nothing; the holder applies it, launching nothing: one provider
    launch, and one artefact, under the fresh grant."""
    lost_provider, serving, owed = await lost_with_its_call_open(bench)
    holder_provider = Scripted()
    holder = await bench.worker(holder_provider)
    assert bench.session is not None
    fresh = await bench.world.claims.claim(
        bench.session.principal, owed["assignment_id"], bench.session.worker_id
    )

    lost_provider.let_go.set()
    assert await serving == "lost"  # it has the result, and no authority to act on it
    assert bench.applied == []

    assert await holder.carry_out(owed) == "applied"

    assert await bench.states() == ["applied"]
    assert await bench.world.column("SELECT applied_under FROM invocations") == [fresh]
    assert len(bench.applied) == 1
    assert len(lost_provider.asked) == 1 and holder_provider.asked == []
