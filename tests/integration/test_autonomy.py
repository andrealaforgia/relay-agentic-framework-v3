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


async def on(world: StoryWorld, request: str, revision: str = "0", **limits: Any) -> Receipt:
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
                "revision": revision,
            },
        ),
    )


async def off(world: StoryWorld, request: str, revision: str) -> Receipt:
    return await set_autonomy(
        world.database,
        PROJECT,
        HumanAction(PRODUCT_OWNER, request, "F1", "autonomy_off", {"revision": revision}),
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
    # The one story it was set for is spent: it is over there and then, and says so,
    # with no later gate needed to find it out (S6-S2-1.6).
    [policy] = await policies(world)
    assert (policy["stories_approved"], policy["state"]) == (1, "ended")
    [reached] = await world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert (reached["limit"], reached["count"]) == ("stories", 1)
    assert events.index("autonomy.approved") < events.index("autonomy.limit_reached")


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
    first = await on(world, "a-1", stories=2, hours="2")
    await delivered(world, "met")
    [before] = await policies(world)

    assert await on(world, "a-1", stories=2, hours="2") == first
    assert await policies(world) == [before] and before["stories_approved"] == 1

    assert (await on(world, "a-2", stories=1)).disposition == "stale"  # shown none: there is one
    fresh = await on(world, "a-3", revision="1:on", stories=3)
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
    assert (await off(world, "o-0", "7:on")).disposition == "stale"

    assert (await off(world, "o-1", "1:on")).disposition == "effective"
    await delivered(world, "met")

    assert await world.story("S1") is StoryState.AWAITING_APPROVAL
    [item] = await world.stories.inbox(PROJECT)
    assert "autonomy" not in item.manifest
    assert (await off(world, "o-2", "0")).disposition == "stale"
    # An opt-in shown before any of that, when there was no policy, is not of what there
    # is now, and does not undo the off (S6-S2-1.3).
    assert (await on(world, "a-old", stories=9)).disposition == "stale"
    assert [each["state"] for each in await policies(world)] == ["off"]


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


async def test_the_command_says_what_a_policy_will_do_and_a_gate_it_decided_can_be_read(
    world: StoryWorld,
) -> None:
    """S6-1.7, S6-2.5, S6-3.5, S6-3.6."""
    from types import SimpleNamespace

    from relay.cli import deciding, reading

    relay: Any = SimpleNamespace(
        pool=world.database,
        features=SimpleNamespace(
            autonomy=lambda project, action: set_autonomy(world.database, project, action)
        ),
    )
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    asked = "on|2|2|0.50|3|none"

    turning_on = await deciding.resolve(relay, PROJECT, "autonomy", "F1", asked)

    assert "approve up to 2 story(ies) without you" in turning_on.shown
    assert "The story after the last of them will be started" in turning_on.shown
    assert "one call with no price" in turning_on.shown and "not a bill" in turning_on.shown
    assert "a gate already waiting for you stays yours" in turning_on.shown
    receipt = await turning_on.carry_out("cli-1")
    assert receipt.disposition == "effective"
    for bad in ("on|0|none|none|none|none", "on|many|none|none|none|none", "sideways"):
        with pytest.raises(deciding.CannotDecide):
            await deciding.resolve(relay, PROJECT, "autonomy", "F1", bad)
    with pytest.raises(deciding.CannotDecide, match="no feature"):
        await deciding.resolve(relay, PROJECT, "autonomy", "F9", asked)

    # Sent again as typed it is that request; with another limit, another.
    again = await deciding.receipt_on_record(
        world.database, "cli-1", PROJECT, "autonomy", "F1", asked, None
    )
    assert again == receipt
    with pytest.raises(deciding.CannotDecide, match="something else"):
        await deciding.receipt_on_record(
            world.database, "cli-1", PROJECT, "autonomy", "F1", "on|3|2|0.50|3|none", None
        )
    replacing = await deciding.resolve(relay, PROJECT, "autonomy", "F1", "on|4|none|none|none|none")
    assert "This replaces revision 1" in replacing.shown and "not carried over" in replacing.shown
    # What is being given up, limit by limit (S6-S2-1.9).
    for left in (
        "stories:  2 of 2",
        "hours:    until ",
        "0 known used of 0.50",
        "retries:  0 counted of 3",
    ):
        assert left in replacing.shown, left

    shown = reading.autonomy_text(await reading.autonomy_of(world.database, PROJECT, None))
    assert "F1: ON" in shown and "stories   0 approved of 2" in shown
    assert "while there is one no gate is approved" in shown

    await delivered(world, "met")  # no call was made under it: its cost is known, and nought
    [said] = await world.column("SELECT payload FROM events WHERE event_type = 'autonomy.approved'")
    decided = await reading.gate(world.database, PROJECT, said["gate_id"])
    assert decided is not None
    assert (decided["state"], decided["outcome"]) == ("decided", "approved")
    assert (decided["decided_by"], decided["policy_revision"]) == ("relay/autonomy", 1)
    assert decided["manifest_digest"] == said["manifest_digest"]
    text = reading.gate_text(decided)
    assert "by relay/autonomy under revision 1 of the feature's autonomy policy" in text
    assert '"verdict": "met"' in text
    # However its identity is typed, and with the time the gate itself keeps (S6-S2-3.3).
    shouted = await reading.gate(world.database, PROJECT, said["gate_id"].upper())
    assert shouted == decided and decided["decided_at"] is not None
    [kept] = await world.column("SELECT decided_at FROM gates WHERE decided_under IS NOT NULL")
    assert decided["decided_at"] == kept.isoformat()
    assert await reading.gate(world.database, PROJECT, "not-a-gate") is None
    assert await reading.gate(world.database, "another", said["gate_id"]) is None

    turning_off = await deciding.resolve(relay, PROJECT, "autonomy", "F1", "off")
    assert "has approved 1 of 2" in turning_off.shown
    assert (await turning_off.carry_out("cli-2")).disposition == "effective"
    with pytest.raises(deciding.CannotDecide, match="no autonomy policy is in force"):
        await deciding.resolve(relay, PROJECT, "autonomy", "F1", "off")


async def test_hours_passed_end_the_policy_whatever_the_verdict_and_the_gate_says_what_ended_it(
    world: StoryWorld,
) -> None:
    """S6-S2-1.6, S6-S2-1.7."""
    from relay.cli import reading

    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=3, hours="1")
    async with world.database.connection() as connection:
        await connection.execute("UPDATE autonomy_policies SET deadline = clock_timestamp()")
    shown = reading.autonomy_text(await reading.autonomy_of(world.database, PROJECT, "F1"))
    assert "ON, but its hours have passed" in shown

    await delivered(world, "inconclusive")

    [item] = await world.stories.inbox(PROJECT)
    told = item.manifest["autonomy"]
    assert "hour(s) have passed" in told["why_not"]
    ended_by = told["ended_by"]
    assert (ended_by["limit"], ended_by["count"], ended_by["reached_by"]) == ("hours", "1", None)
    assert (await policies(world))[0]["state"] == "ended"


async def test_a_gate_that_opens_after_a_limit_ended_the_policy_says_which_and_what_reached_it(
    world: StoryWorld,
) -> None:
    """S6-S2-1.7: the gate and the ledger say the same."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=3, findings=0)
    async with world.database.connection() as connection, connection.transaction():
        await autonomy.check_limits(connection, PROJECT, "F1", "findings", reached_by="F-one")

    await delivered(world, "met")

    [item] = await world.stories.inbox(PROJECT)
    told = item.manifest["autonomy"]
    assert (told["revision"], told["decides"]) == (1, False)
    assert told["why_not"] == "the policy ended: limit reached: findings"
    [reached] = await world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    said = ("limit", "count", "reached_by", "counted_when_it_ended")
    assert told["ended_by"] == {each: reached[each] for each in said}
    assert (reached["limit"], reached["count"], reached["reached_by"]) == ("findings", 0, "F-one")
    assert reached["counted_when_it_ended"]["findings"] == 0


def test_an_assessment_asked_for_before_there_was_a_verdict_is_still_taken() -> None:
    """S6-S2-1.4: its statement is kept and its gate is the person's. A verdict that is
    given must be one."""
    from relay.application.authoring import AssessTask

    check = AssessTask._problem_with_delivered
    assert check(None, {"statement": "it shows 120"}) is None  # type: ignore[arg-type]
    assert check(None, {"statement": "it shows 120", "verdict": "met"}) is None  # type: ignore[arg-type]
    assert check(None, {"statement": "it shows 120", "verdict": "yes"}) is not None  # type: ignore[arg-type]
    assert check(None, {"statement": " ", "verdict": "met"}) is not None  # type: ignore[arg-type]
    assert AssessTask.delivered["required"] == ["statement", "verdict"]


async def test_a_policy_whose_hours_had_passed_is_ended_for_them_before_it_is_replaced_or_off(
    world: StoryWorld,
) -> None:
    """S6-S2-3.2: the ledger says it ran out, and then what was set after it."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=2, hours="1")
    async with world.database.connection() as connection:
        await connection.execute("UPDATE autonomy_policies SET deadline = clock_timestamp()")

    assert (
        await on(world, "a-2", revision="1:on", stories=2, hours="1")
    ).disposition == "effective"

    first, second = await policies(world)
    assert (first["state"], first["ended_because"]) == ("ended", "limit reached: hours")
    assert second["state"] == "on"
    events = await world.events()
    assert events.index("autonomy.limit_reached") < len(events) - 1 - events[::-1].index(
        "autonomy.changed"
    )
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE autonomy_policies SET deadline = clock_timestamp() WHERE state = 'on'"
        )
    assert (await off(world, "o-1", "2:on")).disposition == "effective"
    assert [each["ended_because"] for each in await policies(world)] == ["limit reached: hours"] * 2
    assert (await world.events()).count("autonomy.changed") == 2  # the two opt-ins


async def test_a_deadline_that_could_not_be_read_back_is_refused(world: StoryWorld) -> None:
    """S6-S2-3.4."""
    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    with pytest.raises(ActionRefused, match="at most"):
        await on(world, "a-1", stories=1, hours="100000000")
    assert await policies(world) == []


async def test_a_story_gate_keeps_the_costs_it_was_decided_on_and_costs_by_story_has_them_now(
    world: StoryWorld,
) -> None:
    """S6-1.9: frozen with the gate, the story's own apart from its feature's."""
    from relay.application.usage import story_usage

    gate, _ = await at_the_story_gate(world)

    [item] = await world.stories.inbox(PROJECT)
    frozen = item.manifest["costs"]
    assert item.gate_id == gate and frozen["as_of"] == "when this gate opened"
    assert (frozen["story"], frozen["feature"]) == ("S1", "F1")
    assert "calls" in frozen and "calls" in frozen["of_the_feature_and_no_story"]
    now = await story_usage(world.database, PROJECT, "S1")
    assert now["calls"] == frozen["calls"]
    with pytest.raises(LookupError, match="no story"):
        await story_usage(world.database, PROJECT, "S9")
