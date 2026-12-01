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

pytestmark = [
    pytest.mark.real("claude", "codex"),
    pytest.mark.skipif(
        os.environ.get("RELAY_REAL_CLAUDE") != "1" or os.environ.get("RELAY_REAL_CODEX") != "1",
        reason="makes paid calls of Claude and Codex: set RELAY_REAL_CLAUDE=1 RELAY_REAL_CODEX=1",
    ),
]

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
        # Each suite may take five minutes of a call, and Claude's are run one after another.
        print(operator.sees("doctor", "--boundary", within=1800.0))
        print(operator.sees("doctor", "--boundary", "--counterpart", "--calls", "1", within=600.0))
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

        # What the Product Owner reads at the gate, as `relay show` gives it now.
        gate = operator.reads("show", item["handle"])
        print(json.dumps(gate, indent=2))
        review = gate["evidence"]["review"]
        exchange = review["exchange_id"]
        # The review is this feature's, and of this proposal: a reply of its own, by
        # codex, on record round by round (S4-S4-1.1).
        assert gate["feature_id"] == "F1" and gate["kind"] == "gate"
        assert await world.column(
            f"SELECT feature_id FROM exchanges WHERE exchange_id = '{exchange}'"
        ) == ["F1"]
        mine = [each for each in review["reviewed_by"] if each["of_this_proposal"]]
        assert mine and all(each["provider"] == "codex" for each in mine), review
        async with database.connection() as connection:
            rounds = await (
                await connection.execute(
                    "SELECT number, digest, disposition, reply, roadmap_revision, review_by "
                    "FROM exchange_rounds WHERE exchange_id = %s AND disposition IS NOT NULL "
                    "ORDER BY number",
                    (exchange,),
                )
            ).fetchall()
            # Each round shown, against its own work: one applied codex call of that work,
            # whose reply named that round's digest (S4-S4-2.6).
            for each in rounds:
                calls = await (
                    await connection.execute(
                        "SELECT provider, reply->>'reviewed' AS reviewed FROM invocations "
                        "WHERE assignment_id = %s AND state = 'applied'",
                        (each["review_by"],),
                    )
                ).fetchall()
                assert [(c["provider"], c["reviewed"]) for c in calls] == [
                    ("codex", each["digest"])
                ], (each["number"], calls)
                # The revision it was of was published through the Claude Analyst's work.
                published = await (
                    await connection.execute(
                        "SELECT v.provider FROM roadmaps p JOIN invocations v ON "
                        "v.assignment_id = p.submitted_for WHERE p.feature_id = 'F1' "
                        "AND p.revision = %s AND v.state = 'applied'",
                        (each["roadmap_revision"],),
                    )
                ).fetchall()
                assert [c["provider"] for c in published] == ["claude"], each["roadmap_revision"]
            stored = await (
                await connection.execute(
                    "SELECT gate_material FROM exchanges WHERE exchange_id = %s", (exchange,)
                )
            ).fetchone()
        # Each reply shown is the reply on record, in order: its round, the revision it was
        # of, and what it said (S4-S4-3.6).
        assert [(each["round"], each["roadmap_revision"], each["said"]) for each in mine] == [
            (each["number"], each["roadmap_revision"], each["disposition"]) for each in rounds
        ], (mine, rounds)
        # The material `relay show` gave is the material on record for the gate, every word
        # of it: its stories and its decisions among it.
        from relay.application.exchanges import digest_of

        shown_material = {
            name: value for name, value in gate["evidence"].items()
            if name not in ("gate", "story", "review")
        }  # fmt: skip
        assert shown_material["stories"] and digest_of(shown_material) == stored["gate_material"]
        if review["outcome"] == "agreed":
            # Accepted exactly what the gate shows.
            assert rounds[-1]["disposition"] in ("ACCEPT", "ACCEPT_WITH_RESERVATIONS")
            assert rounds[-1]["digest"] == stored["gate_material"]
        else:
            assert review["outcome"] == "not_agreed", review
            # Something stands, or was asked and is open, or the acceptance was of other
            # material (S4-S4-2.7).
            assert (
                review["outstanding"] or review["asked"] or review.get("accepted_other_material")
            ), review
            # A question shown open is the question on record, as asked.
            async with database.connection() as connection:
                open_ = await (
                    await connection.execute(
                        "SELECT asked FROM exchange_requests WHERE exchange_id = %s "
                        "AND state IN ('unanswered', 'answered') ORDER BY request_id",
                        (exchange,),
                    )
                ).fetchall()
            assert sorted(each["asked"] for each in review["asked"]) == sorted(
                each["asked"] for each in open_
            )
        print(operator.sees("costs", "F1"))
        print(operator.sees("watch", "--once"))
    finally:
        running.stop_all()
        name_attempts_under("")
