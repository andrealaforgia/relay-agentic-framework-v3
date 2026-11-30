"""A reviewed roadmap approved at the command line (S4-S2-3.7): the receipt names the
material approved, on first execution and when the same request is sent again."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from psycopg_pool import AsyncConnectionPool

from relay.application import authority
from relay.application.stories import counterpart_replied
from relay.git.checkout import name_attempts_under
from relay.runtime import configure
from tests.integration.completion_world import CompletionWorld
from tests.integration.fixtures import ANALYST, PRODUCT_OWNER
from tests.integration.story_world import STANDARD_RATE
from tests.integration.test_deciding_commands import PASSPHRASE, Desk
from tests.integration.trunk_world import PROJECT


async def test_approving_a_reviewed_roadmap_prints_the_material_approved_and_so_does_a_replay(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, runner_image: str
) -> None:
    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    await configure(
        database,
        workspaces=str(tmp_path.resolve() / "workspaces"),
        mirrors=str(world.mirrors),
        image=runner_image,
        counterpart={"roadmap": {"policy": "best_effort", "provider": "codex",
                                 "model": "gpt-6-luna", "calls": 4}},
    )  # fmt: skip
    await authority.set_first(database, PASSPHRASE)
    desk = Desk(world, shell)
    try:
        await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
        [plan] = await world.column("SELECT assignment_id FROM assignments WHERE kind = 'plan'")
        await world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
            submitted_for=plan,  # type: ignore[arg-type]
        )  # fmt: skip
        async with database.connection() as connection:
            owed: Any = await (
                await connection.execute("SELECT round_id, digest FROM exchange_rounds")
            ).fetchone()
        async with database.connection() as connection, connection.transaction():
            await counterpart_replied(
                connection, owed["round_id"],
                {"disposition": "ACCEPT", "reviewed": owed["digest"], "verdicts": []},
            )  # fmt: skip
        [item] = desk.read("inbox")

        approved = desk.po("approve", item["handle"])

        assert approved.code == 0, approved.printed + approved.shown
        assert f"material approved: {owed['digest']}" in approved.printed
        [request] = re.findall(r"request (\S+)", approved.printed)
        again = desk.po("approve", item["handle"], "--request-id", request)
        assert again.code == 0 and "(as on record)" in again.printed
        assert f"material approved: {owed['digest']}" in again.printed
    finally:
        name_attempts_under("")


async def test_the_product_owner_sets_extends_and_waives_a_review_at_the_command_line(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, runner_image: str
) -> None:
    """Step 3b: `relay counterpart set` with the passphrase, for reviews that start later;
    `show`; a required review that no counterpart can be had for is an item, `relay extend`
    allows it more calls and launches nothing, and `relay waive` opens its gate."""
    from relay.application.counterparts import counterparts_wanted

    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    await configure(
        database,
        workspaces=str(tmp_path.resolve() / "workspaces"),
        mirrors=str(world.mirrors),
        image=runner_image,
    )
    await authority.set_first(database, PASSPHRASE)
    desk = Desk(world, shell)
    try:
        set_ = desk.po(
            "counterpart", "set", "--policy", "required", "--model", "gpt-6-luna",
            "--calls", "1", "--patience", "0",
        )  # fmt: skip
        assert set_.code == 0, set_.printed + set_.shown
        assert "reviews that start from now on" in set_.printed
        assert "those under way keep theirs" in set_.shown
        examined = desk.anyone("doctor", "--json")
        findings = {each["what"]: each for each in json.loads(examined.out)}
        assert findings["a worker for the counterpart"]["ok"] is False
        assert "a required review waits" in findings["a worker for the counterpart"]["do"]
        assert findings["the calls a review may make"]["ok"] is True
        shown = desk.read("counterpart", "show")
        assert shown["for_reviews_that_start_later"]["policy"] == "required"
        assert shown["for_reviews_that_start_later"]["calls"] == 1

        await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
        [plan] = await world.column("SELECT assignment_id FROM assignments WHERE kind = 'plan'")
        await world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
            submitted_for=plan,  # type: ignore[arg-type]
        )  # fmt: skip
        await counterparts_wanted(database, PROJECT)
        [item] = [each for each in desk.read("inbox") if each["kind"] == "counterpart_needed"]
        assert item["actions"] == ["retry", "waive"]

        extended = desk.po("extend", "F1", "2")
        assert extended.code == 0, extended.printed + extended.shown
        assert "launches nothing and retries nothing" in extended.shown
        assert await world.column("SELECT allowance FROM exchanges") == [3]

        waived = desk.po("waive", item["handle"])
        assert waived.code == 0, waived.printed + waived.shown
        assert "waived: its gate is open, not_reviewed" in waived.printed
        [gate] = [each for each in desk.read("inbox") if each["kind"] == "gate"]
        assert gate["evidence"]["review"]["waived_by_the_product_owner"] is True
    finally:
        name_attempts_under("")


async def test_the_counterparts_bounds_are_tried_on_this_host_for_as_many_calls_as_allowed(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, runner_image: str
) -> None:
    """`relay doctor --boundary --counterpart`: no call without `--calls`; with it, one run
    of the suite at the review's model and effort, on record as this host's pass; the same
    request sent again launches nothing."""
    import json

    from relay.providers.codex_suite import host_identity
    from tests.integration.test_codex_suite import Host

    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    stand_in = Host(tmp_path / "codex-host")
    stand_in.behaves("echo")
    await configure(
        database,
        workspaces=str(tmp_path.resolve() / "workspaces"),
        mirrors=str(world.mirrors),
        image=runner_image,
        codex_cli=str(stand_in.cli),
        counterpart={"roadmap": {"policy": "best_effort", "model": "gpt-6-luna", "calls": 4}},
    )
    await authority.set_first(database, PASSPHRASE)
    on_the_host = {**shell, "RELAY_STATE": str(stand_in.state)}
    host = host_identity(stand_in.state)
    await authority.state_policy(database, PASSPHRASE, "none: a test", "ops", host=host)
    desk = Desk(world, on_the_host)
    try:
        refused = desk.anyone("doctor", "--boundary", "--counterpart")
        assert refused.code == 1 and "Nothing was run" in refused.printed + refused.out
        assert stand_in.launched() == []

        tried = desk.anyone("doctor", "--boundary", "--counterpart", "--calls", "1")

        assert tried.code == 0, tried.printed + tried.out
        assert "ok   the bounds of the counterpart" in tried.out
        assert "Relay knows no price for them" in tried.out
        [launched] = stand_in.launched()
        assert 'model_reasoning_effort="xhigh"' in launched["argv"]
        [passed] = await world.column(
            "SELECT runtime FROM boundary_passes WHERE role = 'counterpart' AND passed"
        )
        assert isinstance(passed, dict)
        assert (passed["host"], passed["model"], passed["effort"]) == (host, "gpt-6-luna", "xhigh")
        handle = tried.out.split()[1]
        again = desk.anyone("doctor", "--boundary", "--counterpart", "--calls", "1",
                            "--request-id", handle)  # fmt: skip
        assert again.code == 0 and "as on record" in again.out, json.dumps(again.out)
        assert len(stand_in.launched()) == 1
    finally:
        name_attempts_under("")
