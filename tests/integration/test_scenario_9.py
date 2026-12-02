"""Scenarios 8 and 9 of the specification, by name.

Scenario 8: Relay pauses before the next story unless autonomy is enabled. Scenario 9:
bounded autonomy still blocks on decisions, on what a budget stops, and on its limits.
A feature of three stories, with a policy for two. Driven through the services, as the
story tests are, and not through workers: what workers add (the Analyst's verdict in
its reply, a finding raised by a reviewer) is in `test_workers_deliver` and
`test_story_work`. That a blocking Sentinel finding keeps a story from its gate is
`test_review_gate`'s; a policy approves only where a gate would open, so it cannot
approve past one."""

from __future__ import annotations

from pathlib import Path

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import budgets
from relay.application.budgets import Limits
from relay.application.closure import lock_gate
from relay.application.stories import StoryDraft
from relay.cli import reading
from relay.domain.evidence import Baseline, Expected, Launch, ProcessContract
from relay.domain.story import ActionRefused, StoryState
from tests.integration.decision_world import DecisionWorld
from tests.integration.story_world import GREETS, STANDARD_RATE
from tests.integration.test_autonomy import on, policies
from tests.integration.trunk_world import GREETING, PROJECT

THANKS = StoryDraft("S3", "Thanks", "the shopper is thanked", {"AC1": "thanks is printed"})
THANKING = ProcessContract(
    contract_id="B3-thanks",
    observes="the thanks the product prints",
    launch=Launch(argv=("sh", "-c", "cat thanks.txt 2>/dev/null || echo none"), timeout_seconds=30),
    expect=Expected(exit_code=0, stdout="thanks\n"),
    baseline=Baseline(exit_code=0, stdout="none\n"),
)


@pytest.fixture
async def world(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> DecisionWorld:
    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return world


async def budget(world: DecisionWorld, calls: int) -> None:
    async with world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(
            connection, PROJECT, "feature", "F1", Limits(calls), "product-owner"
        )


async def test_scenario_8_relay_waits_before_the_next_story_unless_autonomy_is_enabled(
    world: DecisionWorld,
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS, THANKS))
    await world.deliver("B1")
    await world.seal()
    await world.assess("B1 shows 120 for 100", verdict="met")

    # With no policy the story waits for the person, and the next is not started.
    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    assert await world.story("S2") is StoryState.PLANNED
    await world.decide(await world.gate())
    assert await world.story("S2") is StoryState.RELEASED

    # With one, the next story's approval is Relay's, and the one after is started.
    await on(world, "a-1", stories=1)
    await world.deliver("B2", "S2", GREETING, {"greeting.txt": "hello\n"})
    await world.seal("S2")
    await world.assess("B2 prints hello", story="S2", verdict="met")

    assert await world.story("S2") is StoryState.APPROVED
    assert await world.story("S3") is StoryState.RELEASED
    assert await world.stories.inbox(PROJECT) == []


async def test_scenario_9_bounded_autonomy_still_blocks_on_decisions_budgets_and_limits(
    world: DecisionWorld,
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS, THANKS))
    await on(world, "a-1", stories=2)

    # S1: approved by the policy.
    await world.deliver("B1")
    await world.seal()
    await world.assess("B1 shows 120 for 100", verdict="met")
    assert await world.story("S1") is StoryState.APPROVED
    [first] = await world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.approved'"
    )

    # S2: a question is a person's, policy or none. Nothing is vouched for under it.
    await world.deliver("B2", "S2", GREETING, {"greeting.txt": "hello\n"})
    await world.seal("S2")
    question = await world.ask(story="S2")
    with pytest.raises(ActionRefused, match="waiting on question"):
        await world.assess("B2 prints hello", story="S2", verdict="met")
    assert await world.story("S2") is StoryState.RELEASED
    assert (await world.answer(question)).disposition == "effective"
    await world.reconfirm_everything()

    # A budget used up stops the feature, policy or none.
    await budget(world, calls=0)
    with pytest.raises(ActionRefused, match="budget"):
        await world.assess("B2 prints hello", story="S2", verdict="met")
    assert await world.story("S2") is StoryState.RELEASED
    await budget(world, calls=50)

    # Both lifted, S2 is the second and last the policy was set for: it ends there.
    if await world.stories.seal_of(PROJECT, "S2") is None:
        await world.seal("S2")
    await world.assess("B2 prints hello", story="S2", verdict="met")
    assert await world.story("S2") is StoryState.APPROVED
    assert await world.story("S3") is StoryState.RELEASED
    [policy] = await policies(world)
    assert (policy["state"], policy["stories_approved"]) == ("ended", 2)

    # S3 is started, and its approval is the person's: the limit was reached.
    await world.deliver("B3", "S3", THANKING, {"thanks.txt": "thanks\n"})
    await world.seal("S3")
    await world.assess("B3 prints thanks", story="S3", verdict="met")
    assert await world.story("S3") is StoryState.AWAITING_APPROVAL
    [waiting] = await world.stories.inbox(PROJECT)
    assert waiting.story_id == "S3"
    assert waiting.manifest["autonomy"]["ended_by"]["limit"] == "stories"

    # The control plane starts again. Nothing is announced or applied a second time:
    # S3's gate is still the one thing waiting, and the policy's approvals are as they
    # were (S6-3.6).
    before = await world.events()
    await world.features.start()
    await world.features.reconcile(PROJECT)
    [still] = await world.stories.inbox(PROJECT)
    assert (still.gate_id, still.manifest_digest) == (waiting.gate_id, waiting.manifest_digest)
    since = (await world.events())[len(before) :]
    assert not [each for each in since if each.startswith(("gate.", "autonomy.", "story."))], since

    # What the policy decided can be read afterwards, by the gate's identity (S6-3.6).
    decided = await reading.gate(world.database, PROJECT, first["gate_id"])
    assert decided is not None and decided["story_id"] == "S1"
    assert (decided["decided_by"], decided["policy_revision"]) == ("relay/autonomy", 1)
    assert decided["manifest"]["assessment"]["verdict"] == "met"
    assert "calls" in decided["manifest"]["costs"]
    assert decided["manifest_digest"] == first["manifest_digest"]
    events = await world.events()
    assert events.count("autonomy.approved") == 2 and events.count("autonomy.limit_reached") == 1
    assert [each.split(".")[0] for each in events].count("question") == 2
