"""Ingest, slice I-10: distributed reliability. Operations, requests, authority, kept
replies, late results and abandonment, on stand-in providers (D-20)."""

# ruff: noqa: F811 - the fixtures of the call tests are used here, by their names
from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import calls, runs, theory
from relay.persistence.ledger import read_events
from tests.integration.test_ingest_calls import (  # noqa: F401 - fixtures
    StandIn,
    a_run,
    allowed,
    call_rows,
    claim,
    means,
    replying,
    shop,
)


class Killed(BaseException):
    pass


async def operations(database: AsyncConnectionPool) -> list[dict[str, Any]]:
    async with database.connection() as connection:
        return [dict(each) for each in await (await connection.execute(
            "SELECT * FROM ingest_operations ORDER BY made_at")).fetchall()]  # fmt: skip


async def returned_and_waiting(
    database: AsyncConnectionPool, means: calls.Means, identity: str, *given: dict[str, Any],
    scopes: tuple[str, ...] = (),
) -> dict[str, Any]:  # fmt: skip
    """A discovery whose reply is recorded, and whose command is lost before applying it."""

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    with pytest.raises(Killed):
        await calls.discover(
            database,
            StandIn(replying(*given)),
            means,
            project="shop",
            run=identity,
            hold=dies,
            again=True,
            scopes=scopes,
        )
    [waiting] = [each for each in await call_rows(database) if each["state"] == "returned"]
    return waiting


async def test_the_same_request_sent_again_is_the_same_call(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10, C-1, C-2, I-10-B1.1: duplicate submission. A request sent again, after its
    call was applied, makes no call and gives its receipt; so does a fresh request of the
    same discovery; only `--again` is a deliberate repeat."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    provider = StandIn(replying(claim("adds")), replying(claim("again")))
    first = await calls.discover(
        database, provider, means, project="shop", run=identity, request_id="r-1"
    )
    assert first["state"] == "applied"
    again = await calls.discover(
        database, provider, means, project="shop", run=identity, request_id="r-1"
    )
    assert again["replayed"] is True and again["call"] == first["call"]
    assert len(provider.requests) == 1 and len(await call_rows(database)) == 1
    [operation] = await operations(database)
    assert operation["key"] == "architecture:." and operation["state"] == "done"
    fresh = await calls.discover(
        database, provider, means, project="shop", run=identity, request_id="r-2"
    )
    assert fresh["done_before"] is True and fresh["call"] == first["call"]
    assert len(provider.requests) == 1
    repeat = await calls.discover(
        database, provider, means, project="shop", run=identity, request_id="r-3", again=True
    )
    assert repeat["state"] == "applied" and len(provider.requests) == 2
    [operation] = await operations(database)
    assert len(operation["attempts"]) == 2 and operation["attempt"] == uuid.UUID(repeat["call"])


async def test_a_reply_recorded_after_its_lease_is_kept_and_does_nothing(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """D-42, C-3: a reply made durable after its lease ended is kept, whole, as its
    attempt's evidence; it records no claim; and only a retry that names it makes another
    call. Made durable before, it is applied whenever it is applied."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET gives_up_at = ended_at - interval '1 second' WHERE call_id = %s",
            (waiting["call_id"],),
        )
    kept = await calls.apply(database, waiting["call_id"])
    assert kept["state"] == "kept" and "after its lease ended" in kept["reason"]
    assert kept["receipt"]["reply_retained"] is True and kept["receipt"]["authoritative"] is False
    async with database.connection() as connection:
        claimed = await (
            await connection.execute(
                "SELECT count(*) AS n FROM ingest_claims WHERE run_id = %s", (uuid.UUID(identity),)
            )
        ).fetchone()
    assert claimed is not None and claimed["n"] == 0
    [operation] = await operations(database)
    assert operation["state"] == "kept"
    # Applied again, the same: kept is final for its attempt.
    assert (await calls.apply(database, waiting["call_id"]))["state"] == "kept"
    provider = StandIn(replying(claim("adds")))
    with pytest.raises(runs.Refused, match="--retry"):
        await calls.discover(database, provider, means, project="shop", run=identity)
    assert provider.requests == []
    retried = await calls.discover(
        database, provider, means, project="shop", run=identity, retry=str(waiting["call_id"])
    )
    assert retried["state"] == "applied" and len(provider.requests) == 1
    [operation] = await operations(database)
    assert operation["state"] == "done" and len(operation["attempts"]) == 2

    # Made durable within its lease, and applied only later: it stands.
    later = await returned_and_waiting(database, means, identity, claim("rate"))
    assert (await calls.apply(database, later["call_id"]))["state"] == "applied"


async def test_a_reply_written_after_recovery_took_the_call_is_kept_apart(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """D-42, C-3: the caller that lost its call cannot settle it; what it would have
    written is kept, once, against the token it was given, and does nothing."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    provider = StandIn(replying(claim("adds")))
    provider.hold = asyncio.Event()

    async def taken_meanwhile() -> None:
        await provider.waiting.wait()
        async with database.connection() as connection:
            await connection.execute(
                "UPDATE ingest_calls SET state = 'uncertain', owner = NULL, "
                "ended_at = clock_timestamp(), reason = 'taken by recovery' WHERE state = 'intended'"
            )
        provider.hold.set()  # type: ignore[union-attr]

    taking = asyncio.create_task(taken_meanwhile())
    done = await calls.discover(database, provider, means, project="shop", run=identity)
    await taking
    assert done["state"] == "uncertain"
    async with database.connection() as connection:
        late = await (await connection.execute("SELECT * FROM ingest_call_late_results")).fetchall()
        claimed = await (
            await connection.execute("SELECT count(*) AS n FROM ingest_claims")
        ).fetchone()
    assert len(late) == 1 and late[0]["reply"] is not None
    assert claimed is not None and claimed["n"] == 0


async def test_a_request_refused_for_its_budget_is_on_record_as_owed(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """C-1, C-8: a discovery refused before admission, for want of allowance, is a
    requested operation, recorded before the refusal is returned."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity, calls_allowed=1)
    provider = StandIn(replying(claim("adds")), replying(claim("app", "web/app.ts", [1, 1])))
    assert (
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("billing",)
        )
    )["state"] == "applied"
    for _ in range(2):
        with pytest.raises(calls.NoAllowance):
            await calls.discover(
                database, provider, means, project="shop", run=identity, scopes=("web",)
            )
    by_key = {each["key"]: each for each in await operations(database)}
    assert by_key["architecture:billing"]["state"] == "done"
    assert by_key["architecture:web"]["state"] == "requested"
    assert "allow" in by_key["architecture:web"]["why"] or by_key["architecture:web"]["why"]
    assert len(provider.requests) == 1


async def test_an_abandoned_run_admits_applies_and_accepts_nothing(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """C-9: abandonment is terminal and fences what comes after it, its one
    `ingest.failed` with it; a run whose theory is accepted is not abandoned."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    gone = await runs.abandon(database, identity, "operator")
    assert gone["already"] is False
    assert (await runs.abandon(database, identity, "operator"))["already"] is True
    # A reply returned before, applied after: kept.
    kept = await calls.apply(database, waiting["call_id"])
    assert kept["state"] == "kept" and "abandoned" in kept["reason"]
    # No call is admitted.
    provider = StandIn(replying(claim("rate")))
    with pytest.raises(runs.Refused, match="abandoned"):
        await calls.discover(database, provider, means, project="shop", run=identity)
    assert provider.requests == []
    # Nothing of it is accepted.
    published = await theory.publish(database, "shop", identity)
    assert published["state"] != "accepted"
    async with database.connection() as connection:
        failed = await (
            await connection.execute(
                "SELECT count(*) AS n FROM events WHERE event_type = 'ingest.failed'"
            )
        ).fetchone()
    assert failed is not None and failed["n"] == 1


async def test_a_run_whose_theory_is_accepted_is_not_abandoned(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    await calls.discover(
        database, StandIn(replying(claim("adds"))), means, project="shop", run=identity
    )
    published = await theory.publish(database, "shop", identity)
    assert published["state"] == "accepted", published
    with pytest.raises(runs.Refused, match="accepted"):
        await runs.abandon(database, identity, "operator")


async def test_a_reply_waiting_from_before_operations_existed_is_applied_once(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """C-7: a returned reply recorded by an earlier Relay, with no operation and under no
    lease rule. After the upgrade, `discover --finish` twice: one receipt, one draw on
    the allowance, no launch."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET operation_id = NULL, lease_rule = false, "
            "gives_up_at = ended_at - interval '1 hour'"
        )
        await connection.execute("DELETE FROM ingest_operations")
        upgrade = (
            (
                Path(__file__).resolve().parents[2]
                / "src/relay/persistence/migrations/0080_ingest_operations.sql"
            )
            .read_text()
            .split("-- The upgrade (C-7)")[1]
        )
        # As the database stood before 0082, which then kept each selection (I-10-B1.3).
        await connection.execute(
            "ALTER TABLE ingest_operations ALTER COLUMN selection DROP NOT NULL"
        )
        await connection.execute(upgrade.split("\n", 3)[3])  # type: ignore[arg-type]
        kept = (
            (
                Path(__file__).resolve().parents[2]
                / "src/relay/persistence/migrations/0082_ingest_requests.sql"
            )
            .read_text()
            .split("ADD COLUMN selection jsonb;")[1]
            .split("ALTER TABLE")[0]
        )
        await connection.execute(kept)  # type: ignore[arg-type]
        await connection.execute(
            "ALTER TABLE ingest_operations ALTER COLUMN selection SET NOT NULL"
        )
        before = await (
            await connection.execute(
                "SELECT calls_admitted FROM ingestion_runs WHERE run_id = %s",
                (uuid.UUID(identity),),
            )
        ).fetchone()
    [operation] = await operations(database)
    assert operation["state"] == "bound" and operation["attempt"] == waiting["call_id"]
    provider = StandIn()
    outcomes = []
    for _ in range(2):
        outcomes.append(await calls.resume(database, "shop", means.packages, uuid.UUID(identity)))
    assert outcomes[0][0] is not None and outcomes[0][0]["state"] == "applied"
    assert outcomes[1][0] is None  # nothing was waiting the second time
    assert provider.requests == []
    async with database.connection() as connection:
        after = await (
            await connection.execute(
                "SELECT calls_admitted FROM ingestion_runs WHERE run_id = %s",
                (uuid.UUID(identity),),
            )
        ).fetchone()
        proposals = await (
            await connection.execute(
                "SELECT count(*) AS n FROM ingest_proposals WHERE origin_call = %s",
                (waiting["call_id"],),
            )
        ).fetchone()
    assert (
        before is not None
        and after is not None
        and after["calls_admitted"] == before["calls_admitted"]
    )
    assert proposals is not None and proposals["n"] == 1
    [operation] = await operations(database)
    assert operation["state"] == "done"


async def test_what_no_model_was_given_is_said_by_component_and_why(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """C-8 (AC-12): a discovery that completed still says what its package left out, by
    component and reason; a discovery refused for budget is owed; and `status` and
    `report` say both."""
    from relay.ingest import package
    from tests.integration.person import with_no_terminal

    identity = await a_run(database, shell, shop)
    await allowed(database, identity, calls_allowed=1)
    provider = StandIn(replying(claim("adds")))
    await calls.discover(database, provider, means, project="shop", run=identity)
    with pytest.raises(calls.NoAllowance):
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("web",)
        )
    said = (await runs.status(database, identity))["not_analysed"]
    assert said["left_out"]["deploy"] == {package.SENSITIVE: 1}
    assert [(each["key"], each["state"]) for each in said["discovery_owed"]] == [
        ("architecture:web", "requested")
    ]
    text = with_no_terminal(["ingest", "status", "--run", identity], shell, shop).printed
    assert f"not analysed: deploy: 1 file(s) that {package.SENSITIVE}" in text
    assert "not analysed: discovery architecture:web, requested" in text
    reported = with_no_terminal(["ingest", "report", "--run", identity], shell, shop).printed
    assert "## Not analysed" in reported and "discovery architecture:web" in reported


async def test_the_doctor_says_what_ingestion_left_and_what_moves_it(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """C-9: a call whose provider's end is not known, on another host, with D-43's
    release; a reply written late; a discovery owed. Each is
    reported with what moves it, and the doctor does nothing."""
    from relay.cli import doctor

    def said() -> dict[str, Any]:
        return {each.what: each for each in found}

    identity = await a_run(database, shell, shop)
    found = await doctor._ingest_left(database)
    assert all(each.ok for each in found), found
    assert said()["owed discovery"].saw == "nothing asked for is owed"

    await allowed(database, identity)
    first = await calls.discover(
        database, StandIn(replying(claim("adds"))), means, project="shop", run=identity
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', owner = NULL, provider_ended_at = NULL, "
            "process_host = 'gone-host', gives_up_at = clock_timestamp() - interval '1 minute'"
        )
        await connection.execute(
            "INSERT INTO ingest_call_late_results (call_id, token, digest, reply) "
            "VALUES (%s, %s, 'd', NULL)",
            (uuid.UUID(first["call"]), uuid.uuid4()),
        )
        await connection.execute(
            "UPDATE ingest_operations SET state = 'owed', why = 'it gave nothing usable'"
        )
    found = await doctor._ingest_left(database)
    held = said()["ingest calls"]
    assert not held.ok and first["call"] in held.saw and "on gone-host" in held.saw
    assert f"relay ingest release {first['call']} --project shop" in held.do
    assert "D-43" in held.do
    late = said()["late results"]
    assert late.ok and "1 reply(s) written after the call was lost" in late.saw
    owed = said()["owed discovery"]
    assert not owed.ok and "owed" in owed.saw and f"relay ingest resume {identity}" == owed.do
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_operations SET state = 'kept', attempt = %s",
            (uuid.UUID(first["call"]),),
        )
    found = await doctor._ingest_left(database)
    assert said()["owed discovery"].do == (
        f"relay ingest discover --run {identity} --stage architecture --retry {first['call']} "
        "--project shop"
    )
    # Released, or ended where it was made, a call holds nothing up.
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_calls SET released_at = clock_timestamp()")
    found = await doctor._ingest_left(database)
    assert said()["ingest calls"].ok
    # Abandoned, a run is owed nothing.
    async with database.connection() as connection:
        await connection.execute("UPDATE ingestion_runs SET abandoned_at = clock_timestamp()")
        await connection.execute("UPDATE ingest_operations SET state = 'abandoned'")
        await connection.execute("UPDATE ingest_calls SET released_at = NULL")
    found = await doctor._ingest_left(database)
    assert said()["owed discovery"].ok and said()["ingest calls"].ok


def _launched(directory: Path) -> int:
    made = directory / "launched.jsonl"
    return len(made.read_text().splitlines()) if made.exists() else 0


def _discovering(root: Path, shell: dict[str, str], **more: str) -> Any:
    import subprocess
    import sys

    return subprocess.Popen(
        [sys.executable, "-m", "relay.cli.main", "ingest", "discover", "--stage", "behaviour"],
        env={**shell, **more}, cwd=root, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip


def _a_reply() -> dict[str, Any]:
    from tests.integration.test_ingest_behaviours import CODE, TEST, behaviour, cited, part

    return {
        "claims": [cited("adds", TEST), cited("code", CODE)],
        "behaviours": [behaviour("vat", [part("VAT is added.", "adds", "code")])],
    }


async def test_a_command_killed_after_launch_is_recovered_by_the_next(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """C-10: the stand-in says it was launched, and the command is killed with SIGKILL
    before its reply is durable. The ordinary next command ends what it left, and makes
    its own call; nothing is applied of the lost one."""
    import signal

    from tests.integration.person import with_no_terminal
    from tests.integration.test_ingest_behaviours import an_acting_cli

    gate = tmp_path / "go-on"
    reply = _a_reply()
    root, _, shell, cli = await an_acting_cli(
        database, shell, tmp_path,
        {"You are asked for BEHAVIOUR": [{"__wait_for__": str(gate), "reply": reply}, reply]},
    )  # fmt: skip
    dying = _discovering(root, shell)
    try:
        for _ in range(300):
            if _launched(cli) == 1:
                break
            await asyncio.sleep(0.1)
        assert _launched(cli) == 1
        os.kill(dying.pid, signal.SIGKILL)
        assert dying.wait(timeout=10) == -signal.SIGKILL
        lost = await call_rows(database)
        assert [each["state"] for each in lost] == ["intended"]

        following = with_no_terminal(["ingest", "discover", "--stage", "behaviour"], shell, root)
        assert following.code == 0, following.printed
    finally:
        gate.touch()
    rows = await call_rows(database)
    assert [each["state"] for each in rows] == ["uncertain", "applied"], rows
    assert rows[0]["provider_ended_at"] is not None and _launched(cli) == 2


async def test_a_command_killed_once_its_reply_is_durable_is_applied_by_the_next(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """C-10: held at `returned`, after the reply commits, and killed there. The next
    command applies that reply, once, and makes no call."""
    import signal

    from tests.integration.person import with_no_terminal
    from tests.integration.test_ingest_behaviours import an_acting_cli

    root, _, shell, cli = await an_acting_cli(
        database, shell, tmp_path, {"You are asked for BEHAVIOUR": [_a_reply()]}
    )
    held = _discovering(root, shell, RELAY_TEST_PAUSE_AT="returned")
    try:
        said = await asyncio.wait_for(asyncio.to_thread(held.stderr.readline), 120)
        assert said.startswith(b"request "), said  # said before anything is done
        said = await asyncio.wait_for(asyncio.to_thread(held.stderr.readline), 120)
        assert said == b"relay: held at returned\n", said
    finally:
        os.kill(held.pid, signal.SIGKILL)
        held.wait(timeout=10)
    assert [each["state"] for each in await call_rows(database)] == ["returned"]
    # The doctor says what was left, and what applies it (I-10-B1.14).
    from relay.cli import doctor

    left = {each.what: each for each in await doctor._ingest_left(database)}
    assert "returned, its reply recorded and not yet applied" in left["ingest calls"].saw
    assert left["ingest calls"].do == "relay ingest discover --finish --project shop"

    following = with_no_terminal(["ingest", "discover", "--finish"], shell, root)
    assert following.code == 0, following.printed
    rows = await call_rows(database)
    assert [each["state"] for each in rows] == ["applied"] and _launched(cli) == 1
    async with database.connection() as connection:
        recorded = await (
            await connection.execute("SELECT count(*) AS n FROM ingest_claims")
        ).fetchone()
    assert recorded is not None and recorded["n"] == 2


async def test_a_request_is_held_to_what_it_asked_and_to_what_came_of_it(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B1.2: a request sent again asking for something else is refused, and acts on
    nothing; one refused for its allowance is, sent again after another command did its
    work, what that work came to."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity, calls_allowed=1)
    provider = StandIn(replying(claim("adds")), replying(claim("rate")))
    first = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("billing",),
        request_id="r-1",
    )  # fmt: skip
    assert first["state"] == "applied"
    with pytest.raises(runs.Refused, match="was made for"):
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("web",),
            request_id="r-1",
        )  # fmt: skip
    with pytest.raises(calls.NoAllowance):
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("web",),
            request_id="r-2",
        )  # fmt: skip
    await allowed(database, identity, calls_allowed=2)
    # Done by another command, which did not name it.
    done = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("web",)
    )
    assert done["state"] == "applied" and len(provider.requests) == 2
    again = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("web",),
        request_id="r-2",
    )  # fmt: skip
    assert again["replayed"] is True and again["call"] == done["call"]
    assert len(provider.requests) == 2


async def test_a_selection_is_kept_as_the_list_it_is(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-10-B1.3: a selector with a comma is one selector, in its key and on resume."""
    assert calls.operation_key("behaviour", ("a,b",)) != calls.operation_key(
        "behaviour", ("a", "b")
    )
    identity = await a_run(database, shell, shop)
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_operations (operation_id, run_id, project_id, kind, key, state, "
            "selection) VALUES (%s, %s, 'shop', 'discovery', %s, 'requested', %s)",
            (uuid.uuid7(), uuid.UUID(identity), calls.operation_key("behaviour", ("a,b",)),
             '["a,b"]'),
        )  # fmt: skip
    owed = await calls.next_owed(database, identity)
    assert owed is not None and owed["scopes"] == ("a,b",) and owed["stage"] == "behaviour"


async def test_a_reply_to_a_refresh_operation_given_up_is_kept(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B1.6: the plan operation that asked for a call was skipped by
    `--publish-partial` while the call was out: its reply, applied later, is kept."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
            "target, input_digest, state, call_id) VALUES (%s, %s, %s, 0, 'reanalyse', '{}', 'd', "
            "'skipped', %s)",
            (uuid.uuid7(), uuid.UUID(identity), uuid.uuid7(), waiting["call_id"]),
        )
    kept = await calls.apply(database, waiting["call_id"])
    assert kept["state"] == "kept" and "--publish-partial" in kept["reason"]


async def test_another_host_s_call_is_not_taken_before_its_deadline(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B1.10, D-42: a call made on another host whose lock is free here is left
    alone until its deadline; then it is recovered as uncertain."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)

    async def dies(point: str) -> None:
        if point == "written":
            raise Killed

    with pytest.raises(Killed):
        await calls.discover(
            database, StandIn(replying(claim("adds"))), means, project="shop", run=identity,
            hold=dies,
        )  # fmt: skip
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_calls SET process_host = 'another-host'")
    within = await calls.recover(database, "shop", means.packages)
    assert within["uncertain"] == []
    assert [each["state"] for each in await call_rows(database)] == ["intended"]
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET gives_up_at = clock_timestamp() - interval '1 second'"
        )
    after = await calls.recover(database, "shop", means.packages)
    assert len(after["uncertain"]) == 1


async def test_a_release_after_an_observed_end_releases_nothing(
    database: AsyncConnectionPool,
    shop: Path,
    shell: dict[str, str],
    means: calls.Means,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-10-B1.11: the provider's end observed by a recovery between the release's read
    of the call and its record: nothing is released, and no release is said."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    first = await calls.discover(
        database, StandIn(replying(claim("adds"))), means, project="shop", run=identity
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', provider_ended_at = NULL, "
            "process_host = 'gone-host', gives_up_at = clock_timestamp() - interval '1 minute'"
        )
        shown = calls.release_as_shown(await calls.releasable(connection, "shop", first["call"]))
    reading = calls.releasable

    async def then_recovery_sees_it_end(connection: Any, project: str, call: str) -> Any:
        row = await reading(connection, project, call)
        # Recovery takes no ingest lock: it writes on its own connection, meanwhile.
        async with database.connection() as recovering:
            await recovering.execute(
                "UPDATE ingest_calls SET provider_ended_at = clock_timestamp()"
            )
        return row

    monkeypatch.setattr(calls, "releasable", then_recovery_sees_it_end)
    async with database.connection() as connection, connection.transaction():
        released = await calls.release(connection, "shop", first["call"], shown, "po", "r-9")
    assert released is None
    async with database.connection() as connection:
        row = await (
            await connection.execute("SELECT released_at, provider_ended_at FROM ingest_calls")
        ).fetchone()
    assert row is not None and row["released_at"] is None and row["provider_ended_at"]
    assert "ingest.call_released" not in [
        each.event_type for each in await read_events(database, "shop")
    ]


async def test_a_request_is_what_fulfilled_it_and_is_decided_at_admission(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B2.2, B2.3, B2.6: a fresh request of a discovery done is fulfilled by the
    attempt that did it, and stays so after a repeat; a request recorded for a
    verification meanwhile admits no discovery; a repeat refused at the cap is, sent
    again after the cap is raised, the repeat it asked for; and a second command of a
    discovery the first finished while it was preparing gets the receipt, whatever is
    left to spend."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity, calls_allowed=3)
    provider = StandIn(*(replying(claim(f"c{n}")) for n in range(6)))

    async def discover(**more: Any) -> dict[str, Any]:
        return await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("billing",), **more
        )

    first = await discover(request_id="r-1")
    fresh = await discover(request_id="r-2")
    assert fresh["done_before"] is True and fresh["call"] == first["call"]
    repeat = await discover(request_id="r-3", again=True)
    assert repeat["state"] == "applied" and repeat["call"] != first["call"]
    replayed = await discover(request_id="r-2")
    assert replayed["call"] == first["call"], "r-2 was fulfilled by the first attempt"
    assert len(provider.requests) == 2

    # Recorded for a verification while this discovery was being prepared: nothing is
    # admitted under it.
    async def verification_meanwhile(point: str) -> None:
        if point == "assembled":
            async with database.connection() as connection:
                await connection.execute(
                    "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, "
                    "made) VALUES ('shop', 'v-1', 'verification', %s, '{}', '{}')",
                    (uuid.UUID(identity),),
                )

    calls_before = len(await call_rows(database))
    with pytest.raises(runs.Refused, match="verification"):
        await discover(request_id="v-1", again=True, hold=verification_meanwhile)
    assert len(await call_rows(database)) == calls_before and len(provider.requests) == 2

    # The last call allowed is spent; a repeat asked for now is refused, and is the
    # repeat once the cap is raised, not the call that came before it.
    await discover(request_id="r-4", again=True)
    with pytest.raises(calls.NoAllowance):
        await discover(request_id="r-5", again=True)
    # Meanwhile a plain request is given the receipt: that fulfils it, and not r-5.
    assert (await discover(request_id="r-6"))["done_before"] is True
    await allowed(database, identity, calls_allowed=4)
    late = await discover(request_id="r-5", again=True)
    assert late["state"] == "applied" and len(provider.requests) == 4
    assert late.get("replayed") is not True

    # One call left: a second command prepares the web discovery, and the first command
    # finishes it meanwhile. The second is given the receipt, not a refusal.
    await allowed(database, identity, calls_allowed=5)

    async def finished_meanwhile(point: str) -> None:
        if point == "assembled":
            meanwhile = await calls.discover(
                database, provider, means, project="shop", run=identity, scopes=("web",)
            )
            assert meanwhile["state"] == "applied"

    second = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("web",),
        hold=finished_meanwhile,
    )  # fmt: skip
    assert second["done_before"] is True and len(provider.requests) == 5


async def test_a_named_request_of_another_thing_recovers_nothing(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-10-B2.1: through the command, a request sent again asking for another thing is
    refused before anything is recovered: a reply waiting on the run stays waiting."""
    import signal

    from tests.integration.person import with_no_terminal
    from tests.integration.test_ingest_behaviours import an_acting_cli

    root, identity, shell, cli = await an_acting_cli(
        database, shell, tmp_path, {"You are asked for BEHAVIOUR": [_a_reply()]}
    )
    held = _discovering(root, shell, RELAY_TEST_PAUSE_AT="returned")
    try:
        for expected in (b"request ", b"relay: held at returned"):
            said = await asyncio.wait_for(asyncio.to_thread(held.stderr.readline), 120)
            assert said.startswith(expected), said
    finally:
        os.kill(held.pid, signal.SIGKILL)
        held.wait(timeout=10)
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked) "
            "VALUES ('shop', 'r-1', 'discovery', %s, %s)",
            (uuid.UUID(identity),
             psycopg_json(calls.request_asked(identity, "behaviour", ("billing",), None, False))),
        )  # fmt: skip
    said = with_no_terminal(
        ["ingest", "discover", "--stage", "behaviour", "--scope", "web", "--request-id", "r-1"],
        shell, root,
    )  # fmt: skip
    assert said.code == 2 and "was made for" in said.printed, said.printed
    assert [each["state"] for each in await call_rows(database)] == ["returned"]
    assert _launched(cli) == 1


def psycopg_json(value: Any) -> Any:
    from psycopg.types.json import Jsonb

    return Jsonb(value)


def _upgrade_of_round_two() -> str:
    return (
        (Path(__file__).resolve().parents[2]
         / "src/relay/persistence/migrations/0083_ingest_requests_held.sql")
        .read_text().split("ADD COLUMN asked jsonb;", 1)[1]
    )  # fmt: skip


async def test_the_upgrade_holds_requests_selections_and_uncertain_attempts(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B2.4, B2.5, B1.13 (C-7), by 0083: a request recorded without what it asked
    is held to its call's run, stage and selection; an operation is keyed from its
    attempt's selection; one never attempted whose selection was split from its key is
    set aside; and an attempt from before I-10 whose end is uncertain holds its
    operation bound, until a retry naming it, after its provider is seen to end."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    provider = StandIn(replying(claim("adds")), replying(claim("again")))
    first = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("billing",),
        request_id="old",
    )  # fmt: skip
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_requests SET asked = NULL")
        # As 0080 keyed it, and a never-attempted operation as 0082 read it back.
        await connection.execute("UPDATE ingest_calls SET scopes = '[\"a,b\"]'")
        await connection.execute("UPDATE ingest_operations SET key = 'architecture:a,b'")
        await connection.execute(
            "INSERT INTO ingest_operations (operation_id, run_id, project_id, kind, key, state, "
            "selection) VALUES (%s, %s, 'shop', 'discovery', 'behaviour:c,d', 'requested', "
            '\'["c", "d"]\')',
            (uuid.uuid7(), uuid.UUID(identity)),
        )
        await connection.execute(_upgrade_of_round_two())  # type: ignore[arg-type]
    with pytest.raises(runs.Refused, match="was made for"):
        await calls._replay(
            database, "shop", "old",
            calls.request_asked(str(uuid.uuid7()), "architecture", ("a,b",), None, False),
        )  # fmt: skip
    by_stage = {each["key"].split(":", 1)[0]: each for each in await operations(database)}
    assert by_stage["architecture"]["key"] == calls.operation_key("architecture", ("a,b",))
    assert by_stage["behaviour"]["state"] == "superseded"
    assert await calls.next_owed(database, identity) is None

    # A call from before I-10, its end uncertain: its operation stays bound.
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', lease_rule = false, scopes = "
            "'[\"billing\"]', provider_ended_at = NULL, released_at = NULL"
        )
        await connection.execute(
            "UPDATE ingest_operations SET state = 'owed', key = 'architecture:billing' "
            "WHERE key LIKE 'architecture:%%'"
        )
        await connection.execute(_upgrade_of_round_two())  # type: ignore[arg-type]
    by_stage = {each["key"].split(":", 1)[0]: each for each in await operations(database)}
    assert by_stage["architecture"]["state"] == "bound"
    assert await calls.next_owed(database, identity) is None
    with pytest.raises(runs.Refused):
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("billing",)
        )
    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_calls SET provider_ended_at = clock_timestamp()")
    with pytest.raises(runs.Refused, match=f"--retry {first['call']}"):
        await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("billing",)
        )
    assert len(provider.requests) == 1
    retried = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("billing",),
        retry=first["call"],
    )  # fmt: skip
    assert retried["state"] == "applied" and len(provider.requests) == 2


async def test_a_kept_call_a_refresh_plan_asked_for_is_the_plans_to_retry(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B2.15, B2.13: a kept attempt bound to a refresh plan operation is retried by
    the plan, and not apart; the doctor names only the plan's command; and a walker on
    its way does not reopen an operation the operator skipped."""
    from relay.cli import doctor
    from relay.ingest import refresh_flow

    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    plan_operation = uuid.uuid7()
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET gives_up_at = ended_at - interval '1 second'"
        )
    kept = await calls.apply(database, waiting["call_id"])
    assert kept["state"] == "kept"
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
            "target, input_digest, state, call_id) VALUES (%s, %s, %s, 0, 'reanalyse', '{}', 'd', "
            "'consumed_no_result', %s)",
            (plan_operation, uuid.UUID(identity), uuid.uuid7(), waiting["call_id"]),
        )
    provider = StandIn(replying(claim("again")))

    async def refused_and_left_out() -> None:
        with pytest.raises(runs.Refused, match=f"--retry {plan_operation}"):
            await calls.discover(
                database, provider, means, project="shop", run=identity,
                retry=str(waiting["call_id"]),
            )  # fmt: skip
        assert provider.requests == []
        owed = {each.what: each for each in await doctor._ingest_left(database)}["owed discovery"]
        assert str(waiting["call_id"]) not in owed.do and owed.ok, owed

    await refused_and_left_out()
    # The plan's retry has let go of the call before its successor is admitted: the call
    # is still the plan's, in its attempts (I-10-B3.13).
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_refresh_operations SET state = 'planned', call_id = NULL, attempts = %s",
            (psycopg_json([{"call": str(waiting["call_id"]), "outcome": None}]),),
        )
    await refused_and_left_out()
    # A walker that read the old call's outcome does not settle the operation with it,
    # now that it is bound to no call (I-10-B3.12).
    await refresh_flow._set(
        database, plan_operation, "consumed_no_result", {"late": True},
        ("call_id", waiting["call_id"]),
    )  # fmt: skip
    async with database.connection() as connection:
        row = await (
            await connection.execute("SELECT state FROM ingest_refresh_operations")
        ).fetchone()
    assert row is not None and row["state"] == "planned"

    async with database.connection() as connection:
        await connection.execute("UPDATE ingest_refresh_operations SET state = 'skipped'")
    await refresh_flow._set(database, plan_operation, "consumed_no_result", {"late": True})
    async with database.connection() as connection:
        row = await (
            await connection.execute("SELECT state FROM ingest_refresh_operations")
        ).fetchone()
    assert row is not None and row["state"] == "skipped"


async def test_a_named_request_is_held_to_itself_whatever_was_waiting_or_done(
    database: AsyncConnectionPool,
    shop: Path,
    shell: dict[str, str],
    means: calls.Means,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-10-B3.1, B3.2, B3.3: a request that finds another call's reply waiting applies
    it and is still made as it asked; a request given the receipt by another command
    meanwhile is given it too; and a discovery done while a command was on its way to
    the allowance is its receipt, not a refusal."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity, calls_allowed=3)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    provider = StandIn(replying(claim("rate")), replying(claim("more")))
    web = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("web",),
        request_id="x",
    )  # fmt: skip
    assert web["state"] == "applied" and web["call"] != str(waiting["call_id"])
    states = {str(each["call_id"]): each["state"] for each in await call_rows(database)}
    assert states[str(waiting["call_id"])] == "applied"
    again = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("web",),
        request_id="x",
    )  # fmt: skip
    assert again["replayed"] is True and again["call"] == web["call"]
    assert len(provider.requests) == 1

    # Two commands of one fresh request, both past its first lookup: the second finds it
    # given the receipt by the first.
    replay = calls._replay
    passes: list[str] = []

    async def missed_once(*given: Any, **more: Any) -> Any:
        passes.append("lookup")
        if len(passes) == 1:
            return None
        return await replay(*given, **more)

    with monkeypatch.context() as patched:
        patched.setattr(calls, "_replay", missed_once)
        async with database.connection() as connection:
            await connection.execute(
                "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, "
                "made) VALUES ('shop', 'y', 'discovery', %s, %s, %s)",
                (uuid.UUID(identity),
                 psycopg_json(calls.request_asked(identity, means.stage, ("web",), None, False)),
                 psycopg_json({"call": web["call"]})),
            )  # fmt: skip
        second = await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("web",),
            request_id="y",
        )  # fmt: skip
    assert second["call"] == web["call"] and len(provider.requests) == 1

    # One call left: a command reads its discovery as owed, and another does it before
    # the first reaches the allowance.
    await allowed(database, identity, calls_allowed=3)
    headroom = calls._headroom
    meanwhile: list[dict[str, Any]] = []

    async def done_first(connection: Any, run: dict[str, Any]) -> None:
        if not meanwhile:
            meanwhile.append({})
            meanwhile.append(await calls.discover(
                database, provider, means, project="shop", run=identity, scopes=("billing",)))  # fmt: skip
        await headroom(connection, run)

    with monkeypatch.context() as patched:
        patched.setattr(calls, "_headroom", done_first)
        late = await calls.discover(
            database, provider, means, project="shop", run=identity, scopes=("billing",)
        )
    assert meanwhile[1]["state"] == "applied"
    assert late["done_before"] is True and late["call"] == meanwhile[1]["call"]
    assert len(provider.requests) == 2


async def test_a_retry_of_another_selection_puts_nothing_on_record(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B3.4: a retry that names a kept call of another selection is refused, and no
    operation is made for a resume to take up; the retry that names its selection is
    made."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    waiting = await returned_and_waiting(
        database, means, identity, claim("adds"), scopes=("billing",)
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET gives_up_at = ended_at - interval '1 second'"
        )
    assert (await calls.apply(database, waiting["call_id"]))["state"] == "kept"
    before = len(await operations(database))
    provider = StandIn(replying(claim("again")))
    with pytest.raises(runs.Refused, match="--scope billing --retry"):
        await calls.discover(
            database, provider, means, project="shop", run=identity,
            retry=str(waiting["call_id"]),
        )  # fmt: skip
    assert len(await operations(database)) == before
    assert await calls.next_owed(database, identity) is None and provider.requests == []
    retried = await calls.discover(
        database, provider, means, project="shop", run=identity, scopes=("billing",),
        retry=str(waiting["call_id"]),
    )  # fmt: skip
    assert retried["state"] == "applied"


async def test_a_call_marked_uncertain_before_tokens_is_released(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B3.8: a call recovery marked uncertain before I-10 has no token; the Product
    Owner's release of it, as shown, is recorded."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    first = await calls.discover(
        database, StandIn(replying(claim("adds"))), means, project="shop", run=identity
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', provider_ended_at = NULL, "
            "issued_token = NULL, owner = NULL, process_host = 'gone-host', "
            "gives_up_at = clock_timestamp() - interval '1 minute'"
        )
        shown = calls.release_as_shown(await calls.releasable(connection, "shop", first["call"]))
    async with database.connection() as connection, connection.transaction():
        released = await calls.release(connection, "shop", first["call"], shown, "po", "r-1")
    assert released is not None


def _upgrade_of_round_three() -> str:
    return (
        Path(__file__).resolve().parents[2]
        / "src/relay/persistence/migrations/0084_ingest_upgrade_repaired.sql"
    ).read_text()


async def _a_call_like(connection: Any, call: Any, **changed: Any) -> uuid.UUID:
    """Another call on record, as `call` is but for what is changed."""
    made = uuid.uuid7()
    # A statement of this kind takes no parameter: the identity is one Relay made.
    await connection.execute(
        f"CREATE TEMP TABLE copied AS SELECT * FROM ingest_calls WHERE call_id = '{uuid.UUID(str(call))}'"  # type: ignore[arg-type]
    )
    sets = ", ".join(f"{name} = %s" for name in changed)
    await connection.execute(
        f"UPDATE copied SET call_id = %s, request_id = NULL, operation_id = NULL, {sets}",
        (made, *changed.values()),
    )
    await connection.execute("INSERT INTO ingest_calls SELECT * FROM copied")
    await connection.execute("DROP TABLE copied")
    return made


async def test_the_second_upgrade_repairs_what_the_first_could_not(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10-B3.5, B3.6, B3.7, B3.8, by 0084: a selection set aside whose request says what
    it was is owed again; an operation whose key is another selection's is set aside; a
    single selector never attempted is keyed as keys are now; a request whose call
    retried a kept one is held to that retry; and an operation left requested on a call
    from before I-10 whose end is uncertain is bound."""
    identity = await a_run(database, shell, shop)
    await allowed(database, identity)
    run = uuid.UUID(identity)
    waiting = await returned_and_waiting(database, means, identity, claim("adds"))
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET gives_up_at = ended_at - interval '1 second'"
        )
    kept = waiting["call_id"]
    assert (await calls.apply(database, kept))["state"] == "kept"
    retried = await calls.discover(
        database, StandIn(replying(claim("again"))), means, project="shop", run=identity,
        retry=str(kept), request_id="rr",
    )  # fmt: skip
    set_aside, single, legacy, old, new = (uuid.uuid7() for _ in range(5))
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_requests SET asked = jsonb_set(asked, '{retry}', 'null') "
            "WHERE request_id = 'rr'"
        )
        literal = await _a_call_like(
            connection, retried["call"], stage="behaviour", scopes=psycopg_json(["a,b"])
        )
        uncertain = await _a_call_like(
            connection, retried["call"], stage="behaviour", scopes=psycopg_json(["legacy"]),
            state="uncertain", lease_rule=False,
        )  # fmt: skip
        rows = [
            (
                set_aside,
                "behaviour:billing,web (set aside at the upgrade: x)",
                "superseded",
                ["billing", "web"],
                None,
                "its selection could not be read back with certainty when Relay was upgraded",
            ),
            (single, "behaviour:a\\b", "requested", ["a\\b"], None, None),
            (legacy, "behaviour:legacy", "requested", ["legacy"], uncertain, None),
            (old, "behaviour:a,b", "done", ["a,b"], literal, None),
            (new, calls.operation_key("behaviour", ("a,b",)), "requested", ["a,b"], None, None),
        ]
        for operation, key, state, selection, attempt, why in rows:
            await connection.execute(
                "INSERT INTO ingest_operations (operation_id, run_id, project_id, kind, key, state, "
                "selection, attempt, why) VALUES (%s, %s, 'shop', 'discovery', %s, %s, %s, %s, %s)",
                (operation, run, key, state, psycopg_json(selection), attempt, why),
            )
        await connection.execute(
            "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, "
            "operation_id) VALUES ('shop', 'capped', 'discovery', %s, %s, %s)",
            (run, psycopg_json(calls.request_asked(identity, "behaviour", ("billing", "web"),
                                                   None, False)), set_aside),
        )  # fmt: skip
        await connection.execute(_upgrade_of_round_three())  # type: ignore[arg-type]
    by_id = {each["operation_id"]: each for each in await operations(database)}
    assert by_id[set_aside]["state"] == "requested"
    assert by_id[set_aside]["key"] == calls.operation_key("behaviour", ("billing", "web"))
    assert by_id[old]["state"] == "superseded" and "set aside" in by_id[old]["key"]
    assert by_id[new]["key"] == calls.operation_key("behaviour", ("a,b",))
    assert by_id[single]["key"] == calls.operation_key("behaviour", ("a\\b",))
    assert by_id[legacy]["state"] == "bound"
    replayed = await calls._replay(
        database, "shop", "rr", calls.request_asked(identity, means.stage, (), str(kept), False)
    )
    assert replayed is not None and replayed["call"] == retried["call"]
