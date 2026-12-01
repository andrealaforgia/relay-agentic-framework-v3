"""Slice 6, step 2: what a policy's limits on retries and cost count. A call counts
under the revision in force when it was admitted, once, by its identity."""

from __future__ import annotations

from typing import Any

from relay.application import autonomy
from relay.application.stories import set_autonomy
from relay.domain.story import HumanAction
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


async def on(calling: Calling, request: str, revision: int = 0, **limits: Any) -> None:  # noqa: F811
    receipt = await set_autonomy(
        calling.world.database,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER,
            request,
            "F1",
            "autonomy_on",
            {
                "stories": "5",
                **{
                    each: str(limits.get(each, "none"))
                    for each in ("hours", "cost_usd", "retries", "findings")
                },
                "revision": str(revision),
            },
        ),
    )
    assert receipt.disposition == "effective", receipt


async def standing(calling: Calling) -> tuple[dict[str, Any], dict[str, Any], tuple[bool, str]]:  # noqa: F811
    """The latest revision, what it has counted, and whether it would approve a gate
    whose verdict is met. Asked in a transaction that is then undone: asking ends nothing."""
    async with calling.world.database.connection() as connection:
        await connection.execute("BEGIN")
        policy = await autonomy.latest(connection, PROJECT, "F1")
        assert policy is not None
        counted = await autonomy.counted(connection, policy)
        would = (
            await autonomy.may_approve(connection, policy, "met")
            if policy["state"] == "on"
            else (False, policy["ended_because"])
        )
        await connection.execute("ROLLBACK")
    return autonomy.facts(policy), counted, would


async def test_a_gate_is_approved_under_a_cost_limit_only_if_every_calls_cost_is_known(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-3.4: unresolved is unknown; a priced call is known whatever its tokens lack; a
    call proved never to have started is known, and nought."""
    await on(calling, "a-1", cost_usd="50")
    worker = await calling.worker()
    assert (await standing(calling))[2] == (True, "")

    invocation = await calling.admitted(worker)
    policy, counted, would = await standing(calling)
    assert counted["calls_of_unknown_cost"] == 1
    assert would[0] is False and "have not ended" in would[1]
    assert await calling.invocations.record(invocation, UNCERTAIN) == "uncertain"
    assert (await standing(calling))[2][0] is False
    assert (await standing(calling))[0]["state"] == "on"  # not ended: the next gate may differ

    await calling.invocations.record(invocation, said(), retained=KEPT)
    _policy, counted, would = await standing(calling)
    assert counted["calls_of_unknown_cost"] == 0 and float(counted["cost_usd_known"]) > 0
    assert would == (True, "")


async def test_a_call_that_never_started_costs_nothing_and_that_is_known(
    calling: Calling,  # noqa: F811
) -> None:
    await on(calling, "a-1", cost_usd="50")
    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), NOT_STARTED)

    _, counted, would = await standing(calling)

    assert (counted["calls_of_unknown_cost"], float(counted["cost_usd_known"])) == (0, 0.0)
    assert counted["retries"] == 0 and would == (True, "")


async def test_the_last_failure_a_policy_allows_ends_it_where_it_is_recorded_and_once(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-1.8, S6-2.6: counted by the call's identity, against the revision that admitted
    it, naming both; and nothing against a later revision."""
    await on(calling, "a-1", retries=1)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)

    await calling.invocations.record(invocation, said("server_error.jsonl"))

    reached = await calling.world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert [
        (each["limit"], each["count"], each["reached_by"], each["revision"]) for each in reached
    ] == [("retries", 1, str(invocation), 1)]
    policy, counted, would = await standing(calling)
    assert (policy["state"], policy["ended_because"]) == ("ended", "limit reached: retries")

    # A new revision starts from nought: the earlier call is not its.
    await on(calling, "a-2", retries=1)
    policy, counted, would = await standing(calling)
    assert (policy["revision"], counted["retries"], would) == (2, 0, (True, ""))
    assert (
        len(
            await calling.world.column(
                "SELECT 1 FROM events WHERE event_type = 'autonomy.limit_reached'"
            )
        )
        == 1
    )
