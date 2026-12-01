"""Slice 6, step 1: budgets. What a scope may use, as Relay measures it: calls always,
cost and tokens where they are known. A budget is exhausted in the transaction that
takes it to a limit, and its scope is then stopped as by a pause until it is raised."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from relay.application import budgets
from relay.application.budgets import BudgetRefused, Limits
from relay.application.closure import lock_gate
from relay.domain.story import ActionRefused
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    NOT_STARTED,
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
