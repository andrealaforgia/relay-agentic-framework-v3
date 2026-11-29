"""A roadmap's review carried out by workers (slice 4, step 3a): the counterpart's review
of a round, through a worker of its own role and its own provider; the Analyst's response
to its reply, through the Analyst's; each counterpart call one of the exchange's allowance;
and whether a counterpart can be had at all, decided by the control plane's pass."""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay.application.counterparts import counterparts_wanted
from relay.application.invocations import Invocations
from relay.application.reviewing import COUNTERPART_REPLY, CounterpartTask, ResponseTask
from relay.application.tasks import Profile, Tasks, Workspaces
from relay.application.worker import Worker
from relay.application.workers import WorkerSession
from relay.providers.claude import Outcome, ProviderResult, Request, Terminal
from relay.providers.codex import CodexAdapter
from tests.integration.decision_world import DecisionWorld
from tests.integration.story_world import STANDARD_RATE
from tests.integration.test_exchanges import Review
from tests.integration.test_review_task import Reviewer
from tests.integration.test_worker import RUNTIME, SeenToHold
from tests.integration.trunk_world import PROJECT

STANDIN = Path(__file__).parent.parent / "fixtures" / "codex" / "acting_codex.py"


def returned(reply: dict[str, Any]) -> ProviderResult:
    return ProviderResult(
        Outcome.RETURNED,
        Terminal({"type": "result", "subtype": "success", "is_error": False,
                  "structured_output": reply}),
    )  # fmt: skip


def accepting(request: Request) -> dict[str, Any]:
    return {**_of(request), "disposition": "ACCEPT"}


def challenging(request: Request) -> dict[str, Any]:
    return {
        **_of(request),
        "disposition": "CHALLENGE",
        "findings": [{"claim": "exports are zero-rated", "evidence": "VAT rules",
                      "resolution": "say so", "blocking": True}],
    }  # fmt: skip


def _of(request: Request) -> dict[str, Any]:
    """What a counterpart's reply says of what it was told: the material it reviewed,
    and a verdict on each finding it was told is outstanding."""
    digest = re.search(r'as reviewed: "([0-9a-f]+)"', request.briefing)
    assert digest is not None
    told = request.briefing.split("Findings still outstanding")
    outstanding = (
        re.findall(r"^  ([0-9a-f-]{36}): ", told[1], re.MULTILINE) if len(told) > 1 else []
    )
    return {
        "reviewed": digest.group(1),
        "verdicts": [{"finding": each, "verdict": "resolved", "why": "answered"}
                     for each in outstanding],
        "findings": [], "asks": [], "repeats": [],
    }  # fmt: skip


class Counterpart:
    """A counterpart's provider: replies made from what each call was told."""

    def __init__(self, *replies: Callable[[Request], Any] | ProviderResult) -> None:
        self._replies = list(replies)
        self.asked: list[Request] = []

    async def invoke(self, request: Request, **_: Any) -> ProviderResult:
        self.asked.append(request)
        reply = self._replies.pop(0)
        return reply if isinstance(reply, ProviderResult) else returned(reply(request))


class Reviewing(Review):
    """The exchange's work, done by workers of the two roles."""

    def __init__(self, world: DecisionWorld, tmp_path: Path) -> None:
        super().__init__(world)
        self.tmp_path = tmp_path
        self.codex_agents = tmp_path / "codex-agents"
        self.codex_agents.mkdir()
        (self.codex_agents / "alf-user-story-writer.toml").write_text(
            'name = "alf-user-story-writer"\ndeveloper_instructions = "Review stories."\n'
        )
        claude_agents = tmp_path / "agents"
        claude_agents.mkdir()
        (claude_agents / "alf-user-story-writer.md").write_text(
            "---\nname: alf-user-story-writer\n---\nWrite stories.\n"
        )
        self.invocations = Invocations(world.database)
        self.workspaces = Workspaces(tmp_path.resolve() / "workspaces")
        self.responding = ResponseTask(
            world.database, self.invocations, self.workspaces, world.mirrors, [claude_agents],
            Profile("claude-sonnet-5-5"),
        )  # fmt: skip
        self.counterpart_tasks: dict[str, CounterpartTask] = {}
        Tasks({"counterpart": self.counterpart_task("host-b"), "respond": self.responding}).attach(
            self.invocations
        )
        self.sessions: list[WorkerSession] = []

    def counterpart_task(self, host: str, agents: Path | None = None) -> CounterpartTask:
        task = CounterpartTask(
            self.world.database, self.invocations, self.workspaces,
            [agents or self.codex_agents], host, timeout=30.0,
        )  # fmt: skip
        self.counterpart_tasks[host] = task
        return task

    async def session(self, role: str, host: str | None = None) -> WorkerSession:
        session = await WorkerSession.start(self.db, role, host)
        self.sessions.append(session)
        return session

    async def counterpart(
        self, provider: Any, host: str = "host-b", agents: Path | None = None
    ) -> Worker:
        return Worker(
            await self.session("counterpart", host),
            self.world.claims,
            self.invocations,
            provider,
            {"counterpart": self.counterpart_task(host, agents)},
            SeenToHold(),
            lambda: RUNTIME,
        )

    async def analyst(self, provider: Any) -> Worker:
        return Worker(
            await self.session("analyst"),
            self.world.claims,
            self.invocations,
            provider,
            {"respond": self.responding},
            SeenToHold(),
            lambda: RUNTIME,
        )

    async def work(self, kind: str) -> dict[str, Any]:
        """The latest work of this kind, whatever has become of it."""
        rows = await self.rows(
            f"SELECT * FROM assignments WHERE kind = '{kind}' ORDER BY created_at DESC LIMIT 1"
        )
        [row] = rows
        return row

    async def passed(self, host: str, model: str = "gpt-6-luna") -> None:
        """A pass of the counterpart's bounds on this host, for this model, just now."""
        async with self.db.connection() as connection:
            await connection.execute(
                "INSERT INTO boundary_passes (pass_id, digest, role, runtime, observations, "
                "passed, observed_at) VALUES (%s, %s, 'counterpart', %s, '[]'::jsonb, true, "
                "clock_timestamp())",
                (uuid.uuid7(), f"digest-of-{host}-{model}",
                 Jsonb({"provider": "codex", "host": host, "model": model})),
            )  # fmt: skip

    async def control_plane(self) -> None:
        await counterparts_wanted(self.db, PROJECT)


@pytest.fixture
async def reviewing(
    database: AsyncConnectionPool, tmp_path: Path, runner_image: str
) -> AsyncIterator[Reviewing]:
    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    reviewing = Reviewing(world, tmp_path)
    yield reviewing
    await reviewing.invocations.close()
    for session in reviewing.sessions:
        await session.stop()


async def test_a_round_owed_is_work_for_a_worker_of_the_counterpart(reviewing: Reviewing) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    owed = await reviewing.owed()
    work = await reviewing.work("counterpart")
    assert (work["role"], work["state"], work["subject"]) == ("counterpart", "wanted", "roadmap")
    assert work["issued_on"]["round_id"] == str(owed["round_id"])
    assert owed["review_by"] == work["assignment_id"]
    [announced] = await reviewing.rows(
        "SELECT stream FROM outbox WHERE envelope->'payload'->>'assignment_id' = "
        f"'{work['assignment_id']}'"
    )
    assert announced["stream"].endswith(":cmd:counterpart")


async def test_the_counterpart_reviews_the_material_of_its_round_and_an_acceptance_opens_the_gate(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    owed = await reviewing.owed()
    provider = Counterpart(accepting)
    worker = await reviewing.counterpart(provider)

    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"

    [request] = provider.asked
    assert (request.model, request.confinement.tools) == ("gpt-6-luna", ())
    assert owed["digest"] in request.briefing and "Standard rate" in request.briefing
    assert request.definition.prompt.strip() == "Review stories."
    assert request.schema == COUNTERPART_REPLY
    gate = await reviewing.gate()
    assert gate["manifest"]["review"]["outcome"] == "agreed"
    assert (await reviewing.work("counterpart"))["state"] == "done"
    [exchange] = await reviewing.rows("SELECT used FROM exchanges")
    assert exchange["used"] == 1
    [call] = await reviewing.rows("SELECT provider, model, role FROM invocations")
    assert (call["provider"], call["model"], call["role"]) == ("codex", "gpt-6-luna", "counterpart")


async def test_a_challenge_owes_the_analyst_a_response_and_a_restatement_owes_the_next_round(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    response = await reviewing.work("respond")
    assert (response["role"], response["state"]) == ("analyst", "wanted")
    [replied] = await reviewing.rows("SELECT state, response_by FROM exchange_rounds")
    assert (replied["state"], replied["response_by"]) == ("replied", response["assignment_id"])
    analyst = Reviewer(
        {
            "outcome": "delivered",
            "assumptions": [],
            "delivered": {
                "findings": [{"finding": str(finding["finding_id"]), "verdict": "rebutted",
                              "why": "the shop sells in the UK only"}],
                "requests": [],
                "then": "restate",
            },
        }
    )  # fmt: skip

    assert await (await reviewing.analyst(analyst)).carry_out(response) == "applied"

    [request] = analyst.asked
    assert str(finding["finding_id"]) in request.briefing and "exports are zero-rated" in (
        request.briefing
    )
    second = await reviewing.owed()
    assert second["number"] == 2 and second["digest"] == first["digest"]
    assert (await reviewing.work("respond"))["state"] == "done"
    work = await reviewing.work("counterpart")
    assert work["state"] == "wanted" and work["issued_on"]["round_id"] == str(second["round_id"])


async def test_a_response_that_revises_publishes_the_revision_for_the_response_and_it_is_reviewed(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    response = await reviewing.work("respond")
    revised = {
        "change": "new", "story_id": "S1", "title": "Standard rate, in the UK",
        "outcome": "a gross price is shown for a UK sale",
        "criteria": [{"id": "AC1", "text": "100 net is shown as 120"}],
    }  # fmt: skip
    analyst = Reviewer(
        {
            "outcome": "delivered",
            "assumptions": [],
            "delivered": {
                "findings": [{"finding": str(finding["finding_id"]), "verdict": "accepted",
                              "why": "it says UK sales now"}],
                "requests": [], "then": "revise", "stories": [revised],
            },
        }
    )  # fmt: skip

    assert await (await reviewing.analyst(analyst)).carry_out(response) == "applied"

    [published] = await reviewing.rows(
        "SELECT revision, submitted_for FROM roadmaps WHERE state = 'proposed'"
    )
    assert published["submitted_for"] == response["assignment_id"]
    second = await reviewing.owed()
    assert second["roadmap_revision"] == published["revision"]
    assert second["material"]["stories"][0]["title"] == "Standard rate, in the UK"


async def test_each_counterpart_call_is_one_of_the_allowance_and_none_is_made_beyond_it(
    reviewing: Reviewing,
) -> None:
    """S4-3.6: a slot reserved where the call is admitted; with the allowance used, the
    next call is refused before anything is launched."""
    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    provider = Counterpart(lambda request: {"disposition": "maybe"}, accepting)
    worker = await reviewing.counterpart(provider)

    left = await worker.carry_out(await reviewing.work("counterpart"))

    assert left == "refused: the review's allowance of 1 call(s) is used"
    assert len(provider.asked) == 1
    [exchange] = await reviewing.rows("SELECT used, allowance FROM exchanges")
    assert (exchange["used"], exchange["allowance"]) == (1, 1)
    assert len(await reviewing.rows("SELECT * FROM exchange_slots")) == 1


async def test_a_call_found_never_to_have_been_launched_gives_its_slot_back_once(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    provider = Counterpart(ProviderResult(Outcome.NOT_STARTED, reason="no CLI"), accepting)
    worker = await reviewing.counterpart(provider)

    first = await worker.carry_out(await reviewing.work("counterpart"))
    [slot] = await reviewing.rows("SELECT released_at FROM exchange_slots")
    assert slot["released_at"] is not None
    [exchange] = await reviewing.rows("SELECT used FROM exchanges")
    assert exchange["used"] == 0, first

    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"
    [exchange] = await reviewing.rows("SELECT used FROM exchanges")
    assert exchange["used"] == 1


async def test_work_its_round_no_longer_asks_for_is_ended_and_no_call_is_admitted_for_it(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    old = await reviewing.work("counterpart")
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    assert await reviewing.reconfirm() == 1

    assert (await reviewing.rows(
        f"SELECT state FROM assignments WHERE assignment_id = '{old['assignment_id']}'"
    ))[0]["state"] == "retired"  # fmt: skip
    new = await reviewing.work("counterpart")
    assert new["assignment_id"] != old["assignment_id"] and new["state"] == "wanted"
    provider = Counterpart(accepting)
    worker = await reviewing.counterpart(provider)
    assert (await worker.carry_out(old)).startswith("refused")
    assert provider.asked == []


async def test_a_counterpart_that_cannot_be_had_opens_the_gate_under_best_effort(
    reviewing: Reviewing,
) -> None:
    """S4-2.8: no worker of the role on a host with a pass: the control plane's pass
    decides, and under best effort the gate opens, as not reviewed. Not before the round
    has waited as long as the policy says a worker is waited for."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await reviewing.control_plane()
    assert await reviewing.rows("SELECT * FROM gates") == []  # two minutes, by default
    await reviewing.with_counterpart(patience_seconds=0)

    await reviewing.control_plane()

    gate = await reviewing.gate()
    assert gate["manifest"]["review"]["outcome"] == "not_reviewed"
    [said] = await reviewing.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.counterpart_unavailable'"
    )
    assert "no counterpart worker is running" in said["payload"]["why"]
    assert (await reviewing.work("counterpart"))["state"] == "retired"


async def test_a_counterpart_that_cannot_be_had_leaves_a_required_review_waiting(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)

    await reviewing.control_plane()

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_only_a_live_worker_on_a_host_with_a_pass_for_the_model_is_a_counterpart(
    reviewing: Reviewing,
) -> None:
    """S4-2.8: A runs with no pass, B with a pass for another model, C with a pass for
    this one. While C runs, nothing is decided; once C has stopped, the counterpart
    cannot be had."""
    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.session("counterpart", "host-a")
    await reviewing.session("counterpart", "host-b")
    await reviewing.passed("host-b", model="gpt-6-sol")
    c = await reviewing.session("counterpart", "host-c")
    await reviewing.passed("host-c")

    await reviewing.control_plane()
    assert await reviewing.rows("SELECT * FROM gates") == []

    await c.stop()
    await reviewing.control_plane()
    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_reviewed"


async def test_a_host_that_cannot_prepare_the_call_hands_it_back_and_says_why(
    reviewing: Reviewing,
) -> None:
    """S4-3.7: B has a pass and no counterpart definition. It hands the work back and
    records why; with no other host, the counterpart cannot be had, and what is said
    gives B's reason. A host that can prepare the call is cleared of such a record."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    empty = reviewing.tmp_path / "none"
    empty.mkdir()
    provider = Counterpart(accepting)
    worker = await reviewing.counterpart(provider, "host-b", agents=empty)

    left = await worker.carry_out(await reviewing.work("counterpart"))

    assert left.startswith("refused: this host cannot prepare the counterpart's call")
    assert provider.asked == []
    assert (await reviewing.work("counterpart"))["state"] == "wanted"
    [unable] = await reviewing.rows("SELECT host, reason FROM counterpart_unable")
    assert unable["host"] == "host-b"
    await reviewing.control_plane()
    [said] = await reviewing.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.counterpart_unavailable'"
    )
    assert "host-b cannot serve it" in said["payload"]["why"]
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_a_host_that_prepares_the_call_is_cleared_of_having_been_unable(
    reviewing: Reviewing,
) -> None:
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    [exchange] = await reviewing.world.column("SELECT exchange_id FROM exchanges")
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "INSERT INTO counterpart_unable (exchange_id, host, reason) VALUES (%s, 'host-b', "
            "'its definition was gone')",
            (exchange,),
        )
    worker = await reviewing.counterpart(Counterpart(accepting), "host-b")

    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"

    assert await reviewing.rows("SELECT * FROM counterpart_unable") == []


async def test_the_counterpart_through_the_codex_cli(reviewing: Reviewing, tmp_path: Path) -> None:
    """The same review, through the real adapter and a stand-in for the CLI: the model
    asked for, the schema written for it, and the reply read from the stream."""
    home = tmp_path / "codex-standin"
    home.mkdir()
    (home / "script.json").write_text(
        json.dumps([{"when": "as reviewed", "review": {"disposition": "ACCEPT"}}])
    )
    binary = tmp_path / "codex"
    binary.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(STANDIN)!r})\n")
    binary.chmod(0o755)
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    adapter = CodexAdapter(str(binary), environment={**os.environ, "CODEX_STANDIN": str(home)})

    assert (
        await (await reviewing.counterpart(adapter)).carry_out(await reviewing.work("counterpart"))
        == "applied"
    )

    [launched] = [json.loads(line) for line in (home / "launched.jsonl").read_text().splitlines()]
    assert launched["argv"][launched["argv"].index("-m") + 1] == "gpt-6-luna"
    assert launched["schema"] == COUNTERPART_REPLY
    assert launched["told"].startswith("Review stories.")
    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "agreed"


async def test_no_call_is_admitted_for_work_whose_round_has_moved_on_whatever_ended_it(
    reviewing: Reviewing,
) -> None:
    """Admission asks the round itself: work left wanted for a round that is no longer
    owed (by any route that forgot to end it) is refused, and nothing is launched."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE exchange_rounds SET state = 'abandoned'")
    provider = Counterpart(accepting)

    left = await (await reviewing.counterpart(provider)).carry_out(
        await reviewing.work("counterpart")
    )

    assert left == "refused: the round this work is for has moved on"
    assert provider.asked == []


async def test_a_call_admitted_while_the_control_plane_decides_is_not_given_up_on(
    reviewing: Reviewing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked again under the lock: a call admitted between the first look and the lock is
    the counterpart at work, and nothing is decided."""
    from relay.application import counterparts

    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    locking = counterparts.lock_gate

    async def admitted_meanwhile(connection: Any, project_id: str, **how: Any) -> None:
        await locking(connection, project_id, **how)
        await connection.execute("UPDATE assignments SET parked = 'a call of it is uncertain'")

    monkeypatch.setattr(counterparts, "lock_gate", admitted_meanwhile)

    await reviewing.control_plane()

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["open"]


async def test_a_counterpart_worker_asks_for_a_pass_of_the_runtime_of_the_call_it_would_make(
    reviewing: Reviewing,
) -> None:
    """Codex's passes are of the model asked for: the worker works out the runtime for
    the call, and what a pass of it is a pass of, at the moment it would launch."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    seen = SeenToHold()
    worker = Worker(
        await reviewing.session("counterpart", "host-b"),
        reviewing.world.claims,
        reviewing.invocations,
        Counterpart(accepting),
        {"counterpart": reviewing.counterpart_task("host-b")},
        seen,
        lambda: RUNTIME,
        runtime_for=lambda call: {**RUNTIME, "model": call.prepared.model},
        digest_of=lambda _, runtime: f"pass-of:{runtime['model']}",
    )

    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"

    assert seen.asked == ["pass-of:gpt-6-luna"]
