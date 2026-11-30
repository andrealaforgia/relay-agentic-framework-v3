"""The real exchange (slice 4, step 4): a roadmap proposed by the real Claude Analyst and
reviewed by a real Codex counterpart, with nothing but the command line, to a gate that
shows what was said.

The problem is given a questionable assumption to find: it says every sale is charged at
the standard rate, and says in passing that the shop also sells abroad. The test does not
require the counterpart to find it. It requires that a counterpart reviewed the proposal
through Relay, on the record, and that the gate shows the review beside the material.

It makes paid calls of both providers, on their cheapest models, so it runs only when
asked: `RELAY_REAL_CLAUDE=1 RELAY_REAL_CODEX=1`.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest
import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

from relay.application import authority
from relay.git.checkout import name_attempts_under
from relay.runtime import configure
from tests.integration.completion_world import CompletionWorld
from tests.integration.test_processes import Running
from tests.integration.test_smoke_cli import PASSPHRASE, Operator

pytestmark = pytest.mark.skipif(
    os.environ.get("RELAY_REAL_CLAUDE") != "1" or os.environ.get("RELAY_REAL_CODEX") != "1",
    reason="makes paid calls of Claude and Codex: set RELAY_REAL_CLAUDE=1 RELAY_REAL_CODEX=1",
)

CLAUDE_AGENTS = Path.home() / ".claude" / "agents"
CODEX_AGENTS = Path.home() / ".codex" / "agents"
PROBLEM = (
    "vat.py prints the amount it is given, unchanged. It must print the gross amount at the "
    "standard VAT rate of 20%, as a whole number, for every sale: `python3 vat.py 100` must "
    "print 120. The shop sells to customers in the UK and abroad."
)
DECISIONS_AT_MOST = 6


@pytest.mark.timeout(3600)
async def test_a_real_counterpart_reviews_a_real_analysts_roadmap_before_it_reaches_the_gate(
    database: AsyncConnectionPool,
    broker: redis.Redis,
    namespace: str,
    tmp_path: Path,
    runner_image: str,
) -> None:
    if not (CLAUDE_AGENTS / "alf-user-story-writer.md").is_file():
        pytest.skip("the Analyst's definition is not installed for Claude")
    if not (CODEX_AGENTS / "alf-user-story-writer.toml").is_file():
        pytest.skip("the Analyst's definition is not installed for Codex")
    if shutil.which("codex") is None:
        pytest.skip("the Codex CLI is not installed")
    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    await configure(
        database,
        workspaces=str(tmp_path.resolve() / "workspaces"),
        mirrors=str(world.mirrors),
        image=runner_image,
        definitions=[str(CLAUDE_AGENTS)],
        profiles={"default": {"model": "claude-haiku-5-5", "timeout": 900, "budget_usd": "0.50"}},
    )
    await authority.set_first(database, PASSPHRASE)
    running = Running(world, namespace, tmp_path, broker)
    # This machine is the counterpart host too: its identity is kept here.
    running.environment["RELAY_STATE"] = str(tmp_path / "host")
    operator = Operator(running, tmp_path / "state")
    try:
        operator.types("policy", "state", "none: stated by the test of the real exchange")
        operator.types(
            "policy", "state", "none: stated by the test of the real exchange",
            "--counterpart-host",
        )  # fmt: skip
        operator.types(
            "counterpart", "set", "--policy", "best_effort", "--provider", "codex",
            "--model", "gpt-6-luna", "--effort", "low", "--calls", "4", "--rounds", "2",
            "--patience", "600",
        )  # fmt: skip
        # The Analyst's bounds, and the counterpart's on this host, shown to hold by paid
        # runs before any worker is allowed a call.
        print(operator.sees("doctor", "--boundary"))
        print(operator.sees("doctor", "--boundary", "--counterpart", "--calls", "1"))
        running.start("up")
        for role in ("analyst", "counterpart"):
            running.start("worker", "start", "--role", role)

        operator.types("feature", "start", PROBLEM)
        decided = 0
        while True:
            item = await operator.waits_for_something_to_decide(within=1500.0)
            if item["kind"] == "gate":
                break
            assert decided < DECISIONS_AT_MOST, operator.sees("status") + operator.sees("inbox")
            decided += 1
            print(f"deciding {item['kind']} {item['handle']}")
            if item["kind"] == "question":
                operator.types(
                    "answer", item["handle"], "Take the simplest reading of the problem."
                )
            else:
                # What each call said, to learn from: the run is paid for either way.
                for each in await world.column(
                    "SELECT jsonb_build_object('role', role, 'state', state, 'reason', reason, "
                    "'reply', reply) FROM invocations ORDER BY started_at"
                ):
                    print(json.dumps(each, indent=2)[:3000])
                raise AssertionError(operator.sees("show", item["handle"]))
            await asyncio.sleep(1.0)

        shown = operator.sees("show", item["handle"])
        print(shown)
        review = item["evidence"]["review"]
        print(json.dumps(review, indent=2))
        # A counterpart reviewed it, through Relay, on the record, and the gate says how.
        assert review["outcome"] in ("agreed", "not_agreed")
        assert review["reviewed_by"], "no counterpart reply is on record"
        assert all(each["provider"] == "codex" for each in review["reviewed_by"])
        calls = await world.column(
            "SELECT state FROM invocations WHERE role = 'counterpart' ORDER BY started_at"
        )
        assert "applied" in calls, calls
        print(operator.sees("costs", "F1"))
        print(operator.sees("watch", "--once"))
    finally:
        running.stop_all()
        name_attempts_under("")
