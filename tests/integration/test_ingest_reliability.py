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
    database: AsyncConnectionPool, means: calls.Means, identity: str, *given: dict[str, Any]
) -> dict[str, Any]:
    """A discovery whose reply is recorded, and whose command is lost before applying it."""

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    with pytest.raises(Killed):
        await calls.discover(
            database, StandIn(replying(*given)), means, project="shop", run=identity, hold=dies
        )
    [waiting] = [each for each in await call_rows(database) if each["state"] == "returned"]
    return waiting


async def test_the_same_request_sent_again_is_the_same_call(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-10, C-1, C-2: duplicate submission. A request sent again, after its call was
    applied, makes no call and gives its receipt; a fresh request is a deliberate repeat."""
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
    repeat = await calls.discover(
        database, provider, means, project="shop", run=identity, request_id="r-2"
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
        await connection.execute(upgrade.split("\n", 3)[3])  # type: ignore[arg-type]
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
        f"relay ingest discover --retry {first['call']} --project shop"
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
        assert said == b"relay: held at returned\n", said
    finally:
        os.kill(held.pid, signal.SIGKILL)
        held.wait(timeout=10)
    assert [each["state"] for each in await call_rows(database)] == ["returned"]

    following = with_no_terminal(["ingest", "discover", "--finish"], shell, root)
    assert following.code == 0, following.printed
    rows = await call_rows(database)
    assert [each["state"] for each in rows] == ["applied"] and _launched(cli) == 1
    async with database.connection() as connection:
        recorded = await (
            await connection.execute("SELECT count(*) AS n FROM ingest_claims")
        ).fetchone()
    assert recorded is not None and recorded["n"] == 2
