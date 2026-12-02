"""Slice 6, step 3: what a cancelled feature's calls used is counted, once, and nothing
of theirs is applied (S6-1.9, S6-2.3). In both orders: the reply after the cancel, and
the reply recorded before it and not yet applied."""

from __future__ import annotations

from typing import Any

import pytest

from relay.application.usage import live_usage
from relay.domain.story import HumanAction
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    KEPT,
    Calling,
    calling,
    said,
)
from tests.integration.trunk_world import PROJECT


async def cancel(calling: Calling) -> None:  # noqa: F811
    receipt = await calling.world.features.close(
        PROJECT, HumanAction(PRODUCT_OWNER, "c-1", "F1", "cancel", {"reason": "not wanted"})
    )
    assert receipt.disposition == "effective"


async def account(calling: Calling) -> dict[str, Any]:  # noqa: F811
    return await live_usage(calling.world.database, PROJECT, "F1")


@pytest.mark.parametrize("reply_first", [False, True])
async def test_a_call_of_a_cancelled_feature_is_paid_for_once_and_applied_never(
    calling: Calling,  # noqa: F811
    reply_first: bool,
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    before = await account(calling)
    assert before["calls_in_flight"] == 1

    if reply_first:
        await calling.invocations.record(invocation, said(), retained=KEPT)
        await cancel(calling)
    else:
        await cancel(calling)
        await calling.invocations.record(invocation, said(), retained=KEPT)
    await worker.stop()
    await calling.invocations.recover(PROJECT)
    await calling.world.features.reconcile(PROJECT)

    assert await calling.states() == ["overtaken"]
    assert calling.applying.ran == []
    after = await account(calling)
    assert (after["calls"], after["calls_in_flight"]) == (1, 0)
    assert after["input_tokens"] != "unknown" and after["input_tokens"] > 0
    # Recorded again, it adds nothing.
    await calling.invocations.record(invocation, said(), retained=KEPT)
    assert await account(calling) == after
    events = await calling.world.column("SELECT event_type FROM events ORDER BY sequence")
    # After the cancel: no gate, no approval, no work owed again.
    since = events[events.index("feature.cancelled") + 1 :]
    assert not [
        each
        for each in since
        if each.endswith("gate_opened") or each.startswith(("gate.", "story.released", "autonomy."))
    ], since
    assert (
        await calling.world.column("SELECT 1 FROM assignments WHERE state IN ('wanted', 'granted')")
        == []
    )


@pytest.mark.parametrize("reply_first", [False, True])
async def test_cancelling_retires_the_features_policy_and_a_late_charge_says_nothing_of_it(
    calling: Calling,  # noqa: F811
    reply_first: bool,
) -> None:
    """S6-S3-1.1: with a cost limit the late charge would reach. The project's budget
    still counts it, once."""
    from relay.application import budgets
    from relay.application.budgets import Limits
    from relay.application.closure import lock_gate
    from tests.integration.test_autonomy_calls import on

    await on(calling, "a-1", cost_usd="0.000001")
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "project", "", Limits(1), "product-owner")
    worker = await calling.worker()
    invocation = await calling.admitted(worker)

    if reply_first:
        await calling.invocations.record(invocation, said(), retained=KEPT)
        events = await calling.world.column("SELECT event_type FROM events ORDER BY sequence")
        assert events.count("autonomy.limit_reached") == 1  # in force then: it ended for cost
        await cancel(calling)
    else:
        await cancel(calling)
        await calling.invocations.record(invocation, said(), retained=KEPT)

    events = await calling.world.column("SELECT event_type FROM events ORDER BY sequence")
    since = events[events.index("feature.cancelled") + 1 :]
    assert not [each for each in since if each.startswith("autonomy.")], since
    assert (
        await calling.world.column("SELECT state FROM autonomy_policies WHERE state = 'on'") == []
    )
    if not reply_first:
        assert await calling.world.column("SELECT ended_because FROM autonomy_policies") == [
            "the feature was cancelled"
        ]
    async with calling.world.database.connection() as connection:
        [project] = await budgets.of_project(connection, PROJECT)
    assert project["used"]["calls"] == 1 and float(project["used"]["cost_usd_known"]) > 0
    assert project["exhausted"]  # the project's stop stands, whatever became of the feature


def test_an_account_tells_a_charge_that_covers_an_estimate_from_one_that_does_not() -> None:
    """S6-S3-1.2, S6-S3-1.3: call by call, by the budget's rule; and a figure of any size
    is shown."""
    from decimal import Decimal

    from relay.application.usage import _by_the_budgets_rule, _usd

    def call(charged: str | None, estimated: str | None) -> dict[str, Any]:
        return {
            "role": "builder",
            "state": "applied",
            "provider_cost_usd": None if charged is None else Decimal(charged),
            "estimated_cost_usd": None if estimated is None else Decimal(estimated),
        }

    apart = _by_the_budgets_rule([call(None, "0.01"), call("0.02", None)])
    covering = _by_the_budgets_rule([call("0.02", "0.01"), call(None, None)])
    from relay.application.usage import cost_text

    assert cost_text(apart) != cost_text(covering)  # in text as in JSON (S6-S3-2.3)
    assert "builder: 0.02 known; 1 of unknown cost" in "\n".join(cost_text(covering))
    # Exactly, however small or large (S6-S3-2.4); and what never started, by role
    # (S6-S3-2.5).
    tiny = _by_the_budgets_rule([call("0.000000004", None)])
    assert tiny["cost_usd_known"] == "0.000000004"
    wide = _by_the_budgets_rule([call("1e28", None), call("1", None)])
    assert wide["cost_usd_known"] == "1" + "0" * 27 + "1"
    vast = _by_the_budgets_rule([call("1" + "0" * 1999 + "1", None), call("0.5", None)])
    assert vast["cost_usd_known"] == "1" + "0" * 1999 + "1.5"  # (S6-S3-3.2)
    idle = _by_the_budgets_rule(
        [{**call(None, None), "state": "not_started"}, {**call(None, None), "role": "qa"}]
    )
    assert idle["by_role"]["builder"]["calls_that_never_started"] == 1
    assert idle["by_role"]["qa"] == {
        "cost_usd_known": "0",
        "calls_of_unknown_cost": 1,
        "calls_that_never_started": 0,
    }
    assert (apart["cost_usd_known"], apart["calls_of_unknown_cost"]) == ("0.03", 0)
    assert (covering["cost_usd_known"], covering["calls_of_unknown_cost"]) == ("0.02", 1)
    assert covering["by_role"]["builder"]["calls_of_unknown_cost"] == 1
    flying = _by_the_budgets_rule([{**call("5", None), "state": "intended"}])
    assert (flying["cost_usd_known"], flying["calls_of_unknown_cost"]) == ("0", 1)
    assert _usd(Decimal("1e100")) == "1" + "0" * 100
