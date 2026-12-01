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
from relay.application.exchanges import ReplyRefused
from relay.application.invocations import Invocations
from relay.application.reviewing import COUNTERPART_REPLY, CounterpartTask, ResponseTask
from relay.application.tasks import Profile, Tasks, Workspaces
from relay.application.worker import Worker
from relay.application.workers import WorkerSession
from relay.providers.claude import Outcome, ProviderResult, Request, Terminal
from relay.providers.codex import CodexAdapter
from tests.integration.decision_world import DecisionWorld
from tests.integration.fixtures import ANALYST
from tests.integration.story_world import GREETS, STANDARD_RATE
from tests.integration.test_calls_that_give_nothing import throttled
from tests.integration.test_exchanges import Review, challenge
from tests.integration.test_review_task import Reviewer
from tests.integration.test_worker import RUNTIME, SeenToHold
from tests.integration.trunk_world import PROJECT

STANDIN = Path(__file__).parent.parent / "fixtures" / "codex" / "acting_codex.py"


FIRST_ROUND = {
    **COUNTERPART_REPLY,
    "properties": {k: v for k, v in COUNTERPART_REPLY["properties"].items()
                   if k not in ("verdicts", "repeats")},
    "required": [k for k in COUNTERPART_REPLY["required"] if k not in ("verdicts", "repeats")],
}  # fmt: skip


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
    said = {
        "reviewed": digest.group(1),
        "verdicts": [{"finding": each, "verdict": "resolved", "why": "answered"}
                     for each in outstanding],
        "findings": [], "asks": [], "repeats": [],
    }  # fmt: skip
    # Only what the call offered: a field with nothing to name is not offered at all.
    return {name: value for name, value in said.items() if name in request.schema["properties"]}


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

    async def session(
        self, role: str, host: str | None = None, *, serving: bool = True
    ) -> WorkerSession:
        """A worker's session; seen to serve, as its process's heartbeat says, unless not."""
        session = await WorkerSession.start(self.db, role, host)
        self.sessions.append(session)
        if serving:
            async with self.db.connection() as connection:
                await connection.execute(
                    "UPDATE workers SET serving_at = clock_timestamp() WHERE worker_id = %s",
                    (session.worker_id,),
                )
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
                 Jsonb({"provider": "codex", "host": host, "model": model, "effort": "xhigh"})),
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
    # A first round: no finding to give a verdict on, no request to ask again, and so
    # neither offered.
    assert request.schema == FIRST_ROUND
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
                "then": "revise", "stories": [revised],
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

    await waited(reviewing)  # a call that never started makes the work wait (S5-1.6)
    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"
    [exchange] = await reviewing.rows("SELECT used FROM exchanges")
    assert exchange["used"] == 1


async def waited(reviewing: Reviewing) -> None:
    """The wait after calls that gave nothing is over."""
    async with reviewing.world.database.connection() as connection:
        await connection.execute(
            "UPDATE assignments SET not_before = clock_timestamp() - interval '1 second' "
            "WHERE not_before IS NOT NULL"
        )


async def test_a_throttled_call_keeps_its_slot_and_buys_nothing_beyond_the_allowance(
    reviewing: Reviewing,
) -> None:
    """S5-1.5: the provider refused it for its rate limit, which it says only of a call
    it received. Only a call known never to have started gives its slot back."""
    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    provider = Counterpart(throttled(), accepting)
    worker = await reviewing.counterpart(provider)

    assert await worker.carry_out(await reviewing.work("counterpart")) == "throttled"
    [slot] = await reviewing.rows("SELECT released_at FROM exchange_slots")
    assert slot["released_at"] is None
    await waited(reviewing)

    left = await worker.carry_out(await reviewing.work("counterpart"))

    assert left == "refused: the review's allowance of 1 call(s) is used"
    assert len(provider.asked) == 1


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
    # The patience is the review's own, fixed when it started: a policy changed for later
    # reviews does not shorten it (S4-S3B-1.12).
    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.control_plane()
    assert await reviewing.rows("SELECT * FROM gates") == []
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE exchanges SET patience = 0")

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
    """What a worker said it could not do for an exchange is cleared where it is next
    admitted a call of it, in that transaction."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    [exchange] = await reviewing.world.column("SELECT exchange_id FROM exchanges")
    worker = await reviewing.counterpart(Counterpart(accepting), "host-b")
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "INSERT INTO counterpart_unable (exchange_id, host, worker_id, reason) VALUES "
            "(%s, 'host-b', %s, 'its definition was gone')",
            (exchange, reviewing.sessions[-1].worker_id),
        )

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
    # The exchange's reasoning effort, as it was fixed when it started (specification 5.2).
    assert 'model_reasoning_effort="xhigh"' in launched["argv"]
    assert launched["schema"] == FIRST_ROUND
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


# Astra's first review of step 3a.


def test_no_assertion_in_relay_does_work_that_optimised_python_would_skip() -> None:
    """S4-S3A-1.1: an assertion is skipped by `python -O`, and whatever it awaits with it."""
    import ast

    doing = []
    for path in Path(__file__).parents[2].joinpath("src", "relay").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Assert) and any(
                isinstance(inner, ast.Await) for inner in ast.walk(node.test)
            ):
                doing.append(f"{path.name}:{node.lineno}")
    assert doing == []


def test_the_allowance_holds_under_optimised_python() -> None:
    """S4-S3A-1.1: the one-slot, two-attempt history, with the worker's Python optimised."""
    import subprocess

    ran = subprocess.run(
        [sys.executable, "-O", "-m", "pytest", "-q", "-p", "no:cacheprovider",
         f"{__file__}::test_each_counterpart_call_is_one_of_the_allowance_and_none_is_made_beyond_it"],
        capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    assert ran.returncode == 0, ran.stdout[-2000:]


class Meanwhile(Counterpart):
    """A counterpart's provider during whose call something else happens first."""

    def __init__(self, first: Callable[[], Any], *replies: Any) -> None:
        super().__init__(*replies)
        self._first = first

    async def invoke(self, request: Request, **more: Any) -> ProviderResult:
        await self._first()
        return await super().invoke(request, **more)


async def test_an_acceptance_arriving_after_the_basis_moved_is_kept_and_counts_as_reviewed(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.2: required, a cap of one. The call is admitted; the basis moves; the
    counterpart's valid acceptance arrives before the Analyst reconfirms. It is kept on its
    round, so reconfirmation opens the gate as not agreed, not a wait for a counterpart."""
    await reviewing.with_counterpart("required", rounds=1)
    await reviewing.propose(STANDARD_RATE)

    async def answered() -> None:
        question = await reviewing.world.ask(None)
        await reviewing.world.answer(question, "exports are zero-rated")

    worker = await reviewing.counterpart(Meanwhile(answered, accepting))
    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"
    [kept] = await reviewing.rows("SELECT late_reply FROM exchange_rounds")
    assert kept["late_reply"]["disposition"] == "ACCEPT"

    assert await reviewing.reconfirm() == 1

    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_agreed"


async def test_no_review_is_bought_once_relay_knows_the_proposal_awaits_its_author(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.3: the answer comes before the worker claims the round."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    provider = Counterpart(accepting)

    left = await (await reviewing.counterpart(provider)).carry_out(
        await reviewing.work("counterpart")
    )

    assert left.startswith("refused: the proposal waits for its author")
    assert provider.asked == []
    assert await reviewing.rows("SELECT * FROM exchange_slots") == []


def standing(request: Request) -> dict[str, Any]:
    reply = challenging(request)
    reply["findings"] = []
    reply["verdicts"] = [{**each, "verdict": "stands", "why": "the UK sells abroad too"}
                         for each in reply["verdicts"]]  # fmt: skip
    return reply


async def test_the_analyst_is_given_the_proposal_it_answers_for_and_the_counterparts_reasons(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.4: a challenge to one of two proposed stories; the other's criterion, and
    the reason a verdict gave, are in what the Analyst is told."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE, GREETS)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    rebutting = {
        "outcome": "delivered", "assumptions": [],
        "delivered": {"findings": [{"finding": str(finding["finding_id"]), "verdict": "rebutted",
                                    "why": "UK only"}], "then": "restate"},
    }  # fmt: skip
    first = Reviewer(rebutting)
    await (await reviewing.analyst(first)).carry_out(await reviewing.work("respond"))
    assert "hello is printed" in first.asked[0].briefing
    await (await reviewing.counterpart(Counterpart(standing))).carry_out(
        await reviewing.work("counterpart")
    )
    second = Reviewer(rebutting)

    await (await reviewing.analyst(second)).carry_out(await reviewing.work("respond"))

    told = second.asked[0].briefing
    assert "hello is printed" in told and "the UK sells abroad too" in told


async def test_a_finding_accepted_is_answered_by_a_revision_and_not_by_a_restatement(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.5: refused by the Analyst's task and by the service, before anything is
    recorded or another round issued."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    accepted = [{"finding": str(finding["finding_id"]), "verdict": "accepted", "why": "true"}]
    assert reviewing.responding.problem_with(
        {"outcome": "delivered", "assumptions": [],
         "delivered": {"findings": accepted, "then": "restate"}}
    ) == "a finding accepted is answered by a revision, and this restates the proposal"  # fmt: skip
    [owed] = await reviewing.rows("SELECT round_id FROM exchange_rounds")

    with pytest.raises(ReplyRefused, match="answered by a revision"):
        await reviewing.respond(owed["round_id"], restate=True, findings=accepted, requests=[])

    assert await reviewing.world.column("SELECT state FROM exchange_rounds") == ["replied"]


async def test_a_counterpart_worker_makes_its_call_directories_on_its_own_host(
    reviewing: Reviewing, tmp_path: Path
) -> None:
    """S4-S3A-1.6: composed for a counterpart host, the task's empty call directory is
    under the host's own place, whatever the installation's workspaces are."""
    import redis.asyncio as redis

    from relay.git.checkout import name_attempts_under
    from relay.runtime import assemble, configure
    from tests.integration.conftest import REDIS_URL

    await configure(reviewing.db, workspaces="/nowhere/workspaces", mirrors="/nowhere/mirrors",
                    image="relay-runner@sha256:" + "0" * 64)  # fmt: skip
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    broker = redis.from_url(REDIS_URL, decode_responses=True)
    try:
        relay = await assemble(reviewing.db, broker, host="host-b", calls=tmp_path / "calls")
    finally:
        await broker.aclose()
        name_attempts_under("")  # what assembling a process says, said for this test only
    task = relay.tasks["counterpart"]["counterpart"]
    task._definitions = [reviewing.codex_agents]
    work = await reviewing.work("counterpart")

    call = await task.prepare(work, uuid.uuid7(), None)

    assert call.workdir.is_relative_to(tmp_path / "calls")


async def test_a_worker_refuses_a_review_meant_for_another_provider_before_anything_is_sent(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.7."""
    await reviewing.with_counterpart(provider="claude", model="claude-opus-5-5")
    await reviewing.propose(STANDARD_RATE)
    provider = Counterpart(accepting)

    left = await (await reviewing.counterpart(provider)).carry_out(
        await reviewing.work("counterpart")
    )

    assert left == "refused: this worker reviews through codex, and this review is by claude"
    assert provider.asked == [] and await reviewing.rows("SELECT * FROM exchange_slots") == []
    assert [
        each["host"] for each in await reviewing.rows("SELECT host FROM counterpart_unable")
    ] == ["host-b"]


async def test_a_host_whose_exact_bounds_have_no_pass_says_so_and_another_that_can_serves(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.8: B's pass on record is of its old CLI; its admission is refused, and
    that is on record, so the control plane does not count B. C really can serve, and does;
    with no C, the review is the policy's."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    b = await reviewing.counterpart(Counterpart(accepting), "host-b")
    b._boundaries = SeenToHold()
    b._boundaries.holding = False

    left = await b.carry_out(await reviewing.work("counterpart"))

    assert left == "refused: the bounds of this run have not been shown to hold on this host"
    [unable] = await reviewing.rows("SELECT host, reason FROM counterpart_unable")
    assert (unable["host"], unable["reason"]) == ("host-b", left.removeprefix("refused: "))
    await reviewing.passed("host-c")
    c = await reviewing.counterpart(Counterpart(accepting), "host-c")
    await reviewing.control_plane()
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["open"]
    assert await c.carry_out(await reviewing.work("counterpart")) == "applied"


async def test_an_unreadable_definition_is_a_reason_its_host_cannot_serve(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.9."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    locked = reviewing.tmp_path / "locked"
    locked.mkdir()
    definition = locked / "alf-user-story-writer.toml"
    definition.write_text('developer_instructions = "Review."\n')
    definition.chmod(0)
    try:
        left = await (
            await reviewing.counterpart(Counterpart(accepting), "host-b", locked)
        ).carry_out(await reviewing.work("counterpart"))
    finally:
        definition.chmod(0o644)

    assert left.startswith("refused: this host cannot prepare the counterpart's call")
    await reviewing.control_plane()
    [said] = await reviewing.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.counterpart_unavailable'"
    )
    assert "host-b cannot serve it" in said["payload"]["why"]
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_a_round_is_not_given_up_while_an_earlier_call_of_the_exchange_may_return_its_slot(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.10: round one's call holds the last slot while a reconfirmation issues round
    two; the control plane decides nothing while that call runs, and once it is found never
    to have started, round two uses the slot."""
    await reviewing.with_counterpart(calls=1, patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")

    async def moved_on_meanwhile() -> None:
        question = await reviewing.world.ask(None)
        await reviewing.world.answer(question, "exports are zero-rated")
        assert await reviewing.reconfirm() == 1
        await reviewing.control_plane()

    worker = await reviewing.counterpart(
        Meanwhile(moved_on_meanwhile, ProviderResult(Outcome.NOT_STARTED, reason="no CLI")),
        "host-b",
    )
    await worker.carry_out(await reviewing.work("counterpart"))

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert await reviewing.world.column("SELECT used FROM exchanges") == [0]
    assert (
        await (await reviewing.counterpart(Counterpart(accepting), "host-b")).carry_out(
            await reviewing.work("counterpart")
        )
        == "applied"
    )


async def test_the_allowance_is_read_again_where_the_round_is_given_up(
    reviewing: Reviewing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S3A-1.10: a slot that came back between the first look and the lock."""
    from relay.application import counterparts

    await reviewing.with_counterpart(calls=1, patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE exchanges SET used = 1")
    locking = counterparts.lock_gate

    async def refunded_meanwhile(connection: Any, project_id: str, **how: Any) -> None:
        await locking(connection, project_id, **how)
        await connection.execute("UPDATE exchanges SET used = 0")

    monkeypatch.setattr(counterparts, "lock_gate", refunded_meanwhile)

    await reviewing.control_plane()

    assert await reviewing.rows("SELECT * FROM gates") == []


async def test_a_pause_does_not_spend_the_chance_of_a_review(reviewing: Reviewing) -> None:
    """S4-S3A-1.11: paused with a round owed and no counterpart; on resume the round is
    there to be served."""
    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    round_ = await reviewing.owed()
    await reviewing.world.close("pause", reason="budget review")

    await reviewing.control_plane()

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert (await reviewing.owed())["round_id"] == round_["round_id"]


async def test_a_round_left_with_no_work_by_the_build_before_is_owed_its_work_once(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.12: a round owed, and one replied and waiting for the Analyst, as the
    build before left them: with no work on record. The pass owes each its work, once."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE exchange_rounds SET review_by = NULL")
        await connection.execute(
            "UPDATE assignments SET state = 'retired' WHERE kind = 'counterpart'"
        )

    for _ in range(2):
        await reviewing.world.features.reconcile(PROJECT)

    live = await reviewing.rows(
        "SELECT kind FROM assignments WHERE kind IN ('counterpart', 'respond') AND state = 'wanted'"
    )
    assert [each["kind"] for each in live] == ["counterpart"]
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE exchange_rounds SET response_by = NULL")
        await connection.execute("UPDATE assignments SET state = 'retired' WHERE kind = 'respond'")
    print(
        await reviewing.rows(
            "SELECT kind, state, issued_on FROM assignments WHERE kind IN ('counterpart','respond') ORDER BY created_at"
        )
    )
    for _ in range(2):
        await reviewing.world.features.reconcile(PROJECT)
    live = await reviewing.rows(
        "SELECT kind FROM assignments WHERE kind IN ('counterpart', 'respond') AND state = 'wanted'"
    )
    print(
        await reviewing.rows(
            "SELECT kind, state, issued_on FROM assignments WHERE kind IN ('counterpart','respond') ORDER BY created_at"
        )
    )
    assert [each["kind"] for each in live] == ["respond"]


async def test_a_counterpart_hosts_policy_is_its_own_statement_and_no_other(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-1.13: the installation's statement and host A's say nothing of host B."""
    from relay.application import authority
    from relay.runtime import stated_policy

    await authority.set_first(reviewing.db, "a passphrase of length")
    await authority.state_policy(reviewing.db, "a passphrase of length", "none", "ops")
    await authority.state_policy(
        reviewing.db, "a passphrase of length", "none on A", "ops", host="host-a"
    )
    async with reviewing.db.connection() as connection:
        assert await stated_policy(connection, "host-b") is None
        assert await stated_policy(connection, "host-a") == "none on A"
        assert await stated_policy(connection) == "none"
    await authority.state_policy(
        reviewing.db, "a passphrase of length", "none on B", "ops", host="host-b"
    )
    async with reviewing.db.connection() as connection:
        assert await stated_policy(connection, "host-b") == "none on B"
    assert (await authority.policy_of(reviewing.db, "host-b")).statement == "none on B"  # type: ignore[union-attr]


# Astra's second review of step 3a.


async def test_a_result_admitted_by_the_build_before_is_applied_by_its_round_after_upgrade(
    reviewing: Reviewing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S3A-2.1: a returned acceptance, admitted when what a counterpart's call expected
    was the feature's basis, is applied by recovery to its round: one agreed gate, one slot."""
    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    provider = Counterpart(accepting)
    worker = await reviewing.counterpart(provider)

    async def not_yet(*_: Any) -> str:
        return "held"

    monkeypatch.setattr(reviewing.invocations, "apply", not_yet)
    await worker.carry_out(await reviewing.work("counterpart"))
    monkeypatch.undo()
    async with reviewing.db.connection() as connection:
        await connection.execute("UPDATE invocations SET expects = '{\"basis\": 0}'::jsonb")
    for session in reviewing.sessions:
        await session.stop()
    reviewing.sessions.clear()

    await reviewing.invocations.recover(PROJECT)

    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "agreed"
    assert await reviewing.world.column("SELECT used FROM exchanges") == [1]
    assert len(provider.asked) == 1


async def test_restating_one_scope_of_policy_keeps_the_other(reviewing: Reviewing) -> None:
    """S4-S3A-2.3: in both orders, and each host's revisions go on from where they were."""
    from relay.application import authority
    from relay.runtime import stated_policy

    secret = "a passphrase of length"
    await authority.set_first(reviewing.db, secret)
    host = await authority.state_policy(reviewing.db, secret, "none on B", "ops", host="host-b")
    await authority.state_policy(reviewing.db, secret, "none", "ops")
    async with reviewing.db.connection() as connection:
        assert await stated_policy(connection, "host-b") == "none on B"
    again = await authority.state_policy(
        reviewing.db, secret, "still none on B", "ops", host="host-b"
    )
    assert (host.revision, again.revision) == (1, 2)
    installation = await authority.state_policy(reviewing.db, secret, "none at all", "ops")
    assert installation.revision == 2
    async with reviewing.db.connection() as connection:
        assert await stated_policy(connection, "host-b") == "still none on B"
        assert await stated_policy(connection) == "none at all"


async def test_a_host_statements_receipt_answers_no_request_for_another_scope(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-2.4: host H's statement S, and the installation statement "H: S"."""
    from relay.application import authority

    secret = "a passphrase of length"
    await authority.set_first(reviewing.db, secret)
    await authority.state_policy(reviewing.db, secret, "S", "ops", "request-1", host="H")

    with pytest.raises(authority.Refused, match="was for something else"):
        await authority.state_policy(reviewing.db, secret, "H: S", "ops", "request-1")


async def test_a_worker_refused_for_its_own_reason_says_nothing_of_its_host(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-2.5: a worker stopping as its call is admitted is refused as stopping, and
    its host is not put on record as unable."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    worker = await reviewing.counterpart(Counterpart(accepting))

    async def stopping_at_admission(connection: Any) -> str | None:
        return "this worker is stopping" if connection is not None else None

    worker._may_launch = stopping_at_admission

    assert await worker.carry_out(await reviewing.work("counterpart")) == (
        "refused: this worker is stopping"
    )
    assert await reviewing.rows("SELECT * FROM counterpart_unable") == []


async def test_a_worker_not_seen_to_serve_is_not_a_counterpart(reviewing: Reviewing) -> None:
    """S4-S3A-2.6: alive, with a pass, and not serving (another Redis, say)."""
    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b", serving=False)

    await reviewing.control_plane()

    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_reviewed"


async def test_a_host_that_cannot_make_a_place_for_the_call_says_so_before_admission(
    reviewing: Reviewing, tmp_path: Path
) -> None:
    """S4-S3A-2.7."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    blocked = tmp_path / "calls"
    blocked.write_text("a file, where the calls would be")
    worker = await reviewing.counterpart(Counterpart(accepting))
    worker._tasks["counterpart"]._workspaces = Workspaces(blocked)

    left = await worker.carry_out(await reviewing.work("counterpart"))

    assert left.startswith("refused: this host cannot make a place for the counterpart's call")
    assert await reviewing.rows("SELECT * FROM exchange_slots") == []
    [unable] = await reviewing.rows("SELECT host FROM counterpart_unable")
    assert unable["host"] == "host-b"


async def test_response_work_owed_again_after_a_question_can_publish_its_revision(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-2.8: the Analyst asks the Product Owner instead of responding; the answer
    owes the response again, and the successor's revision takes effect."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    asking = Reviewer({
        "outcome": "question", "assumptions": [],
        "question": {"text": "Do we sell abroad?", "why": "it decides the finding",
                     "options": ["yes", "no"]},
    })  # fmt: skip
    await (await reviewing.analyst(asking)).carry_out(await reviewing.work("respond"))
    [question] = await reviewing.world.column("SELECT question_id FROM questions")
    await reviewing.world.answer(question, "UK only")
    successor = await reviewing.work("respond")
    assert successor["state"] == "wanted" and successor["succeeds"] is not None
    revising = Reviewer({
        "outcome": "delivered", "assumptions": [],
        "delivered": {
            "findings": [{"finding": str(finding["finding_id"]), "verdict": "accepted",
                          "why": "UK only, as answered"}],
            "then": "revise",
            "stories": [{"change": "new", "story_id": "S1", "title": "Standard rate, UK",
                         "outcome": "a gross price for a UK sale",
                         "criteria": [{"id": "AC1", "text": "100 net is shown as 120"}]}],
        },
    })  # fmt: skip

    assert await (await reviewing.analyst(revising)).carry_out(successor) == "applied"

    [published] = await reviewing.rows(
        "SELECT submitted_for FROM roadmaps WHERE state = 'proposed'"
    )
    assert published["submitted_for"] == successor["assignment_id"]


async def test_an_accepted_finding_is_not_answered_by_the_same_stories_again(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-2.9."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    same = {
        "outcome": "delivered", "assumptions": [],
        "delivered": {
            "findings": [{"finding": str(finding["finding_id"]), "verdict": "accepted",
                          "why": "true"}],
            "then": "revise",
            "stories": [{"change": "new", "story_id": "S1", "title": STANDARD_RATE.title,
                         "outcome": STANDARD_RATE.outcome,
                         "criteria": [{"id": k, "text": v}
                                      for k, v in STANDARD_RATE.criteria.items()]}],
        },
    }  # fmt: skip

    await (await reviewing.analyst(Reviewer(same, same, same))).carry_out(
        await reviewing.work("respond")
    )

    assert await reviewing.world.column("SELECT count(*) FROM roadmaps") == [1]
    assert await reviewing.world.column("SELECT state FROM exchange_rounds") == ["replied"]
    reasons = await reviewing.world.column("SELECT reason FROM invocations WHERE role = 'analyst'")
    assert reasons and all("the same stories" in str(each) for each in reasons)


# Astra's third review of step 3a.


async def test_a_host_statement_made_by_the_build_before_is_replayed_and_answers_nothing_else(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-3.2: the build before kept host H's statement S as the installation's
    "H: S", in its handle and its receipt."""
    from relay.application import authority
    from relay.application.authority import _digest

    secret = "a passphrase of length"
    await authority.set_first(reviewing.db, secret)
    made = await authority.state_policy(reviewing.db, secret, "S", "ops", host="H")
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "INSERT INTO request_handles (request_id, action, asked) VALUES ('old', 'policy', %s)",
            (_digest("H: S"),),
        )
        await connection.execute(
            "INSERT INTO installation_receipts (request_id, installation, action, asked, outcome) "
            "SELECT 'old', installation_id, 'policy', %s, %s FROM installation",
            (_digest("H: S"), Jsonb({"statement": "S", "stated_by": "ops", "revision": 1})),
        )

    await authority.take_handle(reviewing.db, "old", *authority.policy_of_host("H", "S"))
    again = await authority.state_policy(reviewing.db, secret, "S", "ops", "old", host="H")
    assert again.revision == made.revision == 1
    with pytest.raises(authority.Refused, match="was for something else"):
        await authority.state_policy(reviewing.db, secret, "H: S", "ops", "old")


async def test_one_workers_missing_pass_is_not_another_workers_of_the_same_host(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-3.3: A and B share a host; A is refused first for want of a pass of its own
    runtime; the control plane runs; B, which has one, serves the round."""
    await reviewing.with_counterpart(patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    a = await reviewing.counterpart(Counterpart(accepting), "host-b")
    a._boundaries = SeenToHold()
    a._boundaries.holding = False
    b = await reviewing.counterpart(Counterpart(accepting), "host-b")

    assert (await a.carry_out(await reviewing.work("counterpart"))).startswith(
        "refused: the bounds"
    )
    await reviewing.control_plane()

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert await b.carry_out(await reviewing.work("counterpart")) == "applied"


async def test_a_statement_not_yet_read_is_not_said_to_be_missing(reviewing: Reviewing) -> None:
    """S4-S3A-3.4: the statement is on record and this worker has not read it (a failed
    read, say): refused, and nothing is said of the host."""
    from relay.application import authority
    from relay.runtime import stated_policy

    secret = "a passphrase of length"
    await authority.set_first(reviewing.db, secret)
    await authority.state_policy(reviewing.db, secret, "none on B", "ops", host="host-b")
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    async def stated(connection: Any) -> str | None:
        return await stated_policy(connection, "host-b")

    worker = Worker(
        await reviewing.session("counterpart", "host-b"), reviewing.world.claims,
        reviewing.invocations, Counterpart(accepting),
        {"counterpart": reviewing.counterpart_task("host-b")}, SeenToHold(), lambda: RUNTIME,
        stated=stated, runtime_for=lambda call: {**RUNTIME, "remote_policy": ""},
    )  # fmt: skip

    left = await worker.carry_out(await reviewing.work("counterpart"))

    assert left == "refused: the statement of policy has not been read here yet"
    assert await reviewing.rows("SELECT * FROM counterpart_unable") == []


async def test_a_call_that_cannot_be_started_here_is_said_of_its_worker(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-3.5: admitted, and the CLI's own setup fails, every time. The worker is said
    unable, so the review reaches the policy's outcome, with nothing launched."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    full = ProviderResult(Outcome.NOT_STARTED, reason="the call could not be set up: disk full")
    worker = await reviewing.counterpart(Counterpart(full), "host-b")

    await worker.carry_out(await reviewing.work("counterpart"))
    await reviewing.control_plane()

    [said] = await reviewing.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.counterpart_unavailable'"
    )
    assert "disk full" in said["payload"]["why"]
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_an_accepted_finding_answered_by_an_assumption_the_proposal_rests_on_is_a_change(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-3.6: the stories stay as they were; the response records the assumption the
    finding asked for, and the next round shows it."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    assuming = {
        "outcome": "delivered", "assumptions": ["every sale is a UK sale"],
        "delivered": {
            "findings": [{"finding": str(finding["finding_id"]), "verdict": "accepted",
                          "why": "the assumption is now on record"}],
            "then": "revise",
            "stories": [{"change": "new", "story_id": "S1", "title": STANDARD_RATE.title,
                         "outcome": STANDARD_RATE.outcome,
                         "criteria": [{"id": k, "text": v}
                                      for k, v in STANDARD_RATE.criteria.items()]}],
        },
    }  # fmt: skip

    assert (
        await (await reviewing.analyst(Reviewer(assuming))).carry_out(
            await reviewing.work("respond")
        )
        == "applied"
    )

    second = await reviewing.owed()
    assert "every sale is a UK sale" in json.dumps(second["material"]["decisions"])


async def test_the_analyst_sees_what_it_answered_when_the_counterpart_asks_again(
    reviewing: Reviewing,
) -> None:
    """S4-S3A-3.7."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    def asking(request: Request) -> dict[str, Any]:
        return {**_of(request), "disposition": "REQUEST_INFORMATION",
                "asks": ["Is the price shown gross or net?"]}  # fmt: skip

    await (await reviewing.counterpart(Counterpart(asking))).carry_out(
        await reviewing.work("counterpart")
    )
    [request] = await reviewing.rows("SELECT request_id FROM exchange_requests")
    answering = {
        "outcome": "delivered", "assumptions": [],
        "delivered": {"then": "restate",
                      "requests": [{"request": str(request["request_id"]),
                                    "answer": "it is whatever the till says"}]},
    }  # fmt: skip
    await (await reviewing.analyst(Reviewer(answering))).carry_out(await reviewing.work("respond"))

    def repeating(request_: Request) -> dict[str, Any]:
        return {**_of(request_), "disposition": "REQUEST_INFORMATION",
                "repeats": [str(request["request_id"])]}  # fmt: skip

    await (await reviewing.counterpart(Counterpart(repeating))).carry_out(
        await reviewing.work("counterpart")
    )
    analyst = Reviewer(answering)

    await (await reviewing.analyst(analyst)).carry_out(await reviewing.work("respond"))

    told = analyst.asked[0].briefing
    assert "you answered before: it is whatever the till says" in told
    assert "asked again" in told


# Step 3b.


async def test_a_review_fixes_its_effort_and_only_a_pass_at_that_effort_counts(
    reviewing: Reviewing,
) -> None:
    """The counterpart is asked to reason as hard as the policy says when the exchange
    starts; a pass made at another effort is no pass for it."""
    from relay.providers.codex import arguments, launch_identity

    await reviewing.with_counterpart(effort="high", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    assert await reviewing.world.column("SELECT effort FROM exchanges") == ["high"]
    provider = Counterpart(accepting)
    await (await reviewing.counterpart(provider)).carry_out(await reviewing.work("counterpart"))
    assert provider.asked[0].effort == "high"
    one, other = (
        launch_identity(arguments("m", Path("s"), Path("w"), effort)) for effort in ("high", "low")
    )
    assert one == other  # named apart, in the runtime, as the model is


async def test_a_pass_at_another_effort_does_not_make_a_counterpart(reviewing: Reviewing) -> None:
    await reviewing.with_counterpart(effort="high", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.session("counterpart", "host-b")
    await reviewing.passed("host-b")  # at xhigh

    await reviewing.control_plane()

    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_reviewed"


async def uncertain_call(reviewing: Reviewing) -> uuid.UUID:
    """A counterpart's call nobody can say the end of: its work parked on it, its slot held."""
    worker = await reviewing.counterpart(
        Counterpart(ProviderResult(Outcome.UNCERTAIN, reason="the stream stopped"))
    )
    await worker.carry_out(await reviewing.work("counterpart"))
    [call] = await reviewing.world.column("SELECT invocation_id FROM invocations")
    assert isinstance(call, uuid.UUID)
    return call


def by_the_product_owner(request: str, call: uuid.UUID, action: str) -> Any:
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER

    return HumanAction(PRODUCT_OWNER, request, str(call), action, {})


async def test_a_retry_with_no_slot_left_is_refused_and_the_call_stays_parked(
    reviewing: Reviewing,
) -> None:
    """The uncertain call holds the last slot: a retry is refused, saying to extend first,
    and the park and its item are as they were."""
    from relay.domain.story import Receipt

    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)

    receipt = await reviewing.invocations.decide(by_the_product_owner("r-1", call, "retry"))

    assert receipt == Receipt(
        "stale",
        "nothing changed: the review's allowance of 1 call(s) is used. "
        "Extend it (`relay extend F1 <calls>`), then retry",
    )
    [work] = await reviewing.rows("SELECT parked FROM assignments WHERE kind = 'counterpart'")
    assert work["parked"] is not None
    assert await reviewing.world.column(
        "SELECT state FROM inbox_items WHERE invocation_id IS NOT NULL"
    ) == ["open"]


async def test_a_counterpart_call_set_aside_moves_the_review_on(reviewing: Reviewing) -> None:
    """Required: the review waits for the Product Owner. Best effort: its gate opens."""
    await reviewing.with_counterpart("required")
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)
    await reviewing.invocations.decide(by_the_product_owner("r-1", call, "set_aside"))

    await reviewing.control_plane()

    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    [said] = await reviewing.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.counterpart_unavailable'"
    )
    assert "set the counterpart's call aside" in said["payload"]["why"]


async def waiting_for_a_counterpart(reviewing: Reviewing, **more: Any) -> Any:
    """A required review that no counterpart can be had for: its item, as shown."""
    from relay.application.inbox import Inbox

    await reviewing.with_counterpart("required", patience_seconds=0, **more)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.control_plane()
    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "counterpart_needed"]  # fmt: skip
    return item


def on_the_review(request: str, item: Any, action: str) -> Any:
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER

    return HumanAction(PRODUCT_OWNER, request, item.item_id, action, {"as_seen": item.basis})


async def test_a_review_waiting_for_a_counterpart_is_an_item_of_the_product_owners(
    reviewing: Reviewing,
) -> None:
    item = await waiting_for_a_counterpart(reviewing)

    assert item.actions == ("retry", "waive")
    assert item.evidence["feature"] == "F1" and item.evidence["calls_allowed"] == 6
    assert "no counterpart worker is running" in item.evidence["why_no_counterpart"]
    assert item.evidence["to_allow_more_calls"] is None


async def test_waiving_opens_the_gate_as_it_stands_and_says_it_was_waived(
    reviewing: Reviewing,
) -> None:
    from relay.domain.story import Receipt

    item = await waiting_for_a_counterpart(reviewing)

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert receipt == Receipt("effective", "waived: its gate is open, not_reviewed")
    review = (await reviewing.gate())["manifest"]["review"]
    assert review["outcome"] == "not_reviewed" and review["waived_by_the_product_owner"]
    assert (
        await reviewing.world.stories.decide_review(PROJECT, on_the_review("w-1", item, "waive"))
        == receipt
    )  # the same request, the same receipt
    assert (
        await reviewing.world.stories.decide_review(PROJECT, on_the_review("w-2", item, "retry"))
    ).disposition == "stale"


async def test_retrying_wants_the_counterparts_work_again_for_the_same_round(
    reviewing: Reviewing,
) -> None:
    item = await waiting_for_a_counterpart(reviewing)
    [before] = await reviewing.rows("SELECT round_id FROM exchange_rounds")

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )

    assert receipt.disposition == "effective"
    owed = await reviewing.owed()
    assert owed["round_id"] == before["round_id"]
    work = await reviewing.work("counterpart")
    assert work["state"] == "wanted" and owed["review_by"] == work["assignment_id"]
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["open"]


async def test_with_the_allowance_used_a_retry_says_to_extend_and_an_extension_authorises_nothing(
    reviewing: Reviewing,
) -> None:
    """S4-3.6: the allowance used; a retry is refused, saying to extend; an extension adds
    capacity and launches nothing; then a retry wants the work again."""
    from relay.application.inbox import Inbox
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER

    await reviewing.with_counterpart("required", patience_seconds=0, calls=1)
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(lambda r: {"disposition": "maybe"}))).carry_out(
        await reviewing.work("counterpart")
    )
    await reviewing.control_plane()
    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "counterpart_needed"]  # fmt: skip
    assert "allowance of 1 call(s) is used" in item.evidence["why_no_counterpart"]
    assert item.evidence["to_allow_more_calls"] == "relay extend F1 <calls>, then retry"

    refused = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )
    assert refused.disposition == "stale" and "Extend it" in refused.outcome

    [review] = await reviewing.world.column("SELECT exchange_id FROM exchanges")

    def extend(request: str, calls: str, allowance: str) -> HumanAction:
        return HumanAction(PRODUCT_OWNER, request, "F1", "extend",
                           {"calls": calls, "allowance": allowance, "review": str(review)})  # fmt: skip

    extended = await reviewing.world.stories.extend_review(PROJECT, extend("e-1", "2", "1"))
    assert extended.disposition == "effective"
    assert await reviewing.world.stories.extend_review(PROJECT, extend("e-1", "2", "1")) == extended
    assert await reviewing.world.column("SELECT allowance FROM exchanges") == [3]
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    assert (
        await reviewing.world.stories.extend_review(PROJECT, extend("e-2", "1", "1"))
    ).disposition == "stale"  # shown 1; it is 3
    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "counterpart_needed"]  # fmt: skip

    again = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-2", item, "retry")
    )

    assert again.disposition == "effective"
    assert (await reviewing.work("counterpart"))["state"] == "wanted"


async def test_the_board_and_a_session_show_each_review_and_whose_turn_it_is(
    reviewing: Reviewing,
) -> None:
    from relay.application.conversations import context
    from relay.cli.watching import board, board_text

    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    facts = await board(reviewing.db, PROJECT)
    [review] = facts["reviews"]
    assert (review["feature"], review["rounds"], review["calls"]) == ("F1", "1 of 4", "0 of 6")
    assert review["whose_turn"] == "the counterpart"
    assert "review of F1's roadmap: open, round 1 of 4, calls 0 of 6" in board_text(facts)
    assert (await context(reviewing.db, PROJECT))["reviews"] == facts["reviews"]
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [review] = (await board(reviewing.db, PROJECT))["reviews"]
    assert (review["whose_turn"], review["findings_outstanding"]) == ("the Analyst", 1)


async def test_the_counterparts_policy_is_set_only_with_the_passphrase_and_once_per_request(
    reviewing: Reviewing,
) -> None:
    from relay.application import authority
    from relay.application.exchanges import policy_in

    secret = "a passphrase of length"
    await authority.set_first(reviewing.db, secret)
    with pytest.raises(authority.Refused):
        await authority.set_counterpart(reviewing.db, "a guess at it", {"policy": "required"})
    async with reviewing.db.connection() as connection:
        assert (await policy_in(connection)).disabled

    now = await authority.set_counterpart(
        reviewing.db, secret, {"policy": "required", "calls": 2}, "set-1"
    )

    assert now["policy"] == "required" and now["calls"] == 2
    assert (
        await authority.set_counterpart(
            reviewing.db, "", {"policy": "required", "calls": 2}, "set-1"
        )
        == now
    )  # sent again: answered from its receipt, and nothing asked


async def test_a_decision_on_a_waiting_review_is_held_to_the_review_as_it_was_shown(
    reviewing: Reviewing,
) -> None:
    """The review has changed since its item was shown (more calls allowed, say): a waiver
    sent for it as it was decides nothing."""
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER

    item = await waiting_for_a_counterpart(reviewing)
    await reviewing.world.stories.extend_review(
        PROJECT,
        HumanAction(
            PRODUCT_OWNER,
            "e-1",
            "F1",
            "extend",
            {"calls": "1", "allowance": "6", "review": item.item_id},
        ),
    )

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert receipt.disposition == "stale" and "changed since it was shown" in receipt.outcome
    assert await reviewing.rows("SELECT * FROM gates") == []


# Astra's first review of step 3b.


async def test_an_extension_shown_for_one_review_funds_no_other(reviewing: Reviewing) -> None:
    """S4-S3B-1.1: the proposal is replaced from another commission between the showing
    and the confirming; the new review, with the same allowance, is not extended."""
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import ANALYST, PRODUCT_OWNER

    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    [shown] = await reviewing.world.column("SELECT exchange_id FROM exchanges")
    await reviewing.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0, replaces=1,
        submitted_for=await reviewing.another_commission(),
    )  # fmt: skip

    receipt = await reviewing.world.stories.extend_review(
        PROJECT,
        HumanAction(PRODUCT_OWNER, "e-1", "F1", "extend",
                    {"calls": "2", "allowance": "6", "review": str(shown)}),
    )  # fmt: skip

    assert receipt.disposition == "stale"
    assert await reviewing.world.column("SELECT allowance FROM exchanges WHERE state = 'open'") == [
        6
    ]


async def test_a_call_set_aside_stays_set_aside_whatever_arrives_after(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.3: the review is waiting the moment the call is set aside; a late
    acceptance is evidence, and a late `not_started` gives its slot back, and neither
    settles the review or wants the work again."""
    await reviewing.with_counterpart("required", calls=2)
    await reviewing.propose(STANDARD_RATE)
    owed = await reviewing.owed()
    call = await uncertain_call(reviewing)
    await reviewing.invocations.decide(by_the_product_owner("r-1", call, "set_aside"))
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    assert await reviewing.world.column("SELECT waiting_for FROM exchanges") == ["set_aside"]

    late = {"disposition": "ACCEPT", "reviewed": owed["digest"], "verdicts": [], "findings": [],
            "asks": [], "repeats": []}  # fmt: skip
    await reviewing.invocations.record(call, returned(late))

    assert await reviewing.rows("SELECT * FROM gates") == []
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    assert (
        await reviewing.rows(
            "SELECT * FROM assignments WHERE kind = 'counterpart' AND state IN ('wanted', 'granted')"
        )
        == []
    )
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")
    await reviewing.control_plane()
    # Set aside by a person: a counterpart appearing does not undo that.
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def moved_on_while_waiting(reviewing: Reviewing, rounds: int, reply: bool) -> Any:
    """A required review, waiting for want of a counterpart, whose proposal has since been
    reconfirmed on a new decision: its item, as shown."""
    from relay.application.inbox import Inbox

    await reviewing.with_counterpart("required", patience_seconds=0, rounds=rounds)
    await reviewing.propose(STANDARD_RATE)
    if reply:
        await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
            await reviewing.work("counterpart")
        )
        [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
        await (await reviewing.analyst(Reviewer({
            "outcome": "delivered", "assumptions": [],
            "delivered": {"findings": [{"finding": str(finding["finding_id"]),
                                        "verdict": "rebutted", "why": "UK only"}],
                          "then": "restate"},
        }))).carry_out(await reviewing.work("respond"))  # fmt: skip
    for session in reviewing.sessions:
        await session.stop()
    await reviewing.control_plane()
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.reconfirm()
    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "counterpart_needed"]  # fmt: skip
    return item


async def test_a_retry_with_no_round_left_takes_what_was_said_to_the_gate(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.4: at the cap, with something said, the dispute goes to the gate."""
    item = await moved_on_while_waiting(reviewing, rounds=2, reply=True)

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )

    assert receipt.disposition == "effective" and "its gate is open" in receipt.outcome
    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_agreed"


async def test_a_retry_that_can_buy_nothing_leaves_the_review_waiting(reviewing: Reviewing) -> None:
    """S4-S3B-1.4: at the cap, with nothing ever said: stale, and still waiting."""
    item = await moved_on_while_waiting(reviewing, rounds=1, reply=False)

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )

    assert receipt.disposition == "stale" and "Waive it" in receipt.outcome
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_a_counterpart_that_appears_is_offered_a_review_that_waited_for_one(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.5, 2.4: the wait was for want of a counterpart; one appears, and its round is
    offered again. The review waits, and its item stays the person's, until a worker is
    granted the work; once one is, a waiver sent for the wait as it was is stale."""
    from relay.application.inbox import Inbox

    item = await waiting_for_a_counterpart(reviewing)
    await reviewing.passed("host-b")
    worker = await reviewing.counterpart(Counterpart(accepting), "host-b")

    await reviewing.control_plane()

    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    assert (await reviewing.work("counterpart"))["state"] == "wanted"
    assert [each.item_id for each in await Inbox(reviewing.db).items(PROJECT)] == [item.item_id]
    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"
    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "agreed"
    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )
    assert receipt.disposition == "stale"


async def test_a_waiver_before_the_grant_leaves_the_offered_work_to_nobody(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.4: offered, and waived before any worker is granted it: the waiver takes
    effect, and the work it offered is no one's to take."""
    item = await waiting_for_a_counterpart(reviewing)
    await reviewing.passed("host-b")
    provider = Counterpart(accepting)
    worker = await reviewing.counterpart(provider, "host-b")
    await reviewing.control_plane()

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert receipt.disposition == "effective"
    assert (await worker.carry_out(await reviewing.work("counterpart"))).startswith("refused")
    assert provider.asked == []


async def test_nothing_is_offered_to_a_counterpart_while_the_feature_is_paused(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.4."""
    await waiting_for_a_counterpart(reviewing)
    await reviewing.world.close("pause", reason="budget review")
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")

    await reviewing.control_plane()

    assert (
        await reviewing.rows(
            "SELECT * FROM assignments WHERE kind = 'counterpart' AND state = 'wanted'"
        )
        == []
    )


async def test_a_waiver_is_of_the_dispute_and_of_this_occasion_of_waiting(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.6: the item shows each finding outstanding; a waiver prepared for one wait
    is no waiver of a later one that looks the same."""
    item = await moved_on_while_waiting(reviewing, rounds=4, reply=True)
    [finding] = item.evidence["findings"]
    assert finding["claim"] == "exports are zero-rated"
    retried = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )
    assert retried.disposition == "effective"
    await reviewing.control_plane()  # no counterpart: the same wait, for the same reason
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert receipt.disposition == "stale"


async def test_only_a_provider_relay_can_serve_is_set_for_the_counterpart(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.7."""
    from relay.application import authority

    await authority.set_first(reviewing.db, "a passphrase of length")
    with pytest.raises(authority.Refused, match="provider is one of codex"):
        await authority.set_counterpart(
            reviewing.db, "a passphrase of length", {"provider": "claude"}
        )


async def test_a_parked_counterpart_call_shows_what_a_retry_buys(reviewing: Reviewing) -> None:
    """S4-S3B-1.13."""
    from relay.application.inbox import Inbox

    await reviewing.with_counterpart(calls=2)
    await reviewing.propose(STANDARD_RATE)
    await uncertain_call(reviewing)

    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "parked_call"]  # fmt: skip

    assert (item.evidence["review_calls_allowed"], item.evidence["review_calls_used"]) == (2, 1)
    assert "whose price Relay does not know" in item.evidence["a_retry"]


async def test_the_board_says_it_is_the_product_owners_turn_when_a_call_is_parked(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.14."""
    from relay.cli.watching import board

    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await uncertain_call(reviewing)

    [review] = (await board(reviewing.db, PROJECT))["reviews"]

    assert review["whose_turn"] == "the Product Owner's (a counterpart's call is parked)"


async def test_a_waiver_for_one_wait_is_no_waiver_of_the_same_wait_again(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-1.6: retried, the same round is owed again, and with no counterpart it waits
    again for the same reason, with nothing spent: only the occasion differs."""
    item = await waiting_for_a_counterpart(reviewing)
    retried = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )
    assert retried == type(retried)("effective", "the counterpart's review is wanted again")
    await reviewing.control_plane()
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert receipt.disposition == "stale"


# Astra's second review of step 3b.


@pytest.mark.parametrize("rounds", [4, 1])
async def test_a_best_effort_set_aside_buys_no_further_round_after_reconfirmation(
    reviewing: Reviewing, rounds: int
) -> None:
    """S4-S3B-2.1: set aside while the proposal waited for its author; reconfirmed, its
    gate opens, and no second call is wanted. With a cap of one round, the person's
    set-aside ended it, and not the cap (S5-S2B-1.10)."""
    await reviewing.with_counterpart(calls=4, rounds=rounds)
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.invocations.decide(by_the_product_owner("r-1", call, "set_aside"))

    assert await reviewing.reconfirm() == 1

    assert (await reviewing.gate())["manifest"]["review"]["outcome"] == "not_reviewed"
    assert (
        await reviewing.rows(
            "SELECT * FROM assignments WHERE kind = 'counterpart' AND state = 'wanted'"
        )
        == []
    )
    assert (
        await reviewing.rows("SELECT * FROM events WHERE event_type = 'exchange.cap_reached'") == []
    )


async def test_a_late_not_started_gives_the_slot_back_and_authorises_no_call(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.2: one slot, held by an uncertain call; the retry refused; then the call is
    found never to have started. The slot comes back, the park stands, nothing is launched."""
    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)
    refused = await reviewing.invocations.decide(by_the_product_owner("r-1", call, "retry"))
    assert refused.disposition == "stale"

    await reviewing.invocations.record(call, ProviderResult(Outcome.NOT_STARTED, reason="never"))

    assert await reviewing.world.column("SELECT used FROM exchanges") == [0]
    [work] = await reviewing.rows("SELECT parked FROM assignments WHERE kind = 'counterpart'")
    assert work["parked"] is not None
    # One item for the call, and no second one (S5-S2A-1.3).
    assert len(await reviewing.rows("SELECT 1 FROM inbox_items WHERE state = 'open'")) == 1
    provider = Counterpart(accepting)
    assert (await (await reviewing.counterpart(provider)).carry_out(
        await reviewing.work("counterpart")
    )).startswith("refused")  # fmt: skip
    assert provider.asked == []


async def test_a_waiver_shown_before_the_decisions_changed_waives_nothing(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.3: an answer and a reconfirmation change the decisions the gate would show,
    keeping the proposal's revision and the last round; a waiver shown before is stale,
    and one shown now takes effect."""
    from relay.application.inbox import Inbox

    item = await waiting_for_a_counterpart(reviewing)
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.reconfirm()

    stale = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )

    assert stale.disposition == "stale"
    [now] = [each for each in await Inbox(reviewing.db).items(PROJECT)
             if each.kind == "counterpart_needed"]  # fmt: skip
    assert now.evidence["proposal_revision"] == item.evidence["proposal_revision"]
    fresh = await reviewing.world.stories.decide_review(PROJECT, on_the_review("w-2", now, "waive"))
    assert fresh.disposition == "effective"


async def test_a_pass_after_a_workers_refusal_lets_that_worker_take_the_review(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.5: the same worker throughout. It said its exact runtime had no pass, and
    the review waited; a pass is made on its host, and it is offered the review."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    worker = await reviewing.counterpart(Counterpart(accepting), "host-b")
    worker._boundaries = SeenToHold()
    worker._boundaries.holding = False
    await worker.carry_out(await reviewing.work("counterpart"))
    await reviewing.control_plane()
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]

    # A pass of the very boundary it said it lacked, made after it said so.
    [lacking] = await reviewing.world.column("SELECT digest FROM counterpart_unable")
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "INSERT INTO boundary_passes (pass_id, digest, role, runtime, observations, passed, "
            "observed_at) VALUES (gen_random_uuid(), %s, 'counterpart', '{}'::jsonb, "
            "'[]'::jsonb, true, clock_timestamp())",
            (lacking,),
        )
    worker._boundaries.holding = True
    await reviewing.control_plane()

    assert await worker.carry_out(await reviewing.work("counterpart")) == "applied"


async def test_a_wait_from_before_the_upgrade_is_given_its_reason_from_the_ledger(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.6: migration 0034, over each reason a wait could have had."""
    from importlib import resources

    sql = (
        resources.files("relay.persistence") / "migrations"
        / "0034_waiting_reasons_of_earlier_waits.sql"
    ).read_text()  # fmt: skip
    await waiting_for_a_counterpart(reviewing)
    [exchange] = await reviewing.world.column("SELECT exchange_id FROM exchanges")
    seen = []
    for why in (None, "the review's allowance of 1 call(s) is used",
                "the Product Owner set the counterpart's call aside"):  # fmt: skip
        async with reviewing.db.connection() as connection:
            if why is not None:
                await connection.execute(
                    "INSERT INTO events (event_id, project_id, sequence, event_type, subject_id, "
                    "payload) SELECT gen_random_uuid(), %s, max(sequence) + 1, "
                    "'exchange.counterpart_unavailable', %s, %s FROM events WHERE project_id = %s",
                    (PROJECT, str(exchange), Jsonb({"why": why}), PROJECT),
                )
            await connection.execute(
                "UPDATE exchanges SET waiting_for = NULL, waiting_since = NULL"
            )
            await connection.execute(sql)
        seen += await reviewing.world.column("SELECT waiting_for FROM exchanges")
    assert seen == ["counterpart", "allowance", "set_aside"]


async def test_the_counterparts_numbers_are_ones_a_review_can_hold(reviewing: Reviewing) -> None:
    """S4-S3B-2.12."""
    from relay.application import authority

    await authority.set_first(reviewing.db, "a passphrase of length")
    for name in ("calls", "rounds", "patience_seconds"):
        with pytest.raises(authority.Refused, match="whole number"):
            await authority.set_counterpart(reviewing.db, "a passphrase of length", {name: 2**31})


async def test_a_parked_analyst_response_is_not_shown_as_a_question(reviewing: Reviewing) -> None:
    """S4-S3B-2.13."""
    from relay.cli.watching import board

    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    await (await reviewing.analyst(Counterpart(
        ProviderResult(Outcome.UNCERTAIN, reason="the stream stopped")
    ))).carry_out(await reviewing.work("respond"))  # fmt: skip

    [review] = (await board(reviewing.db, PROJECT))["reviews"]

    assert (
        review["whose_turn"] == "the Product Owner's (the Analyst's response is parked on its call)"
    )


async def test_work_offered_to_a_returning_counterpart_is_not_ended_by_the_wait(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-2.4: whatever entry point next looks for work the review no longer asks for
    finds the offered round asked for: its work stays wanted while the review waits."""
    from relay.application.exchanges import end_work_overtaken

    await waiting_for_a_counterpart(reviewing)
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")
    await reviewing.control_plane()

    async with reviewing.db.connection() as connection, connection.transaction():
        await end_work_overtaken(connection, PROJECT, "F1")

    assert (await reviewing.work("counterpart"))["state"] == "wanted"


# Astra's third review of step 3b.


async def test_a_worker_that_cannot_serve_ends_no_wait_and_one_that_can_does(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-3.1: A takes the offered work and is refused at admission for want of a pass
    of its runtime; the waiver is still effective. Had B been admitted, it would not be."""
    item = await waiting_for_a_counterpart(reviewing)
    await reviewing.passed("host-b")
    a = await reviewing.counterpart(Counterpart(accepting), "host-b")
    a._boundaries = SeenToHold()
    a._boundaries.holding = False
    await reviewing.control_plane()

    left = await a.carry_out(await reviewing.work("counterpart"))

    assert left.startswith("refused: the bounds")
    assert await reviewing.world.column("SELECT state FROM exchanges") == ["waiting"]
    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("w-1", item, "waive")
    )
    assert receipt.disposition == "effective"


async def test_an_offered_round_of_material_since_changed_is_not_reviewed(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-3.2: offered, then the decisions change and the proposal is reconfirmed. The
    offered round is abandoned; the next offer is of the proposal as it now stands, which
    the worker reviews, once."""
    await waiting_for_a_counterpart(reviewing)
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")
    await reviewing.control_plane()
    [offered] = await reviewing.rows(
        "SELECT round_id, digest FROM exchange_rounds WHERE state = 'owed'"
    )
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.reconfirm()
    assert await reviewing.world.column(
        f"SELECT state FROM exchange_rounds WHERE round_id = '{offered['round_id']}'"
    ) == ["abandoned"]

    await reviewing.control_plane()

    now = await reviewing.owed()
    assert now["digest"] != offered["digest"]
    provider = Counterpart(accepting)
    assert (
        await (await reviewing.counterpart(provider, "host-b")).carry_out(
            await reviewing.work("counterpart")
        )
        == "applied"
    )
    assert len(provider.asked) == 1 and now["digest"] in provider.asked[0].briefing


async def test_a_required_review_keeps_its_rounds_when_a_call_is_set_aside(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-3.3: set aside, retried, then challenged: the Analyst is owed a response, and
    the cap is the four it started with."""
    from relay.application.inbox import Inbox

    await reviewing.with_counterpart("required", calls=4)
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)
    await reviewing.invocations.decide(by_the_product_owner("r-1", call, "set_aside"))
    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "counterpart_needed"]  # fmt: skip
    await reviewing.world.stories.decide_review(PROJECT, on_the_review("r-2", item, "retry"))

    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )

    assert (await reviewing.work("respond"))["state"] == "wanted"
    assert await reviewing.world.column("SELECT cap FROM exchanges") == [4]
    # And the round after the Analyst's answer is the counterpart's, as four rounds allow.
    [finding] = await reviewing.rows("SELECT finding_id FROM exchange_findings")
    await (await reviewing.analyst(Reviewer({
        "outcome": "delivered", "assumptions": [],
        "delivered": {"findings": [{"finding": str(finding["finding_id"]), "verdict": "rebutted",
                                    "why": "UK only"}], "then": "restate"},
    }))).carry_out(await reviewing.work("respond"))  # fmt: skip
    assert (await reviewing.owed())["number"] == 2
    assert await reviewing.rows("SELECT * FROM gates") == []


async def test_a_retry_of_a_round_already_offered_wants_it_and_buys_nothing_more(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-3.4."""
    item = await waiting_for_a_counterpart(reviewing, rounds=1)
    await reviewing.passed("host-b")
    await reviewing.session("counterpart", "host-b")
    await reviewing.control_plane()

    receipt = await reviewing.world.stories.decide_review(
        PROJECT, on_the_review("r-1", item, "retry")
    )

    assert receipt.disposition == "effective"
    assert len(await reviewing.rows(
        "SELECT * FROM assignments WHERE kind = 'counterpart' AND state = 'wanted'"
    )) == 1  # fmt: skip
    assert await reviewing.world.column("SELECT used FROM exchanges") == [0]


async def test_a_pass_of_another_boundary_repairs_no_refusal(reviewing: Reviewing) -> None:
    """S4-S3B-3.5: the worker lacked a pass of its own runtime; a pass made since of another
    boundary (another model, say) leaves it out."""
    await reviewing.with_counterpart("required", patience_seconds=0)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.passed("host-b")
    worker = await reviewing.counterpart(Counterpart(accepting), "host-b")
    worker._boundaries = SeenToHold()
    worker._boundaries.holding = False
    await worker.carry_out(await reviewing.work("counterpart"))
    await reviewing.control_plane()
    await reviewing.passed("host-b", model="gpt-6-sol")
    await reviewing.passed("host-b")  # the host and model, not the boundary it lacked

    await reviewing.control_plane()

    assert (
        await reviewing.rows(
            "SELECT * FROM assignments WHERE kind = 'counterpart' AND state = 'wanted'"
        )
        == []
    )


async def test_the_inbox_is_read_whole_when_a_review_is_taken_between_its_reads(
    reviewing: Reviewing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S3B-3.9."""
    from relay.application import inbox

    await waiting_for_a_counterpart(reviewing)

    async def taken_meanwhile(*_: Any) -> None:
        return None

    monkeypatch.setattr(inbox, "review_evidence", taken_meanwhile)

    assert [each for each in await inbox.Inbox(reviewing.db).items(PROJECT)
            if each.kind == "counterpart_needed"] == []  # fmt: skip


async def test_a_parked_call_whose_slot_came_back_says_so(reviewing: Reviewing) -> None:
    """S4-S3B-3.10."""
    from relay.application.inbox import Inbox

    await reviewing.with_counterpart(calls=1)
    await reviewing.propose(STANDARD_RATE)
    call = await uncertain_call(reviewing)
    await reviewing.invocations.record(call, ProviderResult(Outcome.NOT_STARTED, reason="never"))

    [item] = [each for each in await Inbox(reviewing.db).items(PROJECT)
              if each.kind == "parked_call"]  # fmt: skip

    assert "slot was given back" in item.evidence["a_retry"]


async def test_a_missing_worker_wait_that_mentions_an_allowance_is_still_one(
    reviewing: Reviewing,
) -> None:
    """S4-S3B-3.11: migration 0035, over a wait 0034 read as the allowance used."""
    from importlib import resources

    sql = (
        resources.files("relay.persistence") / "migrations" / "0035_set_aside_and_repairs.sql"
    ).read_text()
    await waiting_for_a_counterpart(reviewing)
    [exchange] = await reviewing.world.column("SELECT exchange_id FROM exchanges")
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "INSERT INTO events (event_id, project_id, sequence, event_type, subject_id, payload) "
            "SELECT gen_random_uuid(), %s, max(sequence) + 1, 'exchange.counterpart_unavailable', "
            "%s, %s FROM events WHERE project_id = %s",
            (PROJECT, str(exchange),
             Jsonb({"why": "no counterpart worker: host-b cannot serve it: allowance-x"}), PROJECT),
        )  # fmt: skip
        await connection.execute("UPDATE exchanges SET waiting_for = 'allowance'")
        update = sql[sql.index("UPDATE exchanges e SET waiting_for = 'counterpart'") :]
        await connection.execute(update)

    assert await reviewing.world.column("SELECT waiting_for FROM exchanges") == ["counterpart"]


async def test_an_analyst_response_set_aside_is_nobodys_turn(reviewing: Reviewing) -> None:
    """S4-S3B-3.12: the Product Owner's turn while the parked response asks them; set aside,
    no longer."""
    from relay.cli.watching import board

    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    await (await reviewing.analyst(Counterpart(
        ProviderResult(Outcome.UNCERTAIN, reason="the stream stopped")
    ))).carry_out(await reviewing.work("respond"))  # fmt: skip
    [before] = (await board(reviewing.db, PROJECT))["reviews"]
    [call] = await reviewing.world.column(
        "SELECT invocation_id FROM invocations WHERE role = 'analyst'"
    )
    await reviewing.invocations.decide(by_the_product_owner("s-1", call, "set_aside"))  # type: ignore[arg-type]

    [after] = (await board(reviewing.db, PROJECT))["reviews"]

    assert before["whose_turn"].startswith("the Product Owner's")
    assert not after["whose_turn"].startswith("the Product Owner's")


async def test_each_model_is_offered_exactly_the_identities_it_may_name(
    reviewing: Reviewing,
) -> None:
    """Step 4: a real Analyst named the findings it answered otherwise than by their
    identities, three times. The Analyst's response, and the counterpart's next round,
    each offer exactly the identities there are to name."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")
    analyst = Reviewer({
        "outcome": "delivered", "assumptions": [],
        "delivered": {"findings": [{"finding": finding, "verdict": "rebutted", "why": "UK"}],
                      "then": "restate"},
    })  # fmt: skip
    await (await reviewing.analyst(analyst)).carry_out(await reviewing.work("respond"))
    asked = analyst.asked[0].schema["properties"]["delivered"]["properties"]["findings"]
    assert asked["items"]["properties"]["finding"] == {"enum": [finding]}
    provider = Counterpart(accepting)

    await (await reviewing.counterpart(provider)).carry_out(await reviewing.work("counterpart"))

    verdicts = provider.asked[0].schema["properties"]["verdicts"]
    assert verdicts["items"]["properties"]["finding"] == {"enum": [finding]}


async def test_the_gate_shows_what_was_said_and_settled_in_the_review(reviewing: Reviewing) -> None:
    """Step 4: a challenge answered and resolved is shown at the gate, with the rounds it
    was raised and resolved in and how the Analyst answered, beside how the review ended."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")
    await (await reviewing.analyst(Reviewer({
        "outcome": "delivered", "assumptions": [],
        "delivered": {"findings": [{"finding": finding, "verdict": "rebutted",
                                    "why": "the shop sells in the UK only"}],
                      "then": "restate"},
    }))).carry_out(await reviewing.work("respond"))  # fmt: skip

    await (await reviewing.counterpart(Counterpart(accepting))).carry_out(
        await reviewing.work("counterpart")
    )

    review = (await reviewing.gate())["manifest"]["review"]
    assert review["outcome"] == "agreed"
    [resolved] = review["resolved"]
    assert resolved["claim"] == "exports are zero-rated"
    assert (resolved["raised_in"]["round"], resolved["resolved_in"]["round"]) == (1, 2)
    assert [(each["round"], each.get("the_analyst"), each.get("the_counterpart"), each["why"])
            for each in resolved["what_was_said"]] == [
        (1, "rebutted", None, "the shop sells in the UK only"),
        (2, None, "resolved", "answered"),
    ]  # fmt: skip
    # Who gave each reply that took effect: the agent, and its definition's hash.
    assert {each["agent"]["name"] for each in review["reviewed_by"]} == {"alf-user-story-writer"}
    assert all(len(each["agent"]["sha256"]) == 64 for each in review["reviewed_by"])


async def test_a_finding_that_stood_and_then_was_resolved_shows_why_each_time(
    reviewing: Reviewing,
) -> None:
    """S4-S4-1.2: rebutted, stands with a reason, accepted and revised, then resolved."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    await (await reviewing.counterpart(Counterpart(challenging))).carry_out(
        await reviewing.work("counterpart")
    )
    [finding] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")

    def answering(verdict: str, why: str, then: str, **more: Any) -> Reviewer:
        return Reviewer({"outcome": "delivered", "assumptions": [], "delivered": {
            "findings": [{"finding": finding, "verdict": verdict, "why": why}],
            "then": then, **more}})  # fmt: skip

    await (await reviewing.analyst(answering("rebutted", "UK only", "restate"))).carry_out(
        await reviewing.work("respond")
    )
    await (await reviewing.counterpart(Counterpart(standing))).carry_out(
        await reviewing.work("counterpart")
    )
    revised = {"change": "new", "story_id": "S1", "title": "Standard rate, in the UK",
               "outcome": "a gross price for a UK sale",
               "criteria": [{"id": "AC1", "text": "100 net is shown as 120"}]}  # fmt: skip
    await (await reviewing.analyst(answering(
        "accepted", "it says UK sales now", "revise", stories=[revised]
    ))).carry_out(await reviewing.work("respond"))  # fmt: skip
    await (await reviewing.counterpart(Counterpart(accepting))).carry_out(
        await reviewing.work("counterpart")
    )

    [resolved] = (await reviewing.gate())["manifest"]["review"]["resolved"]
    assert [(each["round"], each.get("the_analyst") or each.get("the_counterpart"), each["why"])
            for each in resolved["what_was_said"]] == [
        (1, "rebutted", "UK only"),
        (2, "stands", "the UK sells abroad too"),
        (2, "accepted", "it says UK sales now"),
        (3, "resolved", "answered"),
    ]  # fmt: skip
    assert resolved["evidence"] == "VAT rules"


async def test_a_carried_finding_is_shown_as_raised_where_it_was_first_raised(
    reviewing: Reviewing,
) -> None:
    """S4-S4-1.3: raised in round 1 of one review, carried into the next by a send-back,
    resolved there."""
    await reviewing.with_counterpart(rounds=1)
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await reviewing.reply(first, **challenge())
    await reviewing.world.decide(
        (await reviewing.gate())["gate_id"], "request_changes", reason="no"
    )
    [successor] = await reviewing.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await reviewing.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip
    second = await reviewing.owed()
    [carried] = await reviewing.world.column(
        "SELECT finding_id::text FROM exchange_findings WHERE state = 'outstanding'"
    )
    await reviewing.reply(second, disposition="ACCEPT",
                          verdicts=[{"finding": carried, "verdict": "resolved"}])  # fmt: skip

    [resolved] = (await reviewing.gate())["manifest"]["review"]["resolved"]
    [origin] = await reviewing.world.column(
        f"SELECT exchange_id::text FROM exchange_rounds WHERE round_id = '{first['round_id']}'"
    )
    assert resolved["raised_in"] == {"review": origin, "round": 1}
    assert resolved["resolved_in"]["round"] == 1 and resolved["resolved_in"]["review"] != origin


async def test_a_closed_request_keeps_what_was_answered_before_and_when_it_closed(
    reviewing: Reviewing,
) -> None:
    """S4-S4-1.4: asked, answered, asked again, answered again, then closed by an
    acceptance."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    def asking(request: Request) -> dict[str, Any]:
        return {**_of(request), "disposition": "REQUEST_INFORMATION",
                "asks": ["Is the price shown gross or net?"]}  # fmt: skip

    await (await reviewing.counterpart(Counterpart(asking))).carry_out(
        await reviewing.work("counterpart")
    )
    [request] = await reviewing.world.column("SELECT request_id::text FROM exchange_requests")

    def answer(text: str) -> Reviewer:
        return Reviewer({"outcome": "delivered", "assumptions": [], "delivered": {
            "then": "restate", "requests": [{"request": request, "answer": text}]}})  # fmt: skip

    await (await reviewing.analyst(answer("whatever the till says"))).carry_out(
        await reviewing.work("respond")
    )

    def repeating(asked: Request) -> dict[str, Any]:
        return {**_of(asked), "disposition": "REQUEST_INFORMATION", "repeats": [request]}

    await (await reviewing.counterpart(Counterpart(repeating))).carry_out(
        await reviewing.work("counterpart")
    )
    await (await reviewing.analyst(answer("gross, always"))).carry_out(
        await reviewing.work("respond")
    )
    await (await reviewing.counterpart(Counterpart(accepting))).carry_out(
        await reviewing.work("counterpart")
    )

    [closed] = (await reviewing.gate())["manifest"]["review"]["answered_and_closed"]
    assert closed["request"] == request and closed["answer"] == "gross, always"
    assert [each["answer"] for each in closed["answered_before_and_asked_again"]] == [
        "whatever the till says"
    ]
    assert (closed["answered_in"]["round"], closed["closed_by_the_reply_of"]["round"]) == (2, 3)


async def test_a_finding_carried_through_two_send_backs_keeps_what_was_said_in_each(
    reviewing: Reviewing,
) -> None:
    """S4-S4-2.2: raised in A, rebutted in B, resolved in C."""
    await reviewing.with_counterpart(rounds=1)
    await reviewing.propose(STANDARD_RATE)
    await reviewing.reply(await reviewing.owed(), **challenge())

    async def send_back_and_publish_again() -> None:
        await reviewing.world.decide((await reviewing.gate())["gate_id"], "request_changes",
                                     reason="again")  # fmt: skip
        [work] = await reviewing.world.column(
            "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
            "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
        )
        await reviewing.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
            submitted_for=work,  # type: ignore[arg-type]
        )  # fmt: skip

    await send_back_and_publish_again()
    in_b = await reviewing.owed()
    [carried] = await reviewing.world.column(
        "SELECT finding_id::text FROM exchange_findings WHERE state = 'outstanding'"
    )
    await reviewing.reply(in_b, disposition="CHALLENGE",
                          verdicts=[{"finding": carried, "verdict": "stands",
                                     "why": "B says it still stands"}])  # fmt: skip
    await send_back_and_publish_again()
    [again] = await reviewing.world.column(
        "SELECT finding_id::text FROM exchange_findings WHERE state = 'outstanding'"
    )
    await reviewing.reply(await reviewing.owed(), disposition="ACCEPT",
                          verdicts=[{"finding": again, "verdict": "resolved",
                                     "why": "C finds it answered"}])  # fmt: skip

    [resolved] = (await reviewing.gate())["manifest"]["review"]["resolved"]
    said = [each["why"] for each in resolved["what_was_said"]]
    assert said == ["B says it still stands", "C finds it answered"]
    reviews = {each["review"] for each in resolved["what_was_said"]}
    assert len(reviews) == 2 and resolved["raised_in"]["review"] not in reviews


async def test_a_carried_request_keeps_where_it_was_answered(reviewing: Reviewing) -> None:
    """S4-S4-2.3: asked and answered in A, carried by an outage and a send-back, closed by
    B's first reply: where it was answered and where it was closed, each with its review."""
    await reviewing.with_counterpart(rounds=2)
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await reviewing.reply(first, disposition="REQUEST_INFORMATION", asks=["Gross or net?"])
    [request] = await reviewing.world.column("SELECT request_id::text FROM exchange_requests")
    await reviewing.respond(first["round_id"], restate=True,
                            requests=[{"request": request, "answer": "gross"}])  # fmt: skip
    await reviewing.unavailable()
    await reviewing.world.decide((await reviewing.gate())["gate_id"], "request_changes", reason="b")
    [work] = await reviewing.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await reviewing.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=work,  # type: ignore[arg-type]
    )  # fmt: skip

    await reviewing.reply(await reviewing.owed(), disposition="ACCEPT")

    [closed] = (await reviewing.gate())["manifest"]["review"]["answered_and_closed"]
    [origin] = await reviewing.world.column(
        f"SELECT exchange_id::text FROM exchange_rounds WHERE round_id = '{first['round_id']}'"
    )
    assert closed["answered_in"] == {"review": origin, "round": 1}
    assert closed["closed_by_the_reply_of"]["round"] == 1
    assert closed["closed_by_the_reply_of"]["review"] != origin


async def test_a_verdict_kept_only_as_evidence_is_shown_as_taking_no_effect(
    reviewing: Reviewing,
) -> None:
    """S4-S4-2.4: round 2's `resolved` arrives after the basis moved and is kept; round 3
    resolves the finding. Both are said, and the first is marked as having taken no
    effect."""
    await reviewing.with_counterpart(rounds=4)
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await reviewing.reply(first, **challenge())
    [finding] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")
    await reviewing.respond(first["round_id"], restate=True,
                            findings=[{"finding": finding, "verdict": "rebutted", "why": "no"}])  # fmt: skip
    second = await reviewing.owed()
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.reply(second, disposition="ACCEPT",
                          verdicts=[{"finding": finding, "verdict": "resolved",
                                     "why": "too early"}])  # fmt: skip
    await reviewing.reconfirm()
    await reviewing.reply(await reviewing.owed(), disposition="ACCEPT",
                          verdicts=[{"finding": finding, "verdict": "resolved",
                                     "why": "now"}])  # fmt: skip

    [resolved] = (await reviewing.gate())["manifest"]["review"]["resolved"]
    counterpart = [each for each in resolved["what_was_said"] if "the_counterpart" in each]
    assert [(each["why"], "took_no_effect" in each) for each in counterpart] == [
        ("too early", True), ("now", False)
    ]  # fmt: skip


async def test_the_counterpart_is_told_to_give_only_the_lists_it_is_offered(
    reviewing: Reviewing,
) -> None:
    """S4-S4-2.5: a first round offers no verdicts and says so; a round with a finding to
    give a verdict on offers it and asks for it."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)
    first = Counterpart(challenging)
    await (await reviewing.counterpart(first)).carry_out(await reviewing.work("counterpart"))
    [finding] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")
    await (await reviewing.analyst(Reviewer({
        "outcome": "delivered", "assumptions": [],
        "delivered": {"findings": [{"finding": finding, "verdict": "rebutted", "why": "UK"}],
                      "then": "restate"},
    }))).carry_out(await reviewing.work("respond"))  # fmt: skip
    second = Counterpart(accepting)

    await (await reviewing.counterpart(second)).carry_out(await reviewing.work("counterpart"))

    told_first, told_second = first.asked[0].briefing, second.asked[0].briefing
    assert "you give no verdicts" in told_first and "Give findings, asks, each a list" in told_first
    assert "Give verdicts, findings, asks, each a list" in told_second
    assert "verdicts" not in first.asked[0].schema["properties"]
    assert "verdicts" in second.asked[0].schema["properties"]


async def test_a_verdict_that_took_effect_is_not_marked_when_its_round_is_later_overtaken(
    reviewing: Reviewing,
) -> None:
    """S4-S4-3.3: round 2 resolves A and raises B, and its effects are applied; then the
    basis moves and reconfirmation overtakes the response it owed. A's resolution in
    round 2 took effect, and is not marked as evidence only."""
    await reviewing.with_counterpart(rounds=4)
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await reviewing.reply(first, **challenge("A"))
    [a] = await reviewing.world.column("SELECT finding_id::text FROM exchange_findings")
    await reviewing.respond(first["round_id"], restate=True,
                            findings=[{"finding": a, "verdict": "rebutted", "why": "no"}])  # fmt: skip
    await reviewing.reply(
        await reviewing.owed(),
        **{**challenge("B"), "verdicts": [{"finding": a, "verdict": "resolved", "why": "fair"}]},
    )
    question = await reviewing.world.ask(None)
    await reviewing.world.answer(question, "exports are zero-rated")
    await reviewing.reconfirm()
    [b] = await reviewing.world.column(
        "SELECT finding_id::text FROM exchange_findings WHERE state = 'outstanding'"
    )
    await reviewing.reply(await reviewing.owed(), disposition="ACCEPT",
                          verdicts=[{"finding": b, "verdict": "resolved", "why": "now"}])  # fmt: skip

    resolved = {
        each["claim"]: each for each in (await reviewing.gate())["manifest"]["review"]["resolved"]
    }
    [fair] = [each for each in resolved["A"]["what_was_said"] if each.get("why") == "fair"]
    assert "took_no_effect" not in fair


async def test_a_reservation_is_shown_with_its_evidence_and_proposed_resolution(
    reviewing: Reviewing,
) -> None:
    """S4-S4-3.4."""
    await reviewing.with_counterpart()
    await reviewing.propose(STANDARD_RATE)

    await reviewing.reply(
        await reviewing.owed(), disposition="ACCEPT_WITH_RESERVATIONS",
        findings=[{"claim": "rounding is unstated", "evidence": "the problem says whole numbers",
                   "resolution": "ask the Product Owner", "blocking": False}],
    )  # fmt: skip

    [reservation] = (await reviewing.gate())["manifest"]["review"]["reservations"]
    assert (reservation["claim"], reservation["evidence"], reservation["proposed"]) == (
        "rounding is unstated", "the problem says whole numbers", "ask the Product Owner"
    )  # fmt: skip


async def test_a_request_carried_by_the_build_before_recovers_where_it_was_answered(
    reviewing: Reviewing,
) -> None:
    """S4-S4-3.5: the copy has no answering round, as the build before made it; the request
    it was carried from has one."""
    await reviewing.with_counterpart(rounds=2)
    await reviewing.propose(STANDARD_RATE)
    first = await reviewing.owed()
    await reviewing.reply(first, disposition="REQUEST_INFORMATION", asks=["Gross or net?"])
    [request] = await reviewing.world.column("SELECT request_id::text FROM exchange_requests")
    await reviewing.respond(first["round_id"], restate=True,
                            requests=[{"request": request, "answer": "gross"}])  # fmt: skip
    await reviewing.unavailable()
    await reviewing.world.decide((await reviewing.gate())["gate_id"], "request_changes", reason="b")
    [work] = await reviewing.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await reviewing.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=work,  # type: ignore[arg-type]
    )  # fmt: skip
    async with reviewing.db.connection() as connection:
        await connection.execute(
            "UPDATE exchange_requests SET answered_in = NULL WHERE inherited_of IS NOT NULL"
        )

    await reviewing.reply(await reviewing.owed(), disposition="ACCEPT")

    [closed] = (await reviewing.gate())["manifest"]["review"]["answered_and_closed"]
    assert closed["answered_in"]["round"] == 1
