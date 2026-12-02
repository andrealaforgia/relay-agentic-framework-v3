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


async def on(calling: Calling, request: str, revision: str = "0", **limits: Any) -> None:  # noqa: F811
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
                "revision": revision,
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
    _, counted, would = await standing(calling)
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
    # It could not be launched: it cost nothing, and it is a call that gave nothing.
    assert counted["retries"] == 1 and would == (True, "")


async def test_a_launch_that_failed_is_a_retry_and_an_orderly_stop_is_not(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S2-1.2: by the classification the recorder itself uses."""
    from relay.application.invocations import STOPPED_BEFORE_THE_CALL
    from relay.providers.claude import Outcome, ProviderResult

    await on(calling, "a-1", retries=1)
    worker = await calling.worker()
    stopped = await calling.admitted(worker)
    await calling.invocations.record(
        stopped, ProviderResult(Outcome.NOT_STARTED, reason=f"{STOPPED_BEFORE_THE_CALL}: told to")
    )
    policy, counted, _ = await standing(calling)
    assert (policy["state"], counted["retries"]) == ("on", 0)

    await calling.waited()
    failed = await calling.admitted(worker)
    await calling.invocations.record(failed, NOT_STARTED)

    reached = await calling.world.column(
        "SELECT payload->>'reached_by' FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert reached == [str(failed)]


async def test_a_charge_that_cannot_be_gives_no_headroom_under_a_cost_limit(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S2-1.1: the figure a budget would use for the same call. A negative charge
    with a valid estimate is the estimate; with none, the cost is unknown."""
    await on(calling, "a-1", cost_usd="0.001")
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said(), retained=KEPT)
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE invocations SET provider_cost_usd = -1, estimated_cost_usd = 0.0012"
        )

    _, counted, would = await standing(calling)
    assert counted["cost_usd_known"] == "0.0012" and counted["calls_of_unknown_cost"] == 0
    assert would[0] is False and "at or over its limit" in would[1]

    async with calling.world.database.connection() as connection:
        await connection.execute("UPDATE invocations SET estimated_cost_usd = NULL")
    _, counted, would = await standing(calling)
    assert counted["calls_of_unknown_cost"] == 1 and "cannot be known" in would[1]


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
    await on(calling, "a-2", revision="1:ended", retries=1)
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


async def test_what_is_known_at_the_limit_ends_the_policy_whatever_is_not_known(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S2-2.5: no cost is negative, so a known subtotal at the limit is the limit
    reached. Below it, a call of unknown cost hands the gate over and ends nothing."""
    await on(calling, "a-1", cost_usd="0.01")
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    await calling.invocations.record(invocation, said("server_error.jsonl"))
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE invocations SET provider_cost_usd = 0.02, estimated_cost_usd = NULL"
        )
    await calling.waited()
    await calling.admitted(worker)  # in flight: of unknown cost

    _, counted, would = await standing(calling)

    assert counted["calls_of_unknown_cost"] == 1
    assert would[0] is False and "at or over its limit" in would[1]


async def test_a_failure_after_the_policy_ended_does_not_change_what_ended_it(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S2-2.6, S6-S2-2.7: the count kept with the event is as it was then; and a
    policy whose hours had passed is ended by its hours, not by the failure that found it."""
    await on(calling, "a-1", retries=1, hours="1")
    worker = await calling.worker()
    first = await calling.admitted(worker)
    await calling.invocations.record(first, said("server_error.jsonl"))
    [reached] = await calling.world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert (reached["limit"], reached["counted_when_it_ended"]["retries"]) == ("retries", 1)
    async with calling.world.database.connection() as connection:
        # Another call of that revision fails afterwards.
        await connection.execute("UPDATE invocations SET autonomy_failure = false")
        await autonomy.failed(connection, first)
    assert (
        len(
            await calling.world.column(
                "SELECT 1 FROM events WHERE event_type = 'autonomy.limit_reached'"
            )
        )
        == 1
    )

    await on(calling, "a-2", revision="1:ended", retries=5, hours="1")
    async with calling.world.database.connection() as connection:
        await connection.execute(
            "UPDATE autonomy_policies SET deadline = clock_timestamp() WHERE state = 'on'"
        )
    await calling.waited()
    late = await calling.admitted(worker)
    await calling.invocations.record(late, said("server_error.jsonl"))

    ended = await calling.world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached' ORDER BY sequence"
    )
    assert [(each["limit"], each["reached_by"]) for each in ended] == [
        ("retries", str(first)),
        ("hours", None),
    ]


async def test_a_cost_that_reaches_its_limit_ends_the_policy_where_it_is_recorded(
    calling: Calling,  # noqa: F811
) -> None:
    """S6-S2-3.1: one ending, for cost, naming the call; not for whatever fails next."""
    await on(calling, "a-1", cost_usd="0.000001", retries=1)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)

    await calling.invocations.record(invocation, said("server_error.jsonl"))

    ended = await calling.world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    # A failed call that was charged for reaches both limits at once: one ending, and it
    # is for cost, which is settled before any other limit.
    assert [each["limit"] for each in ended] == ["cost"]


async def test_a_priced_success_over_the_cost_limit_ends_the_policy_for_cost(
    calling: Calling,  # noqa: F811
) -> None:
    await on(calling, "a-1", cost_usd="0.000001", retries=5)
    worker = await calling.worker()
    invocation = await calling.admitted(worker)

    await calling.invocations.record(invocation, said(), retained=KEPT)

    [ended] = await calling.world.column(
        "SELECT payload FROM events WHERE event_type = 'autonomy.limit_reached'"
    )
    assert (ended["limit"], ended["reached_by"]) == ("cost", str(invocation))
    policy, _, _ = await standing(calling)
    assert policy["ended_because"] == "limit reached: cost"
