"""Slice 6, step 1: budgets. What a scope may use, as Relay measures it: calls always,
cost and tokens where they are known. A budget is exhausted in the transaction that
takes it to a limit, and its scope is then stopped as by a pause until it is raised."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from relay.application import budgets, conversations
from relay.application.budgets import BudgetRefused, Limits
from relay.application.closure import lock_gate
from relay.application.inbox import Inbox
from relay.domain.story import ActionRefused, HumanAction
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    NOT_STARTED,
    UNCERTAIN,
    Calling,
    calling,
    said,
)
from tests.integration.trunk_world import PROJECT


async def budget(on: Calling, scope: str, scope_id: str = "", **limits: Any) -> dict[str, Any]:
    async with on.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        return await budgets.set_limits(
            connection, PROJECT, scope, scope_id, Limits(**limits), "product-owner"
        )


async def standing(on: Calling) -> list[dict[str, Any]]:
    async with on.world.database.connection() as connection:
        return await budgets.of_project(connection, PROJECT)


async def occasion(on: Calling) -> str:
    """The exhaustion the one budget that is used up is in."""
    [found] = await on.world.column(
        "SELECT occasion_id::text FROM budgets WHERE occasion_id IS NOT NULL"
    )
    return str(found)


async def events(on: Calling, kind: str) -> list[Any]:
    return await on.world.column(
        f"SELECT payload FROM events WHERE event_type = '{kind}' ORDER BY sequence"
    )


async def test_the_last_call_a_budget_allows_is_admitted_and_its_scope_stops_with_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.2: exhausted when it is reached, not when something is refused. The call's
    result is recorded with its use, and held: nothing is applied under the stop."""
    await budget(calling, "feature", "F1", calls=1)
    worker = await calling.worker()

    invocation = await calling.admitted(worker)

    [now] = await standing(calling)
    assert now["exhausted"] and now["reached"] == ["calls"]
    [exhausted] = await events(calling, "budget.exhausted")
    assert exhausted["scope"] == "feature" and exhausted["scope_id"] == "F1"
    assert await calling.invocations.record(invocation, said(), retained=KEPT) == "returned"
    assert await calling.invocations.apply(invocation, worker) == "held"
    assert calling.applying.ran == []
    [now] = await standing(calling)
    assert Decimal(now["used"]["cost_usd_known"]) > 0 and now["used"]["tokens_known"] > 0


async def test_a_raise_keeps_what_was_used_and_what_was_held_is_applied_once(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.1: with 1 of 1 used, raising to 3 leaves 2, and lifts the stop."""
    await budget(calling, "feature", "F1", calls=1)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said(), retained=KEPT)

    raised = await budget(calling, "feature", "F1", calls=3)

    assert not raised["exhausted"] and raised["used"]["calls"] == 1 and raised["revision"] == 2
    [lifted] = await events(calling, "budget.available")
    assert lifted["how"] == "raised"
    assert await calling.invocations.apply(invocation, worker) == "applied"
    assert calling.applying.ran == ["first:1", "second:1"]


async def test_use_that_takes_a_budget_to_its_limit_stops_it_where_it_is_recorded(
    calling: Calling,  # noqa: F811
) -> None:
    await budget(calling, "feature", "F1", calls=10, cost_usd=Decimal("0.000001"))
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    assert not (await standing(calling))[0]["exhausted"]

    await calling.invocations.record(invocation, said(), retained=KEPT)

    [now] = await standing(calling)
    assert now["exhausted"] and now["reached"] == ["cost"]
    assert await calling.invocations.apply(invocation, worker) == "held"


async def test_a_call_with_no_price_is_said_to_have_none_and_one_never_started_used_nothing(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.3 and S6-3.4: unknown is never zero, and a proved non-launch is zero."""
    from tests.integration.test_calls_that_give_nothing import elapse

    await budget(calling, "project", calls=10, cost_usd=Decimal(5))
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), NOT_STARTED)
    [now] = await standing(calling)
    assert (now["used"]["calls"], now["used"]["calls_of_unknown_cost"]) == (1, 0)

    await elapse(calling)
    unpriced = said()
    unpriced.terminal.envelope.pop("total_cost_usd", None)  # type: ignore[union-attr]
    unpriced.terminal.envelope.pop("modelUsage", None)  # type: ignore[union-attr]
    unpriced.terminal.envelope.pop("usage", None)  # type: ignore[union-attr]
    await calling.invocations.record(await calling.admitted(worker), unpriced, retained=KEPT)

    [now] = await standing(calling)
    assert now["used"]["calls"] == 2
    assert now["used"]["calls_of_unknown_cost"] == 1
    assert now["used"]["calls_with_incomplete_tokens"] == 1


async def test_each_stop_is_its_own_and_raising_one_leaves_another(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.5: a story's budget and the project's, both reached by one call."""
    await budget(calling, "project", calls=1)
    await budget(calling, "story", "S1", calls=1)
    worker = await calling.worker()
    await calling.admitted(worker)
    assert [each["exhausted"] for each in await standing(calling)] == [True, True]

    await budget(calling, "story", "S1", calls=5)

    assert [(each["scope"], each["exhausted"]) for each in await standing(calling)] == [
        ("project", True),
        ("story", False),
    ]
    with pytest.raises(ActionRefused, match="the budget of the project is used up"):
        await calling.claimed(await calling.worker())


async def test_a_limit_set_at_or_below_what_is_used_exhausts_the_budget_there_and_then(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-3.1: nobody asks for another call; the change of limit is what stops it."""
    await budget(calling, "feature", "F1", calls=10)
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), said(), retained=KEPT)

    lowered = await budget(calling, "feature", "F1", calls=1)

    assert lowered["exhausted"] and lowered["reached"] == ["calls"]
    assert len(await events(calling, "budget.exhausted")) == 1


async def test_each_exhaustion_is_an_occasion_of_its_own(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-2.2: use 1 of 1, raise to 2, use the second: two occasions, two events. A
    further limit reached while one is open opens nothing new, and a raise that leaves a
    limit reached leaves the stop in force."""
    await budget(calling, "feature", "F1", calls=1, cost_usd=Decimal("0.000001"))
    worker = await calling.worker()
    first = await calling.admitted(worker)
    await calling.invocations.record(first, said(), problem="unusable")  # its cost counts
    assert len(await events(calling, "budget.exhausted")) == 1
    assert (await standing(calling))[0]["reached"] == ["calls", "cost"]

    still = await budget(calling, "feature", "F1", calls=2, cost_usd=Decimal("0.000001"))
    assert still["exhausted"] and still["reached"] == ["cost"]
    assert await events(calling, "budget.available") == []

    await budget(calling, "feature", "F1", calls=2, cost_usd=Decimal(100))
    assert not (await standing(calling))[0]["exhausted"]
    await calling.admitted(worker)  # the second of two

    assert (await standing(calling))[0]["reached"] == ["calls"]
    assert await calling.world.column("SELECT count(*) FROM budget_occasions") == [2]
    assert len(await events(calling, "budget.exhausted")) == 2


async def test_a_budget_needs_a_scope_that_exists_and_limits_that_make_sense(
    calling: Calling,  # noqa: F811
) -> None:
    with pytest.raises(BudgetRefused, match="there is no story S9"):
        await budget(calling, "story", "S9", calls=1)
    with pytest.raises(BudgetRefused, match="negative"):
        await budget(calling, "project", calls=-1)
    with pytest.raises(BudgetRefused, match="a project's, a feature's or a story's"):
        await budget(calling, "role", "qa", calls=1)


def asking(request: str, target: str, revision: int, calls: int, **more: Any) -> HumanAction:
    return HumanAction(
        PRODUCT_OWNER,
        request,
        target,
        "budget",
        {
            "calls": str(calls),
            "cost_usd": str(more.get("cost_usd", "none")),
            "tokens": str(more.get("tokens", "none")),
            "revision": str(revision),
            "occasion": str(more.get("occasion", "none")),
            "asked": f"{calls}",
            "as": "raise" if "occasion" in more else "budget",
        },
    )


async def test_a_budget_is_set_by_the_product_owner_held_to_what_was_shown_and_once(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.1 and S6-1.5: bound to the budget's revision as shown; replayed, it answers
    as before and changes nothing."""
    features = calling.world.features
    first = asking("b-1", "feature:F1", 0, 1)

    receipt = await features.budget(PROJECT, first)
    assert receipt.disposition == "effective" and "allows 1 call(s), 0 used" in receipt.outcome
    worker = await calling.worker()
    await calling.admitted(worker)

    # Shown before it was set: stale now.
    assert (await features.budget(PROJECT, asking("b-2", "feature:F1", 0, 9))).disposition == (
        "stale"
    )
    # Shown available, and used up since: not what was confirmed (S6-3.3).
    unseen = await features.budget(PROJECT, asking("b-3", "feature:F1", 1, 3))
    assert unseen.disposition == "stale" and "used up" in unseen.outcome
    raised = await features.budget(
        PROJECT, asking("b-4", "feature:F1", 1, 3, occasion=await occasion(calling))
    )
    assert "allows 3 call(s), 1 used" in raised.outcome
    again = await features.budget(PROJECT, first)  # the first request, sent again
    assert again == receipt
    assert (await standing(calling))[0]["limits"]["calls"] == 3


async def test_raising_the_budget_lets_the_pass_apply_what_was_held(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-3.2: lifting the stop is followed by the pass, as a resume is."""
    features = calling.world.features
    await features.budget(PROJECT, asking("b-1", "feature:F1", 0, 1))
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said(), retained=KEPT)
    await worker.stop()
    await calling.invocations.recover(PROJECT)
    assert await calling.states() == ["returned"] and calling.applying.ran == []

    await features.budget(
        PROJECT, asking("b-2", "feature:F1", 1, 5, occasion=await occasion(calling))
    )

    assert await calling.states() == ["applied"]
    assert calling.applying.ran == ["first:1", "second:1"]


async def test_cancelling_a_feature_retires_what_its_budgets_were_asking(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-3.3: the story's and the feature's occasions close; a raise prepared before is
    stale in effect, since nothing is stopped by them; the project's stop stays."""
    await budget(calling, "project", calls=1)
    await budget(calling, "feature", "F1", calls=1)
    await budget(calling, "story", "S1", calls=1)
    await calling.admitted(await calling.worker())
    assert [each["exhausted"] for each in await standing(calling)] == [True, True, True]

    await calling.world.close("cancel", reason="dropped")

    assert [(each["scope"], each["exhausted"]) for each in await standing(calling)] == [
        ("project", True),
        ("feature", False),
        ("story", False),
    ]
    closed = await calling.world.column(
        "SELECT closed_by FROM budget_occasions WHERE closed_at IS NOT NULL ORDER BY closed_by"
    )
    assert closed == ["its feature was cancelled"] * 2


async def test_late_use_after_a_cancel_counts_once_and_asks_only_where_something_can_resume(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-2.3: the call was admitted under the feature's budget and the project's. Its
    use arrives after the feature is cancelled, and takes both to their cost limits. The
    cancelled feature's budget asks nobody; the project's stops the project."""
    limit = Decimal("0.000001")
    await budget(calling, "project", calls=10, cost_usd=limit)
    await budget(calling, "feature", "F1", calls=10, cost_usd=limit)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.world.close("cancel", reason="dropped")

    await calling.invocations.record(invocation, said(), retained=KEPT)
    await calling.invocations.record(invocation, said(), retained=KEPT)  # said again

    project, feature = await standing(calling)
    assert project["exhausted"] and not feature["exhausted"]
    assert project["used"]["cost_usd_known"] == feature["used"]["cost_usd_known"]
    assert await calling.world.column("SELECT count(*) FROM budget_occasions") == [1]
    assert await calling.world.column("SELECT count(*) FROM budget_draws WHERE settled") == [2]


async def test_a_session_turn_is_a_call_of_the_projects_budget_and_is_refused_once_used_up(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.4 and S6-2.4: a turn draws on the project's budget where it begins. One
    already begun finishes, with its use counted; the next is refused, and so is a
    worker's claim."""
    pool = calling.world.database
    await budget(calling, "project", calls=1)
    talk = await conversations.open_conversation(pool, PROJECT)

    turn = await conversations.begin_turn(pool, talk, "what is waiting?", "claude-haiku-5-5")

    assert (await standing(calling))[0]["exhausted"]
    assert await conversations.settle_turn(
        pool, turn.turn_id, "applied", reply="nothing", estimated_cost_usd=Decimal("0.01")
    )
    assert (await standing(calling))[0]["used"]["cost_usd_known"] == "0.01"
    with pytest.raises(conversations.TurnRefused, match="relay budget set --whole-project"):
        await conversations.begin_turn(pool, talk, "and then?", "claude-haiku-5-5")
    with pytest.raises(ActionRefused, match="the budget of the project is used up"):
        await calling.claimed(await calling.worker())
    assert await calling.world.column("SELECT count(*) FROM conversation_turns") == [1]


async def test_a_session_and_a_worker_cannot_both_have_the_projects_last_call(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.4: raced. One of the two is admitted."""
    import asyncio

    pool = calling.world.database
    await budget(calling, "project", calls=1)
    talk = await conversations.open_conversation(pool, PROJECT)
    worker = await calling.worker()

    async def by_the_worker() -> bool:
        assignment, grant = await calling.claimed(worker)
        admission = await calling.invocations.admit(
            worker, assignment, grant, await calling.prepared()
        )
        return admission.outcome == "admitted"

    async def by_the_session() -> bool:
        await conversations.begin_turn(pool, talk, "what is waiting?", "claude-haiku-5-5")
        return True

    won = await asyncio.gather(by_the_worker(), by_the_session(), return_exceptions=True)

    assert sum(1 for each in won if each is True) == 1
    assert (await standing(calling))[0]["used"]["calls"] == 1


async def test_a_budget_used_up_is_in_the_inbox_with_what_can_be_done_for_its_scope(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.5: one item per occasion, saying what the figures are and what each choice
    does for a scope of its kind."""
    await budget(calling, "project", calls=1)
    await budget(calling, "story", "S1", calls=1)
    await calling.admitted(await calling.worker())

    items = [
        each
        for each in await Inbox(calling.world.database).items(PROJECT)
        if each.kind == "budget_used_up"
    ]

    assert sorted(each.evidence["of"] for each in items) == ["story S1", "the project"]
    [of_the_story] = [each for each in items if each.evidence["of"] == "story S1"]
    [of_the_project] = [each for each in items if each.evidence["of"] == "the project"]
    assert of_the_story.feature_id == "F1" and of_the_project.feature_id is None
    assert "not a bill" in of_the_story.evidence["what_the_figures_are"]
    assert of_the_story.actions == ("raise",) and of_the_story.evidence["scope"] == "story:S1"
    assert any("relay budget raise" in each for each in of_the_story.evidence["what_can_be_done"])
    assert any("relay cancel" in each for each in of_the_story.evidence["what_can_be_done"])
    assert not any("relay cancel" in each for each in of_the_project.evidence["what_can_be_done"])
    assert of_the_project.evidence["scope"] == "project"

    await budget(calling, "story", "S1", calls=5)
    left = [
        each.evidence["of"]
        for each in await Inbox(calling.world.database).items(PROJECT)
        if each.kind == "budget_used_up"
    ]
    assert left == ["the project"]


def commanding(calling: Calling) -> Any:  # noqa: F811
    from types import SimpleNamespace

    return SimpleNamespace(pool=calling.world.database, features=calling.world.features)


async def test_the_command_shows_what_a_budget_is_before_it_is_confirmed_and_sets_it(
    calling: Calling,  # noqa: F811
) -> None:
    """The preview says what the figures are, what is used already, and when the change
    would itself stop the scope, by whichever limit (S6-3.1, S6-S1-1.5). A limit not
    named stays as it is (S6-S1-1.4)."""
    from relay.cli import deciding, reading

    relay = commanding(calling)
    first = await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "2|1.50|keep")
    assert "set the budget of feature F1" in first.shown and "not a bill" in first.shown
    assert (await first.carry_out("cli-1")).disposition == "effective"
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), said(), retained=KEPT)

    lowering = await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "1|keep|keep")

    assert "(1 used)" in lowering.shown and "1.50 US dollars" in lowering.shown  # cost kept
    assert "reaches these limits (calls)" in lowering.shown
    assert "will be used up at once" in lowering.shown
    assert (await lowering.carry_out("cli-2")).outcome.endswith("its work is stopped")
    [now] = await standing(calling)
    assert Decimal(now["limits"]["cost_usd"]) == Decimal("1.50")
    text = reading.budgets_text([now])
    assert "feature F1: USED UP (calls): its work is stopped" in text and "calls   1 of 1" in text
    # Calls above what is used, and a cost at what is used: the cost is what stops it.
    by_cost = await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "9|0|keep")
    assert "reaches these limits (cost)" in by_cost.shown and "stays stopped" in by_cost.shown
    lifting = await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "9|none|keep")
    assert "This lifts the stop" in lifting.shown and "cost:   no limit" in lifting.shown


@pytest.mark.parametrize(
    "asked",
    [
        "many|none|none",
        "2147483648|none|none",
        "1|1,5|none",
        "1|NaN|none",
        "1|none|-3",
        "-1|keep|keep",
    ],
)
async def test_a_limit_that_cannot_be_held_is_refused_before_anything_is_asked(
    calling: Calling,  # noqa: F811
    asked: str,
) -> None:
    """S6-S1-1.9."""
    from relay.cli import deciding

    with pytest.raises(deciding.CannotDecide):
        await deciding.resolve(commanding(calling), PROJECT, "budget", "feature:F1", asked)


async def test_the_service_refuses_what_a_budget_cannot_hold(
    calling: Calling,  # noqa: F811
) -> None:
    with pytest.raises(BudgetRefused, match="at most"):
        await budget(calling, "feature", "F1", calls=2**31)
    with pytest.raises(BudgetRefused, match="cost"):
        await budget(calling, "feature", "F1", calls=1, cost_usd=Decimal("NaN"))


async def test_a_used_up_budget_is_raised_from_its_item_and_not_once_that_has_gone(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-3.3, S6-S1-1.4: a raise prepared from an item is of that exhaustion. Its
    feature cancelled meanwhile, it is stale when confirmed, and changes nothing."""
    from relay.cli import deciding

    relay = commanding(calling)
    await budget(calling, "story", "S1", calls=1, tokens=10**9)
    await calling.admitted(await calling.worker())
    [item] = [
        each
        for each in await Inbox(calling.world.database).items(PROJECT)
        if each.kind == "budget_used_up"
    ]
    handle = str(item.item_id)[:8]
    with pytest.raises(deciding.CannotDecide, match="used-up budget"):
        await deciding.resolve(relay, PROJECT, "raise", "nothing", "5|keep|keep")

    # A raise allows more of something and less of nothing (S6-S1-3.5).
    for lowering in ("0|keep|keep", "keep|keep|keep", "5|keep|10", "1|1|keep"):
        with pytest.raises(deciding.CannotDecide, match="a raise allows more"):
            await deciding.resolve(relay, PROJECT, "raise", handle, lowering)
    with pytest.raises(ActionRefused, match="a raise allows more"):
        await calling.world.features.budget(
            PROJECT, asking("r-0", "story:S1", 1, 0, tokens=10**9, occasion=item.item_id)
        )
    prepared = await deciding.resolve(relay, PROJECT, "raise", handle, "5|keep|keep")
    assert "This lifts the stop on the work of story S1" in prepared.shown
    await calling.world.features.close(
        PROJECT, HumanAction(PRODUCT_OWNER, "c-1", "F1", "cancel", {"reason": "enough"})
    )
    confirmed = await prepared.carry_out("r-1")

    assert confirmed.disposition == "stale"
    [now] = await standing(calling)
    assert now["limits"] == {"calls": 1, "cost_usd": None, "tokens": 10**9}
    # What a prepared raise keeps is the exhaustion's whole identity. Resolved by it after
    # the item has gone, it is still of that exhaustion, says it has ended, and is stale
    # (S6-S1-2.1, S6-S1-2.2).
    assert prepared.target_id == item.item_id
    later = await deciding.resolve(relay, PROJECT, "raise", prepared.target_id, "5|keep|keep")
    assert "has ended since" in later.shown and "lifts the stop" not in later.shown
    assert later.basis != prepared.basis  # stale before a passphrase is asked (S6-S1-3.4)
    assert (await later.carry_out("r-2")).disposition == "stale"
    assert (await standing(calling))[0]["limits"]["calls"] == 1
    # Sent again as it was typed, it is that request, answered as before; with another
    # limit it is a request for something else (S6-S1-1.3).
    again = await deciding.receipt_on_record(
        calling.world.database, "r-1", PROJECT, "raise", handle, "5|keep|keep", None
    )
    assert again == confirmed
    with pytest.raises(deciding.CannotDecide, match="something else"):
        await deciding.receipt_on_record(
            calling.world.database, "r-1", PROJECT, "raise", handle, "6|keep|keep", None
        )


async def test_a_budget_command_sent_again_is_answered_as_before_after_a_later_change(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S1-1.3."""
    from relay.cli import deciding

    relay, pool = commanding(calling), calling.world.database
    first = await (
        await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "2|none|keep")
    ).carry_out("cli-1")
    await (await deciding.resolve(relay, PROJECT, "budget", "feature:F1", "7|keep|keep")).carry_out(
        "cli-2"
    )

    again = await deciding.receipt_on_record(
        pool, "cli-1", PROJECT, "budget", "feature:F1", "2|none|keep", None
    )

    assert again == first and (await standing(calling))[0]["limits"]["calls"] == 7
    for target, asked in (("feature:F1", "3|none|keep"), ("story:F1", "2|none|keep")):
        with pytest.raises(deciding.CannotDecide, match="something else"):
            await deciding.receipt_on_record(pool, "cli-1", PROJECT, "budget", target, asked, None)


def test_a_partial_report_counts_for_what_it_says_and_a_bad_figure_for_nothing() -> None:
    """S6-S1-1.1, S6-S1-1.2."""
    partial = budgets.use_of([{"input_tokens": 150, "output_tokens": 10}], None, None)
    assert (partial.tokens, partial.tokens_complete, partial.cost_usd) == (160, False, None)
    whole = budgets.use_of(
        [{"input_tokens": 1, "output_tokens": 2, "cache_read_tokens": 3, "cache_write_tokens": 4}],
        Decimal("0.5"),
        None,
    )
    assert (whole.tokens, whole.tokens_complete, whole.cost_usd) == (10, True, Decimal("0.5"))
    codex = budgets.use_of(
        [{"provider_counters": {"input_tokens": 40, "reasoning": 2}}], None, None
    )
    assert (codex.tokens, codex.tokens_complete) == (0, False)
    assert codex.counters == {"input_tokens": 40, "reasoning": 2}
    bad = budgets.use_of(
        [{"input_tokens": -500, "output_tokens": 5, "provider_counters": {"x": -1}}],
        Decimal(-3),
        None,
    )
    assert (bad.tokens, bad.tokens_complete, bad.cost_usd, bad.counters) == (5, False, None, None)
    assert budgets.use_of(None, Decimal("Infinity"), None).cost_usd is None


async def test_what_was_reported_reaches_the_token_limit_and_nothing_reported_lifts_a_stop(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S1-1.1, S6-S1-1.2, S6-2.8: a partial report's tokens are enforced; a provider's
    own counters are shown and not added; only a person's change lifts a stop."""
    from relay.cli import reading

    await budget(calling, "feature", "F1", calls=10, tokens=100)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    partial = budgets.use_of(
        [{"input_tokens": 150, "output_tokens": 10}, {"provider_counters": {"reasoning": 7}}],
        None,
        None,
    )
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.settle(connection, invocation, partial)

    [now] = await standing(calling)
    assert now["exhausted"] and now["reached"] == ["tokens"]
    assert now["used"]["tokens_known"] == 160 and now["used"]["other_counters"] == {"reasoning": 7}
    assert now["used"]["calls_with_incomplete_tokens"] == 1
    text = reading.budgets_text([now])
    assert "tokens  160 known of 100" in text and "reasoning 7" in text

    # Use brought under the limit by anything but a person's change leaves it stopped.
    async with calling.world.database.connection() as connection, connection.transaction():
        await connection.execute("UPDATE budgets SET tokens_used = 0")
        row = await (await connection.execute("SELECT * FROM budgets")).fetchone()
        assert row is not None
        await budgets._settle_state(connection, row)
    assert (await standing(calling))[0]["exhausted"]
    assert await events(calling, "budget.available") == []


async def test_a_call_not_known_to_have_ended_is_shown_apart_from_one_with_no_price(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S1-1.6."""
    from relay.cli import reading

    await budget(calling, "feature", "F1", calls=10, cost_usd=Decimal(50))
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    assert await calling.invocations.record(invocation, UNCERTAIN) == "uncertain"

    [now] = await standing(calling)
    assert now["calls_unresolved"] == 1 and now["used"]["calls_of_unknown_cost"] == 0
    assert "1 of them not yet known to have ended" in reading.budgets_text([now])

    await calling.invocations.record(invocation, said(), retained=KEPT)
    [known] = await standing(calling)
    assert known["calls_unresolved"] == 0 and known["used"]["calls_of_unknown_cost"] == 0


async def test_a_budgets_stop_takes_back_a_grant_that_has_had_no_effect_and_no_other(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S1-1.8: as a pause does. The call admitted on the last slot keeps its grant."""
    worker = await calling.worker()
    await calling.claimed(worker)

    await budget(calling, "feature", "F1", calls=0)

    assert await calling.world.column("SELECT state FROM assignments WHERE state = 'granted'") == []
    assert len(await events(calling, "assignment.grant_revoked")) == 1

    await budget(calling, "feature", "F1", calls=1)
    await calling.admitted(worker)  # the last call: the stop is set with it
    assert (await standing(calling))[0]["exhausted"]
    assert len(await events(calling, "assignment.grant_revoked")) == 1
    assert (
        len(
            await calling.world.column(
                "SELECT 1 FROM assignments WHERE state = 'granted' AND first_effect_at IS NOT NULL"
            )
        )
        == 1
    )


async def test_status_says_which_work_a_budget_has_stopped(
    calling: Calling,  # noqa: F811
) -> None:
    from relay.cli import reading

    await budget(calling, "project", calls=1)
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), NOT_STARTED)

    facts = await reading.status(calling.world.database, PROJECT)

    [build] = [each for each in facts["owed"] if each["work"] == "build"]
    assert build["state"].startswith("stopped: the budget of the project is used up")


async def test_a_calls_use_is_added_once_and_only_when_its_end_is_known(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-2.3: an uncertain call adds nothing, and is not a call of unknown cost; its
    late result adds what it used. Offered again, its use is not added again."""
    await budget(calling, "feature", "F1", calls=10, cost_usd=Decimal(50))
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    assert await calling.invocations.record(invocation, UNCERTAIN) == "uncertain"

    [now] = await standing(calling)
    assert now["used"]["calls"] == 1 and now["used"]["calls_of_unknown_cost"] == 0
    assert Decimal(now["used"]["cost_usd_known"]) == 0

    await calling.invocations.record(invocation, said(), retained=KEPT)
    [known] = await standing(calling)
    assert Decimal(known["used"]["cost_usd_known"]) > 0
    assert known["used"]["calls_of_unknown_cost"] == 0

    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.settle(connection, invocation, budgets.Use(Decimal(9), 9))
    assert await standing(calling) == [known]


async def test_a_raise_sent_again_is_answered_only_for_the_exhaustion_it_was_of(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S1-2.3: two exhaustions of one budget. The first raise's request, sent with
    the second's item, is a request for something else; and a `set` is not a `raise`."""
    from relay.cli import deciding

    relay, pool = commanding(calling), calling.world.database
    await budget(calling, "project", calls=0)
    first = await occasion(calling)
    raised = await (
        await deciding.resolve(relay, PROJECT, "raise", first, "1|keep|keep")
    ).carry_out("r-1")
    assert raised.disposition == "effective"
    await calling.admitted(await calling.worker())  # the one call: used up again
    second = await occasion(calling)
    assert second != first

    assert (
        await deciding.receipt_on_record(pool, "r-1", PROJECT, "raise", first, "1|keep|keep", None)
        == raised
    )
    for verb, target in (("raise", second), ("budget", "project")):
        with pytest.raises(deciding.CannotDecide, match="something else"):
            await deciding.receipt_on_record(
                pool, "r-1", PROJECT, verb, target, "1|keep|keep", None
            )
    assert (await standing(calling))[0]["exhausted"]


def test_a_figure_that_cannot_be_does_not_hide_an_estimate_that_can() -> None:
    """S6-S1-2.5."""
    assert budgets.use_of(None, Decimal(-1), Decimal("0.0012")).cost_usd == Decimal("0.0012")
    assert budgets.use_of(None, Decimal(2), Decimal("0.0012")).cost_usd == Decimal(2)
    assert budgets.use_of(None, Decimal(-1), Decimal("NaN")).cost_usd is None


def test_what_the_whole_call_reports_beyond_its_breakdown_is_counted_once() -> None:
    """S6-S1-2.6: from the terminal envelope to what a budget adds."""
    from dataclasses import asdict

    from relay.providers.stream import Terminal

    def tokens(envelope: dict[str, Any]) -> int:
        return budgets.use_of(
            [asdict(each) for each in Terminal(envelope).usage], None, None
        ).tokens

    whole = {"input_tokens": 150, "output_tokens": 10}
    assert tokens({"usage": whole, "modelUsage": {"m": {"outputTokens": 10}}}) == 160
    assert (
        tokens({"usage": whole, "modelUsage": {"m": {"inputTokens": 150, "outputTokens": 10}}})
        == 160
    )
    # A breakdown that accounts for more than the whole says (other models' work) stands.
    assert (
        tokens({"usage": whole, "modelUsage": {"m": {"inputTokens": 400, "outputTokens": 30}}})
        == 430
    )


def test_a_call_known_in_full_stays_so_when_only_which_model_is_unknown() -> None:
    """S6-S1-3.2, S6-S1-3.3: from the envelope to a budget's use and to `relay costs`."""
    from dataclasses import asdict

    from relay.application.usage import _totals
    from relay.providers.stream import Terminal

    whole = {
        "input_tokens": 150,
        "output_tokens": 10,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }

    def lines(model: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            asdict(each) for each in Terminal({"usage": whole, "modelUsage": {"m": model}}).usage
        ]

    accounted = {
        "inputTokens": 100,
        "outputTokens": 10,
        "cacheReadInputTokens": 0,
        "cacheCreationInputTokens": 0,
    }
    use = budgets.use_of(lines(accounted), None, None)
    assert (use.tokens, use.tokens_complete) == (160, True)
    # A counter that cannot be is no part of what is accounted for, and swells nothing.
    bad = budgets.use_of(lines(accounted | {"inputTokens": -50}), None, None)
    assert (bad.tokens, bad.tokens_complete) == (160, True)
    shown = _totals(
        [{"usage": lines(accounted), "estimated_cost_usd": None, "price_table": None,
          "provider_cost_usd": None}]
    )  # fmt: skip
    assert (shown["input_tokens"], shown["output_tokens"]) == (150, 10)
    assert (shown["cache_read_tokens"], shown["cache_write_tokens"]) == (0, 0)
