"""Slice 5, step 1: what a role's stream cannot carry. An entry that cannot be read, or
that names work it has no business naming, or whose handling keeps failing, is kept raw
in PostgreSQL and acknowledged, and the entries after it are served. The work it
announced is owed in PostgreSQL whatever becomes of the entry, so each failure leaves
the work somewhere it will be taken up."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
import redis.asyncio as redis

from relay.application.dead_letters import DeadLetters
from relay.application.worker import Worker
from tests.integration.test_review_task import NOTHING_FOUND, Reviewer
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


async def test_an_envelope_that_is_not_json_is_dead_lettered(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    await broker.delete(served.streams.key(STREAM))
    await broker.xadd(
        served.streams.key(STREAM), {"message_id": str(uuid.uuid7()), "envelope": "{not json"}
    )
    worker = await served.worker("qa", Reviewer())

    (left,) = await worker.serve_once(served.streams, PROJECT)

    assert left.startswith("dead-lettered: it cannot be read: its envelope is not JSON")
    assert await pending(broker, served) == 0


async def test_an_announcement_naming_another_projects_work_takes_no_grant(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    async with served.world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository) VALUES ('elsewhere', 'unused')"
        )
    owed = await served.owed("qa")
    elsewhere = "relay:elsewhere:cmd:qa"
    command = {"payload": {"assignment_id": str(owed["assignment_id"])}}
    await broker.xadd(
        served.streams.key(elsewhere),
        {"message_id": str(uuid.uuid7()), "envelope": json.dumps(command)},
    )
    worker = await served.worker("qa", Reviewer(NOTHING_FOUND))

    assert await worker.serve_once(served.streams, "elsewhere") == [
        "dead-lettered: it names work of another project"
    ]

    assert (await served.owed("qa"))["state"] == "wanted"
    assert await of_the_review(served, "assignment.granted") == []
    (letter,) = await rows(served, "SELECT * FROM dead_letters")
    assert letter["project_id"] == "elsewhere"
    assert len(await events(served, "delivery.dead_lettered", "elsewhere")) == 1


async def test_an_announcement_of_no_work_at_all_is_dead_lettered(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    await broker.delete(served.streams.key(STREAM))
    for command in ({"payload": {}}, {"payload": {"assignment_id": str(uuid.uuid7())}}):
        await broker.xadd(
            served.streams.key(STREAM),
            {"message_id": str(uuid.uuid7()), "envelope": json.dumps(command)},
        )
    worker = await served.worker("qa", Reviewer())

    assert await worker.serve_once(served.streams, PROJECT) == [
        "dead-lettered: it is not a command for work",
        "dead-lettered: it names no work",
    ]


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


async def test_an_announcement_of_another_roles_work_is_dead_lettered(
    served: Served,  # noqa: F811
    broker: redis.Redis,
) -> None:
    await broker.delete(served.streams.key(STREAM))
    sentinels = await served.owed("sentinel")
    command = {"payload": {"assignment_id": str(sentinels["assignment_id"])}}
    await broker.xadd(
        served.streams.key(STREAM),
        {"message_id": str(uuid.uuid7()), "envelope": json.dumps(command)},
    )
    worker = await served.worker("qa", Reviewer())

    assert await worker.serve_once(served.streams, PROJECT) == [
        "dead-lettered: it names work of another role"
    ]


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
