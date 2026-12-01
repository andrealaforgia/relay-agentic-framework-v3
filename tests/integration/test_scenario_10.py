"""Scenario 10 with an Analyst's roadmap as the artefact (S5-S3-2.5): which worker's
proposal reaches the Product Owner, when one worker is lost with its call open.

Both orderings are driven by delivery: a provider has launched and is held open when
only the connection its worker's lock is on is closed. The two Analysts would propose
different stories, so the roadmap at the gate says whose reply was used."""

from __future__ import annotations

import asyncio
from typing import Any

from relay.application.worker import Worker
from relay.application.workers import WorkerSession
from relay.domain.story import HumanAction
from relay.providers.claude import ProviderResult, Request
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_review_task import replying
from tests.integration.test_roadmap_task import S1, proposing
from tests.integration.test_workers_deliver import Delivering
from tests.integration.trunk_world import PROJECT

FROM_THE_LOST_WORKER = {**S1, "title": "Standard rate, as the lost worker proposed it"}
FROM_THE_SUCCESSOR = {**S1, "title": "Standard rate, as the successor proposed it"}


class HeldOpen:
    """An Analyst's provider that has launched and says nothing until it is let go."""

    def __init__(self, reply: Any) -> None:
        self._reply = reply
        self.launched, self.let_go = asyncio.Event(), asyncio.Event()
        self.asked: list[Request] = []

    async def invoke(
        self, request: Request, *, on_start: Any = None, on_result: Any = None, **_: Any
    ) -> ProviderResult:
        self.asked.append(request)
        if on_start is not None:
            on_start(4242)
        self.launched.set()
        await self.let_go.wait()
        result = replying(self._reply)
        if on_result is not None:
            on_result(result)
        return result


class Answering:
    def __init__(self, *replies: Any) -> None:
        self._replies = list(replies)
        self.asked: list[Request] = []

    async def invoke(self, request: Request, **_: Any) -> ProviderResult:
        self.asked.append(request)
        return replying(self._replies.pop(0))


async def analyst(at: Delivering, provider: Any) -> tuple[Worker, WorkerSession]:
    session = await WorkerSession.start(at.world.database, "analyst")
    at.sessions.append(session)
    worker = Worker(
        session,
        at.world.claims,
        at.invocations,
        provider,
        at.by_role["analyst"],
        at.boundaries,
        at.runtime,
        then=at.world.features.reconcile,
    )
    return worker, session


async def plan(at: Delivering) -> dict[str, Any]:
    async with at.world.database.connection() as connection:
        row = await (
            await connection.execute("SELECT * FROM assignments WHERE kind = 'plan'")
        ).fetchone()
    assert row is not None
    return row


async def lost_with_its_proposal_unsaid(
    at: Delivering,
) -> tuple[HeldOpen, asyncio.Task[str]]:
    await at.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    provider = HeldOpen(proposing(FROM_THE_LOST_WORKER))
    worker, session = await analyst(at, provider)
    serving = asyncio.create_task(worker.carry_out(await plan(at)))
    await provider.launched.wait()
    assert session._held is not None
    await session._held.close()  # the partition: the worker itself goes on
    await at.invocations.recover(PROJECT)
    [parked] = await at.invocations.parked(PROJECT)
    await at.invocations.decide(
        HumanAction(PRODUCT_OWNER, "allow-one-more", str(parked.invocation_id), "retry", {})
    )
    return provider, serving


async def proposed(at: Delivering) -> list[str]:
    """The story titles of the roadmap now before the Product Owner."""
    [gate] = await at.world.stories.inbox(PROJECT)
    assert gate.kind == "roadmap"
    return [story["title"] for story in gate.manifest["stories"]]


async def test_stale_the_roadmap_before_the_product_owner_is_the_successors(
    delivering_world: Delivering,
) -> None:
    at = delivering_world
    lost, serving = await lost_with_its_proposal_unsaid(at)
    successor_provider = Answering(proposing(FROM_THE_SUCCESSOR))
    successor, _ = await analyst(at, successor_provider)

    assert await successor.carry_out(await plan(at)) == "applied"
    assert await proposed(at) == [FROM_THE_SUCCESSOR["title"]]
    lost.let_go.set()
    await serving

    assert await proposed(at) == [FROM_THE_SUCCESSOR["title"]]
    assert await at.world.column("SELECT state FROM invocations ORDER BY attempt") == [
        "overtaken",
        "applied",
    ]
    assert await at.world.column("SELECT count(*) FROM roadmaps") == [1]
    assert len(lost.asked) == 1 and len(successor_provider.asked) == 1


async def test_adopted_the_roadmap_before_the_product_owner_is_the_lost_workers_once(
    delivering_world: Delivering,
) -> None:
    at = delivering_world
    lost, serving = await lost_with_its_proposal_unsaid(at)
    holder_provider = Answering()
    holder, session = await analyst(at, holder_provider)
    owed = await plan(at)
    fresh = await at.world.claims.claim(session.principal, owed["assignment_id"], session.worker_id)

    lost.let_go.set()
    assert await serving == "lost"  # it has the proposal, and no authority to act on it
    assert await at.world.stories.inbox(PROJECT) == []

    assert await holder.carry_out(owed) == "applied"

    assert await proposed(at) == [FROM_THE_LOST_WORKER["title"]]
    assert await at.world.column("SELECT state FROM invocations") == ["applied"]
    assert await at.world.column("SELECT applied_under FROM invocations") == [fresh]
    assert await at.world.column("SELECT count(*) FROM roadmaps") == [1]
    assert len(lost.asked) == 1 and holder_provider.asked == []
