"""Slice 6, step 1: lifting a budget's stop does what a resume does (S6-3.2). The
history is `test_closure`'s, of a push that lands while its feature is stopped, with the
stop a project's budget used up by a session turn instead of a pause."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import conversations
from relay.application.integration import Outcome
from relay.application.stories import set_budget
from relay.domain.behaviour import BehaviourState
from relay.domain.story import HumanAction, StoryState
from relay.git.checkout import RemoteUnavailable
from relay.git.mirror import Mirror
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.story_world import GREETS, STANDARD_RATE, StoryWorld
from tests.integration.trunk_world import PROJECT


@pytest.fixture
async def world(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> StoryWorld:
    world = StoryWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return world


def budget(request: str, revision: int, calls: int, occasion: str = "none") -> HumanAction:
    return HumanAction(
        PRODUCT_OWNER,
        request,
        "project",
        "budget",
        {
            "calls": str(calls),
            "cost_usd": "none",
            "tokens": "none",
            "revision": str(revision),
            "occasion": occasion,
            "asked": str(calls),
            "as": "budget" if occasion == "none" else "raise",
        },
    )


async def test_a_gate_that_became_due_while_a_budget_stopped_the_project_opens_when_it_lifts(
    world: StoryWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    base = await world.awaiting_builder("B1")
    candidate = await world.reviewed("B1", on=base)
    await world.seal()
    await world.assess("B1 will show 120 for 100")

    async def unanswered(*_: Any, **__: Any) -> None:
        raise RemoteUnavailable("no route to host")

    with monkeypatch.context() as patched:
        patched.setattr(Mirror, "_push", unanswered)
        assert (await world.integrate("B1")).outcome is Outcome.PENDING
    # The project's one call is taken by a session turn: the project is stopped.
    assert (await set_budget(world.database, PROJECT, budget("b-1", 0, 1))).disposition == (
        "effective"
    )
    talk = await conversations.open_conversation(world.database, PROJECT)
    await conversations.begin_turn(world.database, talk, "what is waiting?", "claude-haiku-5-5")

    assert await world.integration.reconcile() == 1

    assert world.trunk() == candidate
    assert await world.behaviours.state_of(PROJECT, "B1") is BehaviourState.INTEGRATED
    assert await world.story("S1") is StoryState.RELEASED
    assert [each.kind for each in await world.stories.inbox(PROJECT)] == []
    pushes = (await world.events()).count("behaviour.integrated")

    [occasion] = await world.column("SELECT occasion_id::text FROM budgets")
    raised = await set_budget(world.database, PROJECT, budget("b-2", 1, 5, occasion))
    assert raised.disposition == "effective"

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    events = await world.events()
    assert events.count("story.gate_opened") == 1
    assert events.count("behaviour.integrated") == pushes == 1  # no second push
    assert events.index("budget.available") < events.index("story.gate_opened")
