"""A roadmap's review through every process of an installation (slice 4, S4-1.12): the
control plane, a worker of the Analyst and one of the counterpart, each its own operating-
system process, with the providers stood in for. A challenge, a rebuttal, every process
stopped and started again, the blocker standing past the cap, and the Product Owner's
decision at the dispute's gate."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from relay.application import authority
from relay.application.boundaries import Boundaries
from relay.providers.boundary_suite import Observation, SuiteResult
from relay.providers.claude import _NEEDED_TO_START
from relay.providers.codex import CodexAdapter
from relay.providers.codex_suite import codex_boundary_digest, codex_runtime_for, host_identity
from relay.runtime import configure, wake
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_processes import STATED, Running, running  # noqa: F401
from tests.integration.test_roadmap_task import S1, proposing
from tests.integration.trunk_world import PROJECT

CODEX = Path(__file__).resolve().parent.parent / "fixtures" / "codex" / "acting_codex.py"
PASSPHRASE = "a passphrase of the test's"
CLAIM = "exports are zero-rated, and the story says every sale"
REBUTTED = {
    "outcome": "delivered",
    "assumptions": [],
    "delivered": {
        "findings": [{"finding": "__FINDING__", "verdict": "rebutted", "why": "UK only"}],
        "then": "restate",
    },
}


async def until(processes: Running, sql: str, wanted: object, within: float = 120.0) -> None:
    try:
        async with asyncio.timeout(within):
            while await processes.world.column(sql) != [wanted]:
                await asyncio.sleep(0.3)
    except TimeoutError:
        # Where it stood, to see why.
        for query in (
            (
                "SELECT jsonb_build_object('kind', kind, 'role', role, 'state', state, 'parked', "
                "parked) FROM assignments ORDER BY created_at"
            ),
            (
                "SELECT jsonb_build_object('role', role, 'state', state, 'reason', reason) "
                "FROM invocations ORDER BY started_at"
            ),
            "SELECT jsonb_build_object('n', number, 'state', state) FROM exchange_rounds",
            (
                "SELECT jsonb_build_object('type', event_type, 'payload', payload) FROM events "
                "ORDER BY sequence"
            ),
        ):
            print(await processes.world.column(query))
        for process in processes.started:
            print(processes.said(process))
        raise


@pytest.mark.timeout(600)
async def test_a_dispute_reaches_its_gate_across_a_restart_of_every_process(
    running: Running,  # noqa: F811
    tmp_path: Path,
) -> None:
    world = running.world
    # The Analyst: a proposal, and a rebuttal naming the finding it is shown.
    # The response's briefing has the roadmap's words in it too: its own come first.
    go_on = tmp_path / "the-analyst-may-answer"
    script = {
        # Held before it answers, until the first counterpart has been stopped (S4-S4-3.7).
        "was reviewed by an independent counterpart": [
            {"__wait_for__": str(go_on), "reply": REBUTTED}
        ],
        **json.loads((running.cli / "script.json").read_text()),
        "You propose the roadmap": [proposing(S1)],
    }
    (running.cli / "script.json").write_text(json.dumps(script))
    # The counterpart: a challenge in round 1; in round 2 the finding stands.
    home = tmp_path / "codex-standin"
    home.mkdir()
    challenge = {
        "disposition": "CHALLENGE",
        "findings": [
            {"claim": CLAIM, "evidence": "VAT rules", "resolution": "say so", "blocking": True}
        ],
    }
    (home / "script.json").write_text(json.dumps([
        {"when": "Round 1 of", "review": challenge},
        {"when": "Round 2 of", "review": {"disposition": "CHALLENGE", "verdict": "stands"}},
    ]))  # fmt: skip
    codex = tmp_path / "codex"
    codex.write_text(f'#!/bin/sh\nCODEX_STANDIN="{home}" exec "{sys.executable}" "{CODEX}" "$@"\n')
    codex.chmod(0o755)
    agents = tmp_path / "codex-agents"
    agents.mkdir()
    (agents / "alf-user-story-writer.toml").write_text('developer_instructions = "Review."\n')
    state = tmp_path / "host"
    running.environment["RELAY_STATE"] = str(state)
    host = host_identity(state)
    await configure(
        world.database,
        codex_cli=str(codex),
        codex_definitions=[str(agents)],
        counterpart={"roadmap": {"policy": "best_effort", "provider": "codex",
                                 "model": "gpt-6-luna", "effort": "low", "calls": 4,
                                 "rounds": 2}},
    )  # fmt: skip
    await authority.set_first(world.database, PASSPHRASE)
    await authority.state_policy(world.database, PASSPHRASE, STATED, "ops", host=host)
    # This host's pass, as `relay doctor --boundary --counterpart` would record it, of the
    # runtime the counterpart worker will work out for its call.
    adapter = CodexAdapter(
        str(codex),
        environment={k: v for k, v in running.environment.items() if k in _NEEDED_TO_START},
    )
    runtime = codex_runtime_for(adapter, host, STATED, "gpt-6-luna", "low")
    await Boundaries(world.database).record(
        SuiteResult("counterpart", codex_boundary_digest(runtime), runtime,
                    (Observation("taken as seen by this test", True, ""),), None)
    )  # fmt: skip

    def start_everything() -> None:
        running.start("up")
        running.start("worker", "start", "--role", "analyst")
        running.start("worker", "start", "--role", "counterpart")

    start_everything()
    first_counterpart = running.started[-1]
    await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await wake(world.database, running.installation, PROJECT)
    # Round 1 replied: the first counterpart stops before round 2 can be anyone's
    # (S4-S4-2.8), and the Analyst's rebuttal is made with no counterpart running.
    await until(running, "SELECT state FROM exchange_rounds WHERE number = 1", "replied", 240)
    first_counterpart.terminate()
    first_counterpart.wait(timeout=20)
    [gone] = await world.column("SELECT worker_id FROM workers WHERE role = 'counterpart'")
    go_on.touch()  # the Analyst may answer now
    await until(running, "SELECT state FROM exchange_rounds WHERE number = 1", "responded", 240)
    # At the restart: the rebuttal durable, round 2 owed, and no gate.
    assert await world.column("SELECT state FROM exchange_rounds WHERE number = 2") == ["owed"]
    assert await world.column("SELECT count(*) FROM gates") == [0]

    running.stop_all()
    running.started.clear()
    start_everything()

    await until(running, "SELECT outcome FROM exchanges", "not_agreed", 240)
    # Round 2 was served by a counterpart worker of the second start, and said it stands.
    [served] = await world.column(
        "SELECT v.worker_id FROM invocations v JOIN exchange_rounds r ON "
        "v.assignment_id = r.review_by WHERE r.number = 2 AND v.state = 'applied'"
    )
    assert served != gone
    assert await world.column("SELECT disposition FROM exchange_rounds WHERE number = 2") == [
        "CHALLENGE"
    ]
    [gate] = await world.column(
        "SELECT gate_id FROM gates WHERE kind = 'roadmap' AND state = 'open'"
    )
    [manifest] = await world.column(f"SELECT manifest FROM gates WHERE gate_id = '{gate}'")
    assert isinstance(manifest, dict)
    [standing] = manifest["review"]["outstanding"]
    assert standing["claim"] == CLAIM and standing["the_analyst_answered"]["why"] == "UK only"
    # Why it still stands, beside the rebuttal (S4-S4-2.1).
    assert [(each["round"], each.get("the_analyst") or each.get("the_counterpart"))
            for each in standing["what_was_said"]] == [(1, "rebutted"), (2, "stands")]  # fmt: skip

    await running.decide(gate, "approve")
    await running.decide(gate, "approve")  # another request: the gate is decided once

    assert await world.column(f"SELECT state FROM gates WHERE gate_id = '{gate}'") == ["decided"]
    receipts: list[Any] = await world.column(
        f"SELECT disposition FROM human_actions WHERE target = '{gate}' ORDER BY recorded_at"
    )
    assert receipts[0] == "effective" and receipts.count("effective") == 1
