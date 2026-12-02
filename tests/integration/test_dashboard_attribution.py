"""Slice 7, step 1: each ledger event is attributed from what was recorded at the time,
and a filter finds what concerns a worker's work, whoever acted (S7-1.4, S7-2.3, S7-3.2)."""

from __future__ import annotations

from typing import Any

from relay.application import assignments
from relay.application.closure import lock_gate
from relay.dashboard import reads
from relay.dashboard.reads import Filters
from tests.integration.test_invocations import (  # noqa: F401 - the fixture
    Calling,
    calling,
    said,
)
from tests.integration.trunk_world import PROJECT


async def found(calling: Calling, **narrowed: Any) -> list[dict[str, Any]]:  # noqa: F811
    async with calling.world.database.connection() as connection:
        return (await reads.ledger_window(connection, PROJECT, Filters(**narrowed)))["events"]


async def test_a_grant_lost_before_any_call_is_still_found_under_the_worker_who_lost_it(
    calling: Calling,  # noqa: F811
) -> None:
    """Worker A is granted the work and loses the grant; worker B makes the calls. Today
    the assignment names B."""
    first = await calling.worker()
    await calling.claimed(first)
    async with calling.world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await assignments.revoke_unstarted_grants(connection, PROJECT, "F1")
    second = await calling.worker()
    one = await calling.admitted(second)
    await calling.invocations.record(one, said("server_error.jsonl"))
    await calling.waited()
    two = await calling.admitted(second)

    async with calling.world.database.connection() as connection:
        choices = await reads.ledger_choices(connection, PROJECT)
    # It made no call, and can still be chosen (S7-S1-1.4).
    assert {str(first.worker_id), str(second.worker_id)} <= set(choices["worker"])
    of_the_first = await found(calling, worker=str(first.worker_id))
    of_the_second = await found(calling, worker=str(second.worker_id))

    assert [each["event"] for each in of_the_first] == [
        "assignment.granted",
        "assignment.grant_revoked",
    ]
    assert "assignment.grant_revoked" not in [each["event"] for each in of_the_second]
    # A retried assignment is two invocations of one feature delivery, each its own.
    for invocation in (one, two):
        own = await found(calling, invocation=str(invocation))
        assert own and {each["concerns"]["invocation"] for each in own} == {str(invocation)}
    assert not {each["sequence"] for each in await found(calling, invocation=str(one))} & {
        each["sequence"] for each in await found(calling, invocation=str(two))
    }
    # `invocation.intended` carries no provider: it is found by the call it names.
    by_provider = await found(calling, provider="claude", event="invocation.intended")
    assert len(by_provider) == 2
    assert {each["concerns"]["agent"] for each in by_provider} != {None}
    everything = await found(calling, feature="F1")
    sequences = [each["sequence"] for each in everything]
    assert sequences == sorted(set(sequences))  # each once
    assert {each["sequence"] for each in of_the_first + of_the_second} <= set(sequences)


async def test_a_persons_retry_concerns_the_workers_call_and_is_shown_as_the_persons_act(
    calling: Calling,  # noqa: F811
) -> None:
    worker = await calling.worker()
    invocation = await calling.admitted(worker)
    async with calling.world.database.connection() as connection, connection.transaction():
        from relay.persistence.ledger import append_event

        await append_event(
            connection,
            PROJECT,
            "invocation.retry_authorised",
            subject_id="B1",
            payload={"invocation_id": str(invocation), "by": "product-owner"},
        )

    [retry] = await found(
        calling, worker=str(worker.worker_id), event="invocation.retry_authorised"
    )

    assert retry["actor"] == "product-owner"
    assert retry["concerns"]["worker"] == str(worker.worker_id)
    [intended] = await found(calling, invocation=str(invocation), event="invocation.intended")
    # Nothing in that event says who wrote it: the worker is what it concerns.
    assert intended["actor"] == "not recorded"
    assert intended["concerns"]["worker"] == str(worker.worker_id)


async def test_the_usage_page_has_a_real_calls_account_under_its_feature_and_story(
    calling: Calling,  # noqa: F811
) -> None:
    """Scenario 12 through the page: a priced call of a story, and a turn of the
    project's that is of no feature."""
    from relay.application import conversations
    from tests.integration.test_dashboard import local
    from tests.integration.test_invocations import KEPT

    worker = await calling.worker()
    await calling.invocations.record(await calling.admitted(worker), said(), retained=KEPT)
    talk = await conversations.open_conversation(calling.world.database, PROJECT)
    await conversations.begin_turn(calling.world.database, talk, "what waits?", "claude-haiku-5-5")

    async with calling.world.database.connection() as connection:
        shown = await reads.usage(connection, PROJECT)
    async with local(calling.world.database) as browser:
        page = await browser.get("/usage")

    [feature] = shown["features"]
    [story] = feature["stories"]
    assert (shown["whole"]["calls"], shown["whole"]["calls_in_flight"]) == (1, 1)
    assert (feature["feature"], story["story"], story["calls"]) == ("F1", "S1", 1)
    assert shown["of_the_project_and_no_feature"]["calls_in_flight"] == 1
    assert feature["of_the_feature_and_no_story"]["calls"] == 0
    assert page.status_code == 200 and "By feature delivery" in page.text
    assert "Story S1" in page.text and "Neither is a bill" in page.text
    # The page's title is its title, and each call is in its body once (S7-S2-3.4), said
    # with the kind of thing it was for (S7-S2-3.7).
    assert f"<title>Usage and cost · {PROJECT} · Relay</title>" in page.text
    assert page.text.count("<h2>Each call</h2>") == 1
    assert "Story S1 of feature F1" in page.text and "<td>The project</td>" in page.text
