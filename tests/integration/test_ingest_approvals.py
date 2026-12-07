"""Ingest, slice I-3, step 1: where a project's source may go and what a run may spend.
Each is the Product Owner's decision, made at a terminal with the passphrase (D-34)."""

# ruff: noqa: F811 - the means fixture of the call tests is used here, by its name
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application.stories import set_ingest
from relay.cli.deciding import PRODUCT_OWNER
from relay.domain.story import ActionRefused, HumanAction
from relay.ingest import approvals
from tests.ingest_repository import make_repository, run
from tests.integration.person import Ran, at_a_terminal, with_no_terminal
from tests.integration.test_commands import init
from tests.integration.test_enrolment import PASSPHRASE
from tests.integration.test_ingest import events
from tests.integration.test_ingest_calls import means  # noqa: F401 - a fixture


@pytest.fixture
async def shop(database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path) -> Path:
    """A project as `relay init` makes one: registered by its remote, with the
    installation's places and the Product Owner's passphrase set (D-29)."""
    root = make_repository(tmp_path).resolve()
    run(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    run(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    enrolled = at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root)
    assert enrolled.code == 0 and "project shop: registered" in enrolled.printed, enrolled.printed
    return root


def decide(words: list[str], typed: list[str], shell: dict[str, str], root: Path) -> Ran:
    """A deciding command, at a terminal, in the project's checkout."""
    return at_a_terminal(words, typed, shell, root)


def request_of(printed: str) -> str:
    found = re.search(r"^request (\S+)", printed, re.MULTILINE)
    assert found is not None, printed
    return found.group(1)


async def stands(database: AsyncConnectionPool) -> dict[str, object] | None:
    async with database.connection() as connection:
        return await approvals.latest(connection, "shop", "claude")


async def test_source_is_approved_for_a_provider_by_the_product_owner_and_until_a_time(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    assert (
        "approved for no provider" in with_no_terminal(["ingest", "allowed"], shell, shop).printed
    )

    allowed = decide(["ingest", "allow", "claude", "--days", "7"], [PASSPHRASE], shell, shop)

    assert allowed.code == 0, allowed.printed
    # Said in full on the terminal the passphrase is then read from.
    for said in (
        "you are about to approve this project's source being given to claude, for 7 day(s)",
        "Never: a file matching the sensitive-file rules",
        "Uncommitted source is not covered",
        "none is applied",
        "That is best effort",
    ):
        assert said in " ".join(allowed.shown.split()), said
    assert allowed.shown.index("about to approve") < allowed.shown.lower().index("passphrase")
    assert "effective: the source of shop may be given to claude until" in allowed.printed
    assert "committed source only" in allowed.printed
    now = await stands(database)
    assert now is not None and (now["revision"], now["in_force"], now["with_uncommitted"]) == (
        1,
        True,
        False,
    )
    listed = json.loads(with_no_terminal(["ingest", "allowed", "--json"], shell, shop).out)[
        "approvals"
    ]
    assert [(each["provider"], each["in_force"]) for each in listed] == [("claude", True)]
    first = request_of(allowed.printed)

    # Wider, as another revision; and what it replaces is said.
    wider = decide(
        ["ingest", "allow", "claude", "--with-uncommitted"],
        [PASSPHRASE],
        shell,
        shop,
    )
    assert wider.code == 0 and "UNCOMMITTED SOURCE IS COVERED" in wider.shown
    assert "This replaces revision 1" in " ".join(wider.shown.split())
    assert "uncommitted source a run kept" in wider.printed
    assert (await stands(database) or {})["revision"] == 2

    # Withdrawn: what it does not undo is said before the passphrase.
    # A call under way is named: withdrawing does not stop it.
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, owner, scopes, "
            "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
            "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at) VALUES "
            "(%s, %s, 'shop', 'architecture', 'archaeologist', %s, '[]', 'claude', 'm', '{}', 2, "
            "%s, 'd', 'p', 'b', 'k', 1, clock_timestamp() + interval '1 hour')",
            (uuid.uuid7(), uuid.UUID(made), uuid.uuid7(), uuid.uuid7()),
        )
    withdrawn = decide(["ingest", "disallow", "claude"], [PASSPHRASE], shell, shop)
    assert withdrawn.code == 0, withdrawn.printed
    assert "Under way now, and not stopped by this: call" in withdrawn.shown
    assert f"of run {made}" in " ".join(withdrawn.shown.split())
    assert "may still send what it was admitted to send" in " ".join(withdrawn.shown.split())
    now = await stands(database)
    assert now is not None and (now["revision"], now["standing"], now["in_force"]) == (
        3,
        "withdrawn",
        False,
    )
    assert "withdrawn (revision 3)" in with_no_terminal(["ingest", "allowed"], shell, shop).printed

    # The first request sent again is answered with its receipt. It gives no access.
    again = decide(
        ["ingest", "allow", "claude", "--days", "7", "--request-id", first],
        [],
        shell,
        shop,
    )
    assert (
        again.code == 0
        and "(as on record)" in again.printed
        and "passphrase" not in again.shown.lower()
    )
    assert (await stands(database) or {})["revision"] == 3
    # And the same identity asking for something else is refused.
    other = decide(
        ["ingest", "allow", "claude", "--days", "8", "--request-id", first],
        [],
        shell,
        shop,
    )
    assert other.code != 0 and "a request for something else" in other.printed
    assert decide(["ingest", "disallow", "claude"], [PASSPHRASE], shell, shop).code != 0
    assert [each for each in await events(database) if "source_appr" in each] == [
        "ingest.source_approved", "ingest.source_approved", "ingest.source_approval_withdrawn",
    ]  # fmt: skip

    # Past its time, an approval is not in force, by the database's clock.
    assert (
        decide(
            ["ingest", "allow", "claude", "--days", "1"],
            [PASSPHRASE],
            shell,
            shop,
        ).code
        == 0
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_source_approvals SET stated_at = stated_at - interval '2 days', "
            "until = until - interval '2 days' WHERE revision = 4"
        )
    assert (await stands(database) or {})["in_force"] is False
    assert "expired (revision 4)" in with_no_terminal(["ingest", "allowed"], shell, shop).printed

    # What cannot be asked.
    for wrong in (
        ["ingest", "allow", "gpt"], ["ingest", "allow", "claude", "--days", "0"],
        ["ingest", "allow", "claude", "--days", "400"], ["ingest", "allow"],
        ["ingest", "allow", "claude", "--calls", "3"], ["ingest", "disallow", "claude", "--days", "3"],
        ["ingest", "allow", "claude", "--dry-run"],
    ):  # fmt: skip
        refused = decide(wrong, [PASSPHRASE], shell, shop)
        assert refused.code != 0 and "passphrase" not in refused.shown.lower(), wrong
    assert (await stands(database) or {})["revision"] == 4
    wrong_passphrase = decide(["ingest", "allow", "claude"], ["not it at all"], shell, shop)
    assert wrong_passphrase.code != 0 and (await stands(database) or {})["revision"] == 4


async def test_a_decision_is_held_to_what_stood_when_it_was_shown(
    database: AsyncConnectionPool, shop: Path
) -> None:
    """A stale confirmation says which decision changed, and changes nothing (I-3-R2.6)."""

    def action(request: str, **payload: str) -> HumanAction:
        return HumanAction(PRODUCT_OWNER, request, "ingest", "ingest_allow", payload)

    said = {"asked": "allow|claude|30|no", "provider": "claude", "days": "30", "uncommitted": "no"}
    first = await set_ingest(database, "shop", action("r1", **said, as_shown="none"))
    assert first.disposition == "effective"
    stale = await set_ingest(database, "shop", action("r2", **said, as_shown="none"))
    assert stale.disposition == "stale"
    assert "the approval of claude for this project's source has changed" in stale.outcome
    assert (await stands(database) or {})["revision"] == 1
    replayed = await set_ingest(database, "shop", action("r1", **said, as_shown="none"))
    assert replayed.outcome == first.outcome and (await stands(database) or {})["revision"] == 1
    with pytest.raises(ActionRefused):
        await set_ingest(database, "shop", action("r3", **said))  # not what the action carries

    # Shown while in force, and run out before it was confirmed: that is another thing
    # to decide about, and nothing changes (I-3-B1.10).
    shown = approvals.as_shown(await stands(database))
    assert shown == "revision 1, in force"
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_source_approvals SET stated_at = stated_at - interval '2 days', "
            "until = clock_timestamp() - interval '1 second'"
        )
    assert approvals.as_shown(await stands(database)) == "revision 1, expired"
    late = await set_ingest(database, "shop", action("r4", **said, as_shown=shown))
    assert late.disposition == "stale" and (await stands(database) or {})["revision"] == 1


async def test_what_a_run_may_spend_is_set_by_the_product_owner(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-3.3, I-3-R2.6."""
    made = with_no_terminal(["ingest", ".", "--budget", "25", "--json"], shell, shop)
    run = json.loads(made.out)["run"]

    async def allowance() -> tuple[object, ...]:
        async with database.connection() as connection:
            found = await approvals.allowance(connection, "shop", run)
        assert found is not None
        return (
            found["call_limit"],
            found["cost_limit_usd"],
            found["calls_admitted"],
            found["allowance_revision"],
        )

    # What `--budget` recorded at ingest is a note, and not an allowance.
    assert await allowance() == (None, None, 0, 0)
    only_money = decide(["ingest", "limit", run, "--budget", "5"], [PASSPHRASE], shell, shop)
    assert only_money.code != 0 and "no allowance yet: give --calls" in only_money.printed
    assert await allowance() == (None, None, 0, 0)

    both = decide(
        ["ingest", "limit", run, "--calls", "3", "--budget", "5"],
        [PASSPHRASE],
        shell,
        shop,
    )
    assert both.code == 0, both.printed
    shown = " ".join(both.shown.split())
    assert "no allowance: it can make no call" in shown and "--budget 25 was recorded" in shown
    assert "is not an allowance" in shown and "it is not your bill" in shown
    assert (
        "may make 3 ingestion call(s) in all, 0 admitted so far; and spend at most $5"
        in both.printed
    )
    async with database.connection() as connection:
        await connection.execute("UPDATE ingestion_runs SET calls_admitted = 2")

    # Calls alone: the cost limit and what was admitted are kept.
    more = decide(["ingest", "limit", run, "--calls", "6"], [PASSPHRASE], shell, shop)
    assert more.code == 0 and "6 call(s)" not in more.shown and "3 call(s) in all" in more.shown
    assert [str(each) for each in await allowance()] == ["6", "5", "2", "2"]
    none = decide(["ingest", "limit", run, "--budget", "none"], [PASSPHRASE], shell, shop)
    assert none.code == 0 and [str(each) for each in await allowance()] == ["6", "None", "2", "3"]
    assert (await events(database)).count("ingest.allowance_set") == 3
    # Held to the allowance as it was shown: one set since is another, and nothing changes.
    stale = await set_ingest(
        database,
        "shop",
        HumanAction(
            PRODUCT_OWNER, "late", "ingest", "ingest_limit",
            {"asked": f"limit|{run}|9|keep", "run": run, "calls": "9", "cost_usd": "keep",
             "as_shown": "allowance 1"},
        ),
    )  # fmt: skip
    assert (
        stale.disposition == "stale"
        and "allowance has been set since it was shown" in stale.outcome
    )
    assert [str(each) for each in await allowance()] == ["6", "None", "2", "3"]

    for wrong in (
        ["ingest", "limit", run], ["ingest", "limit", run, "--calls", "many"],
        ["ingest", "limit", run, "--calls", "none"], ["ingest", "limit", run, "--budget", "-1"],
        ["ingest", "limit", "00000000-0000-7000-8000-000000000000", "--calls", "1"],
        ["ingest", "limit", run, "--calls", "2", "--days", "3"],
    ):  # fmt: skip
        refused = decide(wrong, [PASSPHRASE], shell, shop)
        assert refused.code != 0, wrong
    assert [str(each) for each in await allowance()] == ["6", "None", "2", "3"]


async def test_a_call_whose_host_is_gone_is_released_by_the_product_owner(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: Any
) -> None:
    """I-10, D-43, C-5: a call past its deadline whose provider's end could not be seen
    holds its run up until the Product Owner releases it, with the passphrase. A
    release is recorded apart from an observed end, and is sent again as itself."""
    from relay.ingest import calls
    from tests.integration.test_ingest_calls import StandIn, allowed, claim, replying

    made = with_no_terminal(["ingest", ".", "--json"], shell, shop)
    run_id = json.loads(made.out)["run"]
    await allowed(database, run_id)
    first = await calls.discover(
        database, StandIn(replying(claim("adds"))), means, project="shop", run=run_id, again=True
    )
    # As a call made on another host, whose caller died there, is found here.
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', owner = NULL, provider_ended_at = NULL, "
            "process_host = 'gone-host', gives_up_at = clock_timestamp() - interval '1 minute'"
        )
    provider = StandIn(replying(claim("rate")))
    with pytest.raises(calls.Refused, match=f"relay ingest release {first['call']}"):
        await calls.discover(database, provider, means, project="shop", run=run_id, again=True)
    assert provider.requests == []

    released = decide(["ingest", "release", first["call"]], [PASSPHRASE], shell, shop)
    assert released.code == 0, released.printed
    shown = " ".join(released.shown.split())
    assert "made on gone-host" in shown and "it ends nothing, and counts no cost as known" in shown
    assert "is released: the run may admit its next call" in released.printed
    request = request_of(released.printed)
    # The same request sent again is the same receipt; a fresh one changes nothing.
    again = decide(
        ["ingest", "release", first["call"], "--request-id", request], [PASSPHRASE], shell, shop
    )
    assert again.code == 0 and "is released" in again.printed, again.printed
    fresh = decide(["ingest", "release", first["call"]], [PASSPHRASE], shell, shop)
    assert fresh.code != 0 and "already released" in fresh.printed, fresh.printed
    async with database.connection() as connection:
        row = await (await connection.execute("SELECT * FROM ingest_calls")).fetchone()
    assert row is not None and row["released_at"] is not None
    assert row["provider_ended_at"] is None and row["release"]["request"] == request
    assert (await events(database)).count("ingest.call_released") == 1
    # The run admits its next call.
    assert (
        await calls.discover(database, provider, means, project="shop", run=run_id, again=True)
    )["state"] == "applied"
    # Only an uncertain call past its deadline is released.
    assert decide(["ingest", "release", str(uuid.uuid4())], [PASSPHRASE], shell, shop).code != 0
