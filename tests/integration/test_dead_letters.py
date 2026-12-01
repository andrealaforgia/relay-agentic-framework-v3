"""Slice 5, step 1: what a role's stream cannot carry. An entry that cannot be read, or
that names work it has no business naming, or whose handling keeps failing, is kept raw
in PostgreSQL and acknowledged, and the entries after it are served. The work it
announced is owed in PostgreSQL whatever becomes of the entry, so each failure leaves
the work somewhere it will be taken up."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
import redis.asyncio as redis

from relay.application.dead_letters import DeadLetters
from relay.application.worker import Worker
from relay.domain.story import HumanAction
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_review_task import NO_USAGE_MESSAGE, NOTHING_FOUND, Reviewer, replying
from tests.integration.test_worker_stream import Served, served  # noqa: F401
from tests.integration.trunk_world import PROJECT

STREAM = f"relay:{PROJECT}:cmd:qa"


class Broken:
    """A collaborator of one worker's, with one method that raises."""

    def __init__(self, real: Any, method: str, *, after: bool = False) -> None:
        self._real, self._method, self._after = real, method, after
        self.raised = 0

    def __getattr__(self, name: str) -> Any:
        real = getattr(self._real, name)
        if name != self._method:
            return real

        async def breaking(*arguments: Any, **named: Any) -> Any:
            if self._after:
                # The statement commits and its reply is lost.
                await real(*arguments, **named)
            self.raised += 1
            raise ConnectionError(f"{name} failed")

        return breaking


async def rows(on: Served, query: str, *parameters: Any) -> list[dict[str, Any]]:
    async with on.world.database.connection() as connection:
        return await (await connection.execute(query, parameters)).fetchall()


async def events(on: Served, kind: str, project: str = PROJECT) -> list[dict[str, Any]]:
    found = await rows(
        on,
        "SELECT payload FROM events WHERE project_id = %s AND event_type = %s ORDER BY sequence",
        project,
        kind,
    )
    return [row["payload"] for row in found]


async def of_the_review(on: Served, kind: str) -> list[dict[str, Any]]:
    """The events of this kind about the QA review the stream announces."""
    owed = str((await on.owed("qa"))["assignment_id"])
    return [event for event in await events(on, kind) if event["assignment_id"] == owed]


async def pending(broker: redis.Redis, on: Served, stream: str = STREAM) -> int:
    summary: Any = await broker.xpending(on.streams.key(stream), "qa")
    return int(summary["pending"])


async def announce_again(on: Served) -> None:
    async with on.world.database.connection() as connection:
        await connection.execute("UPDATE outbox SET published_at = NULL")
    await on.publisher.publish_pending()


async def test_an_entry_that_cannot_be_read_is_kept_raw_and_the_one_after_it_is_served(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    key = served.streams.key(STREAM)
    await broker.delete(key)  # the announcement goes behind the unreadable entry
    await broker.xadd(key, {"message_id": b"\xff\xfe", "envelope": b"{}"})
    await announce_again(served)
    provider = Reviewer(NOTHING_FOUND)
    worker = await served.worker("qa", provider)

    left = await worker.serve_once(served.streams, PROJECT)

    assert left[0].startswith("dead-lettered: it cannot be read: it is not UTF-8")
    assert left[1:] == ["applied"]
    (letter,) = await rows(served, "SELECT * FROM dead_letters")
    assert letter["fields"] == [b"message_id", b"\xff\xfe", b"envelope", b"{}"]
    assert letter["stream"] == key and letter["consumer_group"] == "qa"
    assert letter["project_id"] == PROJECT and letter["message_id"] is None
    assert [e["entry_id"] for e in await events(served, "delivery.dead_lettered")] == [
        letter["entry_id"]
    ]
    assert await pending(broker, served) == 0
    assert len(provider.asked) == 1


async def test_an_envelope_that_is_not_json_is_dead_lettered_with_its_message_identity(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    await broker.delete(served.streams.key(STREAM))
    message_id = uuid.uuid7()
    await broker.xadd(
        served.streams.key(STREAM), {"message_id": str(message_id), "envelope": "{not json"}
    )
    worker = await served.worker("qa", Reviewer())

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left.startswith("dead-lettered: it cannot be read: its envelope is not JSON")
    assert await pending(broker, served) == 0
    (letter,) = await rows(served, "SELECT message_id FROM dead_letters")
    assert letter["message_id"] == message_id  # S5-S1-1.6
    (event,) = await events(served, "delivery.dead_lettered")
    assert event["message_id"] == str(message_id)


@pytest.mark.parametrize("reclaimed", [False, True])
async def test_an_envelope_nested_past_the_parser_is_one_entry_set_aside(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    reclaimed: bool,
) -> None:
    """S5-S1-1.3: the parser gives up on depth with an error of its own. The entry is
    set aside, and its neighbour is served, read fresh or reclaimed."""
    key = served.streams.key(STREAM)
    await broker.delete(key)
    await broker.xadd(key, {"message_id": str(uuid.uuid7()), "envelope": "[" * 200_000})
    await announce_again(served)
    if reclaimed:
        await served.streams.read(STREAM, group="qa", consumer="gone")
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))

    left = await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert left[0] == "dead-lettered: it cannot be read: its envelope is not JSON"
    assert left[1] == "applied"
    assert (await served.owed("qa"))["state"] == "done"


async def put(broker: redis.Redis, on: Served, stream: str, message: Any, envelope: Any) -> None:
    await broker.xadd(
        on.streams.key(stream), {"message_id": str(message), "envelope": json.dumps(envelope)}
    )


async def command_for(on: Served, owed: dict[str, Any], **changed: Any) -> dict[str, Any]:
    """The command that announced this work, as the outbox holds it, with changes."""
    (row,) = await rows(
        on, "SELECT envelope FROM outbox WHERE message_id = %s", owed["command_message_id"]
    )
    envelope: dict[str, Any] = row["envelope"]
    return envelope | changed


async def test_an_announcement_naming_another_projects_work_takes_no_grant(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    async with served.world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository) VALUES ('elsewhere', 'unused')"
        )
    owed = await served.owed("qa")
    command = await command_for(served, owed, project_id="elsewhere")
    await put(broker, served, "relay:elsewhere:cmd:qa", owed["command_message_id"], command)
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))

    assert await worker.serve_once(served.streams, "elsewhere") == [
        "dead-lettered: it names work of another project"
    ]

    assert (await served.owed("qa"))["state"] == "wanted"
    assert await of_the_review(served, "assignment.granted") == []
    (letter,) = await rows(served, "SELECT * FROM dead_letters")
    assert letter["project_id"] == "elsewhere"
    assert len(await events(served, "delivery.dead_lettered", "elsewhere")) == 1


ANOTHER = "01a2e9a4-0000-7000-8000-000000000000"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"message_kind": "event"}, "it is not a command for work"),
        ({"project_id": "elsewhere"}, "it is addressed to another project"),
        ({"recipient": "sentinel"}, "it is addressed to another role"),
        ({"payload": {}}, "it is not a command for work"),
        ({"payload": {"assignment_id": ANOTHER}}, "it names no work"),
        ({"schema_version": 2}, "it is of schema version 2, not 1"),
        ({"schema_version": True}, "it is of schema version True, not 1"),
        ({"message_id": ANOTHER}, "its envelope names another message than its entry does"),
        ({"entry": ANOTHER}, "its envelope names another message than its entry does"),
        (
            {"entry": ANOTHER, "message_id": ANOTHER},
            "it is not the command that announced this work",
        ),
        ({"of": "sentinel", "recipient": "qa"}, "it names work of another role"),
    ],
)
async def test_only_the_command_that_announced_this_roles_work_is_carried_out(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    change: dict[str, Any],
    why: str,
) -> None:
    """S5-S1-1.4 and 2.4: from the command the outbox holds, one thing changed. An event,
    a command addressed elsewhere or of another version, one whose two identities
    disagree, or one that is not the command stored with the work it names, takes no
    grant, whatever work it names."""
    await broker.delete(served.streams.key(STREAM))
    change = dict(change)
    owed = await served.owed(change.pop("of", "qa"))
    entry = change.pop("entry", owed["command_message_id"])
    await put(broker, served, STREAM, entry, await command_for(served, owed, **change))
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))

    assert await worker.serve_once(served.streams, PROJECT) == [f"dead-lettered: {why}"]

    assert await of_the_review(served, "assignment.granted") == []
    assert await pending(broker, served) == 0


async def test_a_handler_that_fails_gives_its_grant_back_at_once_and_another_takes_over(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    """S5-2.1: the worker that failed is alive throughout. Its grant goes back at its
    first failure, so the worker that reclaims the entry is not refused the work."""
    first = await served.worker("qa", Reviewer(NOTHING_FOUND))
    first._invocations = Broken(first._invocations, "last_problem")  # type: ignore[assignment]

    (left,) = await first.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('last_problem failed')"
    assert (await served.owed("qa"))["state"] == "wanted"
    (granted,) = await of_the_review(served, "assignment.granted")
    (revoked,) = await of_the_review(served, "assignment.grant_revoked")
    assert revoked["grant_id"] == granted["grant_id"]
    (failure,) = await rows(served, "SELECT * FROM handling_failures")
    assert str(failure["grant_id"]) == granted["grant_id"]
    assert failure["worker_id"] == first._session.worker_id
    assert await pending(broker, served) == 1  # not acknowledged: it is to be handled again

    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)
    assert await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == ["applied"]

    assert len(provider.asked) == 1
    assert (await served.owed("qa"))["state"] == "done"
    # Both handlings are resolved: the failed one by its failure, this one by succeeding.
    assert await rows(served, "SELECT * FROM handling_attempts") == []
    (reclaimed,) = await events(served, "delivery.reclaimed")
    assert reclaimed["previous_consumer"] == str(first._session.worker_id)
    assert reclaimed["consumer"] == str(second._session.worker_id)
    assert reclaimed["entry_id"] == failure["entry_id"] and reclaimed["idle_ms"] >= 0


async def test_an_entry_whose_handling_fails_three_times_is_dead_lettered(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    worker._invocations = Broken(worker._invocations, "last_problem")  # type: ignore[assignment]

    lefts = [
        *await worker.serve_once(served.streams, PROJECT),
        *await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0),
        *await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0),
    ]

    assert lefts[:2] == ["failed: ConnectionError('last_problem failed')"] * 2
    assert lefts[2] == (
        "dead-lettered: its handling failed 3 times: ConnectionError('last_problem failed')"
    )
    assert await pending(broker, served) == 0
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    owed = await served.owed("qa")
    assert owed["state"] == "wanted" and owed["parked"] is None
    # Its route forward: the work is to be announced again, as a new entry.
    (announcement,) = await rows(
        served, "SELECT published_at FROM outbox WHERE message_id = %s", owed["command_message_id"]
    )
    assert announcement["published_at"] is None


async def test_a_failure_gives_back_only_the_grant_the_failing_handler_held(
    served: Served,  # noqa: F811
) -> None:
    """S5-2.2: another worker holds the work under a grant of its own, taken from
    another entry. The failing handler's failures, and its entry's burial, leave it."""
    holder = await served.worker("qa", Reviewer(NOTHING_FOUND))
    owed = await served.owed("qa")
    session = holder._session
    grant = await served.world.claims.claim(
        session.principal, owed["assignment_id"], session.worker_id
    )
    failing = await served.worker("qa", Reviewer())
    failing._claims = Broken(failing._claims, "of")  # type: ignore[assignment]

    for idle in (300_000, 0, 0):
        await failing.serve_once(served.streams, PROJECT, abandoned_after_ms=idle)

    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    owed = await served.owed("qa")
    assert owed["state"] == "granted" and owed["grant_id"] == grant
    assert await holder.carry_out(owed) == "applied"


async def test_a_grant_whose_commit_was_not_seen_is_given_back_by_the_identity_chosen_for_it(
    served: Served,  # noqa: F811
) -> None:
    """S5-3.2: the claim committed and its reply was lost. The worker chose the grant's
    identity before asking, so it can give back exactly that grant."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    claims = Broken(worker._claims, "claim", after=True)
    worker._claims = claims  # type: ignore[assignment]

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('claim failed')" and claims.raised == 1
    assert (await served.owed("qa"))["state"] == "wanted"
    (granted,) = await of_the_review(served, "assignment.granted")
    (revoked,) = await of_the_review(served, "assignment.grant_revoked")
    (failure,) = await rows(served, "SELECT grant_id FROM handling_failures")
    assert revoked["grant_id"] == granted["grant_id"] == str(failure["grant_id"])


async def test_a_known_result_whose_handler_failed_is_applied_with_no_second_launch(
    served: Served,  # noqa: F811
) -> None:
    """S5-3.1: the grant owns a result, so it is kept, and the pass applies the result."""
    provider = Reviewer(NOTHING_FOUND)
    worker = await served.worker("qa", provider)
    worker._invocations = Broken(worker._invocations, "apply")  # type: ignore[assignment]

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('apply failed')"
    assert (await served.owed("qa"))["state"] == "granted"
    await served.invocations.recover(PROJECT)
    assert (await served.owed("qa"))["state"] == "done"
    assert len(provider.asked) == 1


async def test_a_dead_letter_whose_acknowledgement_was_lost_is_acknowledged_and_not_buried_again(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-1.1, after the commit."""
    await broker.delete(served.streams.key(STREAM))
    await broker.xadd(served.streams.key(STREAM), {"message_id": b"\xff", "envelope": b"{}"})
    worker = await served.worker("qa", Reviewer())
    acknowledge = served.streams.acknowledge

    async def lost(*_: Any) -> None:
        raise ConnectionError("the acknowledgement was lost")

    monkeypatch.setattr(served.streams, "acknowledge", lost)
    with pytest.raises(ConnectionError):
        await worker.serve_once(served.streams, PROJECT)
    monkeypatch.setattr(served.streams, "acknowledge", acknowledge)

    assert await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered already"
    ]

    assert await pending(broker, served) == 0
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    assert len(await events(served, "delivery.dead_lettered")) == 1


async def test_a_dead_letter_that_did_not_commit_leaves_the_entry_to_be_handled_again(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-1.1, before the commit."""
    await broker.delete(served.streams.key(STREAM))
    await broker.xadd(served.streams.key(STREAM), {"message_id": b"\xff", "envelope": b"{}"})
    worker = await served.worker("qa", Reviewer())
    bury = DeadLetters.bury

    async def lost(*_: Any, **__: Any) -> bool:
        raise ConnectionError("the database went away")

    monkeypatch.setattr(DeadLetters, "bury", lost)
    with pytest.raises(ConnectionError):
        await worker.serve_once(served.streams, PROJECT)
    assert await pending(broker, served) == 1
    monkeypatch.setattr(DeadLetters, "bury", bury)

    (left,) = await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert left.startswith("dead-lettered: it cannot be read")
    assert await pending(broker, served) == 0
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1


async def test_a_worker_reports_each_dead_letter_of_the_last_day(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    await broker.xadd(served.streams.key(STREAM), {"message_id": b"\xff", "envelope": b"{}"})
    worker: Worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    await worker.serve_once(served.streams, PROJECT)

    (recent,) = await DeadLetters(served.world.database).recent()

    assert recent["project_id"] == PROJECT and recent["why"].startswith("it cannot be read")
    assert recent["fields"] == "message_id=\\xff envelope={}"


async def test_a_grant_the_worker_already_held_is_the_one_given_back(
    served: Served,  # noqa: F811
) -> None:
    """Asking again gives the worker the grant it holds, not the identity it chose: that
    grant is the one its failure gives back."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    session = served.sessions[-1]
    owed = await served.owed("qa")
    held = await served.world.claims.claim(
        session.principal, owed["assignment_id"], session.worker_id
    )
    worker._invocations = Broken(worker._invocations, "last_problem")  # type: ignore[assignment]

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left.startswith("failed:")
    assert (await served.owed("qa"))["state"] == "wanted"
    (revoked,) = await of_the_review(served, "assignment.grant_revoked")
    assert revoked["grant_id"] == str(held)


async def test_a_third_failure_whose_acknowledgement_was_lost_leaves_the_entry_buried(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S1-1.1: the third failure and the burial are one commit. A successor finds the
    entry buried, only acknowledges it, and serves a fresh announcement of the work."""
    worker = await served.worker("qa", Reviewer())
    worker._invocations = Broken(worker._invocations, "last_problem")  # type: ignore[assignment]
    await worker.serve_once(served.streams, PROJECT)
    await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    acknowledge = served.streams.acknowledge

    async def lost(*_: Any) -> None:
        raise ConnectionError("the acknowledgement was lost")

    monkeypatch.setattr(served.streams, "acknowledge", lost)
    with pytest.raises(ConnectionError):
        await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    monkeypatch.setattr(served.streams, "acknowledge", acknowledge)
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1

    provider = Reviewer(NOTHING_FOUND)
    successor = await served.worker("qa", provider)
    assert await successor.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered already"
    ]
    await served.publisher.publish_pending()
    assert await successor.serve_once(served.streams, PROJECT) == ["applied"]
    assert len(provider.asked) == 1
    assert len(await rows(served, "SELECT * FROM handling_failures")) == 3
    assert len(await events(served, "delivery.dead_lettered")) == 1


async def test_failures_of_one_entry_at_the_same_moment_are_counted_one_at_a_time(
    served: Served,  # noqa: F811
) -> None:
    letters = DeadLetters(served.invocations.pool)
    worker_id = uuid.uuid7()

    async def fail() -> str | None:
        return await letters.failed(
            PROJECT,
            "s",
            "qa",
            "1-0",
            failure_id=uuid.uuid7(),
            grant_id=None,
            grant_proposed=None,
            worker_id=worker_id,
            why="it raised",
            fields=[],
            message_id=None,
        )

    assert [await fail(), await fail()] == [None, None]
    buried = await asyncio.gather(fail(), fail(), fail())

    assert sorted(str(each) for each in buried) == [
        f"its handling failed {count} times: it raised" for count in (3, 4, 5)
    ]
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    assert len(await events(served, "delivery.dead_lettered")) == 1


async def test_a_grant_that_could_not_be_given_back_is_given_back_before_anything_else(
    served: Served,  # noqa: F811
) -> None:
    """S5-S1-1.2: the claim committed, its reply was lost, and giving it back failed too.
    The worker keeps the grant to give back, and does so on its next turn."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    claims = Broken(worker._claims, "claim", after=True)
    worker._claims = claims  # type: ignore[assignment]
    real = served.world.claims.give_back
    failing = [True]

    async def give_back(*arguments: Any, **named: Any) -> None:
        if failing.pop() if failing else False:
            raise ConnectionError("the database did not answer")
        await real(*arguments, **named)

    claims._real.give_back = give_back  # type: ignore[attr-defined]

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('claim failed')"
    assert (await served.owed("qa"))["state"] == "granted"
    await worker.serve_once(served.streams, PROJECT)
    assert (await served.owed("qa"))["state"] == "wanted"


async def test_a_claim_answered_with_a_grant_already_held_and_lost_gives_that_grant_back(
    served: Served,  # noqa: F811
) -> None:
    """S5-S1-1.2: asking again answers with the grant the worker held, and the answer is
    lost. The worker never learnt that grant's identity, and gives it back as its own."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    session = served.sessions[-1]
    owed = await served.owed("qa")
    held = await served.world.claims.claim(
        session.principal, owed["assignment_id"], session.worker_id
    )
    worker._claims = Broken(worker._claims, "claim", after=True)  # type: ignore[assignment]

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('claim failed')"
    assert (await served.owed("qa"))["state"] == "wanted"
    (revoked,) = await of_the_review(served, "assignment.grant_revoked")
    assert revoked["grant_id"] == str(held)


async def test_a_routed_refusal_whose_acknowledgement_was_lost_is_no_handling_failure(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S1-1.5."""
    await broker.delete(served.streams.key(STREAM))
    owed = await served.owed("qa")
    command = await command_for(served, owed, payload={})
    await put(broker, served, STREAM, owed["command_message_id"], command)
    worker = await served.worker("qa", Reviewer())
    acknowledge = served.streams.acknowledge

    async def lost(*_: Any) -> None:
        raise ConnectionError("the acknowledgement was lost")

    monkeypatch.setattr(served.streams, "acknowledge", lost)
    with pytest.raises(ConnectionError):
        await worker.serve_once(served.streams, PROJECT)
    monkeypatch.setattr(served.streams, "acknowledge", acknowledge)

    assert await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered already"
    ]
    assert await rows(served, "SELECT * FROM handling_failures") == []
    assert len(await events(served, "delivery.dead_lettered")) == 1


async def test_a_rejected_call_then_a_failure_leaves_the_work_to_be_taken_up(
    served: Served,  # noqa: F811
) -> None:
    """S5-3.1: calls were made and rejected under the grant, which owns nothing."""
    first = await served.worker("qa", Reviewer({"findings": "none", "carried": []}))
    first._invocations = Broken(first._invocations, "reason_of")  # type: ignore[assignment]

    (left,) = await first.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('reason_of failed')"
    assert (await served.owed("qa"))["state"] == "wanted"
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)
    assert await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == ["applied"]
    assert len(provider.asked) == 1


async def test_a_late_review_then_a_failure_under_the_fresh_grant_leaves_the_work_to_be_done(
    served: Served,  # noqa: F811
) -> None:
    """S5-3.1, as slice 5's step 3 left a late review: one written from a checkout whose
    grant was taken back is unusable when it is recorded (S5-S3-3.3), so the fresh grant
    owns nothing. Its handler's failure gives it back, and the review is done by one
    launch. (A late result that is adopted and applied with no launch is the Analyst's,
    in `test_scenario_10.py`.)"""
    await served.worker("qa", Reviewer())
    one = served.sessions[-1]
    owed = await served.owed("qa")
    grant = await served.world.claims.claim(one.principal, owed["assignment_id"], one.worker_id)
    call = await served.task.prepare(owed, grant, None)
    admission = await served.invocations.admit(one, owed["assignment_id"], grant, call.prepared)
    assert admission.invocation_id is not None
    await one.stop()
    await served.invocations.recover(PROJECT)
    await served.invocations.decide(
        HumanAction(PRODUCT_OWNER, "retry-the-review", str(admission.invocation_id), "retry", {})
    )
    failing = await served.worker("qa", Reviewer())
    two = served.sessions[-1]
    await served.world.claims.claim(two.principal, owed["assignment_id"], two.worker_id)
    late = replying({"findings": [NO_USAGE_MESSAGE], "carried": []})
    assert await served.invocations.record(admission.invocation_id, late) == "overtaken"
    failing._invocations = Broken(failing._invocations, "last_problem")  # type: ignore[assignment]

    (left,) = await failing.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert left == "failed: ConnectionError('last_problem failed')"
    assert (await served.owed("qa"))["state"] == "wanted"  # the grant owned nothing
    provider = Reviewer(NOTHING_FOUND)
    another = await served.worker("qa", provider)
    assert await another.carry_out(await served.owed("qa")) == "applied"
    assert len(provider.asked) == 1


async def test_a_handler_failing_after_its_grant_was_taken_over_leaves_the_new_one(
    served: Served,  # noqa: F811
) -> None:
    """S5-2.2 with a grant to give back: the failing handler's grant was taken back and
    another worker holds the work by the time it cleans up."""
    holder = await served.worker("qa", Reviewer(NOTHING_FOUND))
    two = served.sessions[-1]
    failing = await served.worker("qa", Reviewer())
    owed = await served.owed("qa")
    taken: list[uuid.UUID] = []

    class TakenOver:
        def __init__(self, real: Any) -> None:
            self._real = real

        def __getattr__(self, name: str) -> Any:
            return getattr(self._real, name)

        async def last_problem(self, assignment_id: uuid.UUID) -> Any:
            (granted,) = await of_the_review(served, "assignment.granted")
            await served.world.claims.give_back(assignment_id, uuid.UUID(granted["grant_id"]))
            taken.append(
                await served.world.claims.claim(two.principal, assignment_id, two.worker_id)
            )
            raise ConnectionError("last_problem failed")

    failing._invocations = TakenOver(failing._invocations)  # type: ignore[assignment]

    (left,) = await failing.serve_once(served.streams, PROJECT)

    assert left == "failed: ConnectionError('last_problem failed')"
    now = await served.owed("qa")
    assert now["state"] == "granted" and [now["grant_id"]] == taken
    assert await holder.carry_out(now) == "applied"
    assert owed["assignment_id"] == now["assignment_id"]


@pytest.mark.parametrize("committed", [False, True])
async def test_a_failure_whose_record_was_not_seen_written_is_written_again_as_itself(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
    committed: bool,
) -> None:
    """S5-S1-2.1: the third failure's record is rolled back, or commits with its reply
    lost. The worker writes it again, as the same failure, before handling anything
    else: three failures, one burial, one event."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    worker._invocations = Broken(worker._invocations, "last_problem")  # type: ignore[assignment]
    await worker.serve_once(served.streams, PROJECT)
    await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    real = DeadLetters.failed

    async def unseen(*arguments: Any, **named: Any) -> str | None:
        if committed:
            await real(*arguments, **named)
        raise ConnectionError("the database did not answer")

    monkeypatch.setattr(DeadLetters, "failed", unseen)
    with pytest.raises(ConnectionError):
        await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    monkeypatch.setattr(DeadLetters, "failed", real)

    await worker.settle()

    assert len(await rows(served, "SELECT * FROM handling_failures")) == 3
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    assert len(await events(served, "delivery.dead_lettered")) == 1
    assert await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered already"
    ]
    assert await pending(broker, served) == 0


async def test_a_grant_owed_back_is_given_back_without_reading_any_stream(
    served: Served,  # noqa: F811
) -> None:
    """S5-S1-2.2: the worker's loop finishes what a failure left whether or not its
    Redis may be read. The worker that failed stays alive; another finishes the work."""
    first = await served.worker("qa", Reviewer())
    first._invocations = Broken(first._invocations, "last_problem")  # type: ignore[assignment]
    real = served.world.claims.give_back
    failing = [True]

    async def give_back(*arguments: Any, **named: Any) -> uuid.UUID | None:
        if failing:
            failing.pop()
            raise ConnectionError("the database did not answer")
        return await real(*arguments, **named)

    first._claims = Broken(first._claims, "nothing")  # type: ignore[assignment]
    first._claims._real.give_back = give_back  # type: ignore[attr-defined]
    await first.serve_once(served.streams, PROJECT)
    assert (await served.owed("qa"))["state"] == "granted"

    await first.settle()  # as the loop does, with no stream read

    assert (await served.owed("qa"))["state"] == "wanted"
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)
    assert await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == ["applied"]
    assert len(provider.asked) == 1


async def test_an_entry_that_failed_often_enough_and_was_never_buried_is_buried_when_read(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    """S5-S1-2.3: what an earlier build could leave: three failures and no burial. The
    entry is buried from the fields Redis still holds, and the work is done from its
    fresh announcement."""
    (entry,) = await served.streams.read(STREAM, group="qa", consumer="gone")
    async with served.world.database.connection() as connection:
        for attempt in range(3):
            await connection.execute(
                "INSERT INTO handling_failures (failure_id, stream, consumer_group, entry_id, "
                "worker_id, why) VALUES (%s, %s, 'qa', %s, %s, %s)",
                (
                    uuid.uuid7(),
                    served.streams.key(STREAM),
                    entry.entry_id,
                    uuid.uuid7(),
                    f"failure {attempt}",
                ),
            )
    provider = Reviewer(NOTHING_FOUND)
    worker = await served.worker("qa", provider)

    assert await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered: its handling failed 3 times: failure 2"
    ]
    (letter,) = await rows(served, "SELECT fields FROM dead_letters")
    assert letter["fields"] == list(entry.fields)
    assert provider.asked == []
    await announce_again(served)
    assert await worker.serve_once(served.streams, PROJECT) == ["applied"]


async def test_an_entry_set_aside_for_a_field_that_is_not_text_still_names_its_message(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    """S5-S1-2.5."""
    await broker.delete(served.streams.key(STREAM))
    message_id = uuid.uuid7()
    await broker.xadd(
        served.streams.key(STREAM), {"message_id": str(message_id), "envelope": b"\xff{"}
    )
    worker = await served.worker("qa", Reviewer())

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left.startswith("dead-lettered: it cannot be read: it is not UTF-8")
    (letter,) = await rows(served, "SELECT message_id FROM dead_letters")
    assert letter["message_id"] == message_id
    (event,) = await events(served, "delivery.dead_lettered")
    assert event["message_id"] == str(message_id)


async def test_a_failure_names_the_grant_found_and_apart_from_it_the_identity_proposed(
    served: Served,  # noqa: F811
) -> None:
    """S5-S1-2.6: asking again answered with the grant already held, and the answer was
    lost. The failure names the grant that was found and given back, and keeps the
    identity proposed for the claim apart."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    session = served.sessions[-1]
    owed = await served.owed("qa")
    held = await served.world.claims.claim(
        session.principal, owed["assignment_id"], session.worker_id
    )
    worker._claims = Broken(worker._claims, "claim", after=True)  # type: ignore[assignment]

    await worker.serve_once(served.streams, PROJECT)

    (failure,) = await rows(served, "SELECT grant_id, grant_proposed FROM handling_failures")
    assert failure["grant_id"] == held
    assert failure["grant_proposed"] not in (None, held)


@pytest.mark.parametrize(
    ("name", "shown"), [(b"\xff", None), (b"a\x00b", None), (b"\\xff", "\\xff")]
)
async def test_a_reclaim_from_a_consumer_whose_name_is_not_text_goes_on(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    name: bytes,
    shown: str | None,
) -> None:
    """The reservations of the second and third reviews: another client held the entry
    under a name that is not text, or holds a NUL, or only looks like an escape. Each is
    kept whole and apart, and the entry is handled."""
    key = served.streams.key(STREAM)
    await served.streams.read(STREAM, group="qa", consumer="nobody-yet")  # makes the group
    await announce_again(served)
    await broker.xreadgroup("qa", name, {key: ">"})
    provider = Reviewer(NOTHING_FOUND)
    worker = await served.worker("qa", provider)

    left = await worker.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert "applied" in left
    reclaims = await events(served, "delivery.reclaimed")
    (from_it,) = [each for each in reclaims if each["previous_consumer_hex"] == name.hex()]
    assert from_it["previous_consumer"] == shown


async def test_a_grant_owed_back_is_given_back_before_the_next_entry_of_the_same_batch(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S1-2.2: a failure whose give-back did not go through, and another entry behind
    it in the batch. The grant is given back before that entry is taken up."""
    await broker.xadd(served.streams.key(STREAM), {"message_id": b"\xff", "envelope": b"{}"})
    worker = await served.worker("qa", Reviewer())
    worker._invocations = Broken(worker._invocations, "last_problem")  # type: ignore[assignment]
    real = served.world.claims.give_back
    failing = [True]

    async def give_back(*arguments: Any, **named: Any) -> uuid.UUID | None:
        if failing:
            failing.pop()
            raise ConnectionError("the database did not answer")
        return await real(*arguments, **named)

    worker._claims = Broken(worker._claims, "nothing")  # type: ignore[assignment]
    worker._claims._real.give_back = give_back  # type: ignore[attr-defined]
    seen: list[str] = []
    bury = DeadLetters.bury

    async def seeing(*arguments: Any, **named: Any) -> bool:
        seen.append((await served.owed("qa"))["state"])
        return await bury(*arguments, **named)

    monkeypatch.setattr(DeadLetters, "bury", seeing)

    left = await worker.serve_once(served.streams, PROJECT)

    assert left[0].startswith("failed:") and left[1].startswith("dead-lettered:")
    assert seen == ["wanted"]


async def test_an_entry_whose_handling_by_a_live_worker_is_unresolved_is_left_to_it(
    served: Served,  # noqa: F811
    broker: redis.Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S5-S1-3.1: the third failure's record did not commit, and another worker reclaims
    the entry before the first has written it again. The other worker leaves the entry,
    and the first buries it when it settles."""
    first = await served.worker("qa", Reviewer())
    first._invocations = Broken(first._invocations, "last_problem")  # type: ignore[assignment]
    await first.serve_once(served.streams, PROJECT)
    await first.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    real = DeadLetters.failed

    async def rolled_back(*_: Any, **__: Any) -> str | None:
        raise ConnectionError("the database did not answer")

    monkeypatch.setattr(DeadLetters, "failed", rolled_back)
    with pytest.raises(ConnectionError):
        await first.serve_once(served.streams, PROJECT, abandoned_after_ms=0)
    monkeypatch.setattr(DeadLetters, "failed", real)
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)

    (left,) = await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0)

    assert left == (
        f"left to worker {first._session.worker_id}, whose handling of it is unresolved"
    )
    assert provider.asked == [] and await pending(broker, served) == 1
    await first.settle()
    assert len(await rows(served, "SELECT * FROM dead_letters")) == 1
    assert await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == [
        "dead-lettered already"
    ]
    assert await rows(served, "SELECT * FROM handling_attempts") == []


async def test_a_handling_left_unresolved_by_a_worker_that_is_gone_holds_nothing(
    served: Served,  # noqa: F811
) -> None:
    """Its worker stopped before writing the failure again: the failure is lost with
    it, as a crash's would be, and the entry is handled by whoever reads it next."""
    first = await served.worker("qa", Reviewer())
    attempt = uuid.uuid7()
    (entry,) = await served.streams.read(STREAM, group="qa", consumer="gone")
    await DeadLetters(served.invocations.pool).begin(
        served.streams.key(STREAM), "qa", entry.entry_id, attempt, first._session.worker_id
    )
    await served.sessions[-1].stop()
    provider = Reviewer(NOTHING_FOUND)
    second = await served.worker("qa", provider)

    assert await second.serve_once(served.streams, PROJECT, abandoned_after_ms=0) == ["applied"]
    assert len(provider.asked) == 1


async def test_a_deferred_give_back_names_the_grant_it_found_on_the_failure(
    served: Served,  # noqa: F811
) -> None:
    """S5-S1-3.3: the claim's answer was lost and the first give-back failed, so the
    failure was recorded naming only the proposed grant. The give-back, when it goes
    through, writes the grant it found to that failure, and counts nothing."""
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))
    session = served.sessions[-1]
    owed = await served.owed("qa")
    held = await served.world.claims.claim(
        session.principal, owed["assignment_id"], session.worker_id
    )
    claims = Broken(worker._claims, "claim", after=True)
    real = served.world.claims.give_back
    failing = [True]

    async def give_back(*arguments: Any, **named: Any) -> uuid.UUID | None:
        if failing:
            failing.pop()
            raise ConnectionError("the database did not answer")
        return await real(*arguments, **named)

    claims._real.give_back = give_back  # type: ignore[attr-defined]
    worker._claims = claims  # type: ignore[assignment]
    await worker.serve_once(served.streams, PROJECT)
    (failure,) = await rows(served, "SELECT grant_id, grant_proposed FROM handling_failures")
    assert failure["grant_id"] is None and failure["grant_proposed"] is not None

    await worker.settle()

    (failure,) = await rows(served, "SELECT grant_id, grant_proposed FROM handling_failures")
    assert failure["grant_id"] == held
    assert (await served.owed("qa"))["state"] == "wanted"
