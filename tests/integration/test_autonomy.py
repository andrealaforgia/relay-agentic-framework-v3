"""Slice 6, step 2: bounded autonomy. A feature's policy, set by the Product Owner,
approves story gates as they open, on the Analyst's verdict and within its limits. It
decides nothing else, and nothing already handed to a person."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import autonomy
from relay.application.stories import set_autonomy
from relay.domain.story import ActionRefused, HumanAction, Receipt, StoryState
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.story_world import GREETS, STANDARD_RATE, StoryWorld, at_the_story_gate
from tests.integration.trunk_world import PROJECT


@pytest.fixture
async def world(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> StoryWorld:
    world = StoryWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return world


async def on(world: StoryWorld, request: str, revision: int = 0, **limits: Any) -> Receipt:
    return await set_autonomy(
        world.database,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER,
            request,
            "F1",
            "autonomy_on",
            {
                "stories": str(limits.get("stories", 1)),
                **{
                    each: str(limits.get(each, "none"))
                    for each in ("hours", "cost_usd", "retries", "findings")
                },
                "revision": str(revision),
            },
        ),
    )


async def off(world: StoryWorld, request: str, revision: int) -> Receipt:
    return await set_autonomy(
        world.database,
        PROJECT,
        HumanAction(PRODUCT_OWNER, request, "F1", "autonomy_off", {"revision": str(revision)}),
    )


async def delivered(world: StoryWorld, verdict: str | None) -> None:
    """Story 1 of two: delivered, sealed and assessed with this verdict."""
    await world.deliver("B1")
    await world.seal()
    await world.assess("B1 shows 120 for 100, as the story asks", verdict=verdict)


async def policies(world: StoryWorld) -> list[dict[str, Any]]:
    async with world.database.connection() as connection:
        rows = await (
            await connection.execute("SELECT * FROM autonomy_policies ORDER BY revision")
        ).fetchall()
    return [autonomy.facts(each) for each in rows]


async def test_a_story_whose_verdict_is_met_is_approved_under_the_policy_and_the_next_released(
    world: StoryWorld,
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    assert (await on(world, "a-1", stories=1)).disposition == "effective"

    await delivered(world, "met")

    assert await world.story("S1") is StoryState.APPROVED
    assert await world.story("S2") is StoryState.RELEASED
    assert await world.stories.inbox(PROJECT) == []
    events = await world.events()
    # The roadmap's approval, by the person, and the story's, by the policy.
    assert events.count("autonomy.approved") == 1 and events.count("gate.approved") == 2
    assert events.count("story.gate_opened") == 1
    # Nobody was told to look at a gate that is not theirs: the one notice is the roadmap's.
    assert await world.column(
        "SELECT envelope->'payload'->>'kind' FROM outbox "
        "WHERE envelope->>'event_type' = 'approval.requested'"
    ) == ["roadmap"]
    [said] = await world.column("SELECT payload FROM events WHERE event_type = 'autonomy.approved'")
    [gate] = await world.column(
        "SELECT gate_id::text FROM gates WHERE kind = 'story' AND state = 'decided' "
        "AND outcome = 'approved' AND decided_by = 'relay/autonomy' AND decided_under IS NOT NULL"
    )
    assert said["gate_id"] == gate and said["policy_revision"] == 1
    assert (said["stories_approved"], said["of"]) == (1, 1)
    [manifest] = await world.column(f"SELECT manifest FROM gates WHERE gate_id = '{gate}'")
    assert manifest["assessment"]["verdict"] == "met"
    assert manifest["autonomy"]["decides"] is True and manifest["autonomy"]["revision"] == 1
    [policy] = await policies(world)
    assert policy["stories_approved"] == 1 and policy["state"] == "on"


@pytest.mark.parametrize("verdict", ["not_met", "inconclusive", None])
async def test_any_other_verdict_leaves_the_gate_with_the_person_who_is_told_why(
    world: StoryWorld, verdict: str | None
) -> None:
    """S6-1.6: every behaviour integrated, and still the person's."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=2)

    await delivered(world, verdict)

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    [item] = await world.stories.inbox(PROJECT)
    assert item.manifest["autonomy"]["decides"] is False
    assert (verdict or "no verdict") in item.manifest["autonomy"]["why_not"]
    assert "autonomy.approved" not in await world.events()
    assert (await policies(world))[0]["stories_approved"] == 0
    assert (await world.decide(item.gate_id)).disposition == "effective"  # theirs to decide


async def test_a_gate_already_with_a_person_stays_theirs_when_a_policy_is_set(
    world: StoryWorld,
) -> None:
    """S6-1.7."""
    gate, _ = await at_the_story_gate(world)

    await on(world, "a-1", stories=5)

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    assert [each.gate_id for each in await world.stories.inbox(PROJECT)] == [gate]


async def test_an_opt_in_sent_again_renews_nothing_and_a_fresh_one_is_a_new_revision(
    world: StoryWorld,
) -> None:
    """S6-3.5."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    first = await on(world, "a-1", stories=1, hours="2")
    await delivered(world, "met")
    [before] = await policies(world)

    assert await on(world, "a-1", stories=1, hours="2") == first
    assert await policies(world) == [before] and before["stories_approved"] == 1

    assert (await on(world, "a-2", stories=1)).disposition == "stale"  # shown none: there is one
    fresh = await on(world, "a-3", revision=1, stories=3)
    assert "revision 2" in fresh.outcome
    replaced, now = await policies(world)
    assert (replaced["state"], replaced["ended_because"]) == ("off", "replaced")
    assert (now["revision"], now["stories_approved"], now["deadline"]) == (2, 0, None)
    assert (await world.events()).count("autonomy.changed") == 2


async def test_turned_off_the_next_gate_waits_and_a_stale_or_empty_off_changes_nothing(
    world: StoryWorld,
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=2)
    assert (await off(world, "o-0", 7)).disposition == "stale"

    assert (await off(world, "o-1", 1)).disposition == "effective"
    await delivered(world, "met")

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    [item] = await world.stories.inbox(PROJECT)
    assert "autonomy" not in item.manifest
    assert (await off(world, "o-2", 0)).disposition == "stale"


@pytest.mark.parametrize(
    ("limit", "spend", "said"),
    [
        (
            "hours",
            "UPDATE autonomy_policies SET deadline = clock_timestamp()",
            "hour(s) have passed",
        ),
        ("stories", "UPDATE autonomy_policies SET stories_approved = stories_limit", "was set for"),
    ],
)
async def test_a_limit_reached_ends_the_policy_and_the_gate_is_the_persons(
    world: StoryWorld, limit: str, spend: str, said: str
) -> None:
    """An approval that finds the deadline passed, after its locks, does not happen
    (S6-3.5); nor one beyond the count of stories."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=1, hours="1")
    async with world.database.connection() as connection:
        await connection.execute(spend)

    await delivered(world, "met")

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    [item] = await world.stories.inbox(PROJECT)
    assert said in item.manifest["autonomy"]["why_not"]
    [reached] = await world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert reached["limit"] == limit and reached["revision"] == 1
    [policy] = await policies(world)
    assert (policy["state"], policy["ended_because"]) == ("ended", f"limit reached: {limit}")


async def test_a_policy_that_cannot_be_is_refused_and_one_for_no_feature(
    world: StoryWorld,
) -> None:
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    for limits in ({"stories": 0}, {"hours": "0"}, {"cost_usd": "NaN"}, {"retries": -1}):
        with pytest.raises(ActionRefused):
            await on(world, "bad", **limits)
    with pytest.raises(ActionRefused, match="no feature"):
        await set_autonomy(
            world.database,
            PROJECT,
            HumanAction(PRODUCT_OWNER, "x", "F9", "autonomy_off", {"revision": "0"}),
        )
    assert await policies(world) == []
