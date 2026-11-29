"""A reviewed roadmap approved at the command line (S4-S2-3.7): the receipt names the
material approved, on first execution and when the same request is sent again."""

from __future__ import annotations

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
