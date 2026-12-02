"""A feature delivered by workers: from the stated problem to a completed feature, with
nothing called but each role's worker, the pass, and a person's decisions at the gates.
The providers are scripted; what is real is everything around them."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from relay.application.authoring import (
    AssessTask,
    ReconfirmTask,
    RoadmapTask,
    SealTask,
    SpecifyTask,
)
from relay.application.features import Features
from relay.application.invocations import Invocations
from relay.application.tasks import BuildTask, Profile, ReviewTask, Tasks, Workspaces
from relay.application.usage import (
    beside_its_summary,
    frozen_account,
    live_usage,
    summary_text,
)
from relay.application.worker import Worker
from relay.application.workers import WorkerSession
from relay.providers.claude import Outcome, ProviderResult, Request
from relay.providers.stream import Terminal
from tests.integration.completion_world import CompletionWorld
from tests.integration.fixtures import PRODUCT_OWNER, VAT_APPLIES_STANDARD_RATE
from tests.integration.test_review_task import NOTHING_FOUND, replying
from tests.integration.test_roadmap_task import S1, proposing
from tests.integration.test_worker import RUNTIME, SeenToHold
from tests.integration.trunk_world import PROJECT

AGENTS = (
    "alf-user-story-writer",
    "alf-atdd-developer",
    "alf-test-design-reviewer",
    "alf-security-assessor",
)
STANDARD_RATE_CONTRACT = {
    "contract_id": "B1-standard-rate",
    "observes": "the gross amount printed for a net amount at the standard rate",
    "argv": ["python3", "vat.py", "100"],
    "timeout_seconds": 30,
    "expect_exit_code": 0,
    "expect_stdout": "120\n",
    "baseline_exit_code": 0,
    "baseline_stdout": "100\n",
}


def delivering(**delivered: Any) -> dict[str, Any]:
    return {"outcome": "delivered", "assumptions": [], "delivered": delivered}


B1 = delivering(
    demonstrated=False,
    behaviour_id="B1",
    summary="the standard rate is applied",
    demonstrates=["AC1"],
    contract=STANDARD_RATE_CONTRACT,
)
DEMONSTRATED = delivering(demonstrated=True)
VOUCHED = delivering(statement="B1 shows 120 for 100, which is AC1")
# The Analyst's assessment: a statement and its verdict (S6-1.6).
ASSESSED = delivering(statement="B1 shows 120 for 100, which is AC1", verdict="met")


class Role:
    """A provider for one role: for each call it is told what kind of work it is by the
    briefing's own words, and gives the next reply it has for that."""

    def __init__(self, **replies: list[Any]) -> None:
        self.replies = replies
        self.asked: list[Request] = []

    async def invoke(self, request: Request, **_: Any) -> ProviderResult:
        self.asked.append(request)
        for marker, waiting in self.replies.items():
            if marker.replace("_", " ") in request.briefing:
                assert waiting, f"nothing more scripted for {marker!r}: {request.briefing[-600:]}"
                reply = waiting.pop(0)
                if callable(reply):
                    reply = reply(request)
                return replying(reply)
        raise AssertionError(f"nothing scripted for: {request.briefing[:200]}")


def builds(files: dict[str, str]) -> Any:
    def build(request: Request) -> dict[str, str]:
        for name, content in files.items():
            (request.workdir / name).write_text(content)
        return {"note": "applied the standard rate"}

    return build


class Delivering:
    def __init__(
        self,
        world: CompletionWorld,
        tmp_path: Path,
        profile: Profile | None = None,
        definitions: Path | None = None,
    ) -> None:
        # What a worker is shown to run within, and on what: stand-ins unless a test
        # that makes real calls puts the real ones here.
        self.boundaries: Any = SeenToHold()
        self.runtime: Any = lambda: RUNTIME
        self.world = world
        agents = tmp_path / "agents"
        agents.mkdir()
        for name in AGENTS:
            (agents / f"{name}.md").write_text(f"---\nname: {name}\n---\nDo the work.\n")
        # One-line stand-ins, unless a test names where the real definitions are.
        agents = definitions or agents
        self.invocations = Invocations(world.database)
        profile = profile or Profile("claude-sonnet-5-5")
        workspaces = Workspaces(tmp_path.resolve() / "workspaces")
        common = (world.database, self.invocations, workspaces, world.mirrors, [agents], profile)
        roadmap = RoadmapTask(*common)
        build = BuildTask(
            world.database,
            world.behaviours,
            self.invocations,
            workspaces,
            world.mirrors,
            [agents],
            profile,
        )
        review = ReviewTask(
            world.database, world.reviews, self.invocations, workspaces, [agents], profile
        )
        self.by_role: dict[str, dict[str, Any]] = {
            "analyst": {
                "plan": roadmap,
                "revise": roadmap,
                "correct": roadmap,
                "assess": AssessTask(*common),
                "reconfirm": ReconfirmTask("analyst", world.decisions, *common),
            },
            "verifier": {
                "specify": SpecifyTask(*common),
                "seal": SealTask(*common),
                "reconfirm": ReconfirmTask("verifier", world.decisions, *common),
            },
            "builder": {"build": build, "remediate": build},
            "qa": {"review": review},
            "sentinel": {"review": review},
        }
        every: dict[Any, Any] = {}
        for role, tasks in self.by_role.items():
            for kind, task in tasks.items():
                every[(kind, role) if kind == "reconfirm" else kind] = task
        Tasks(every).attach(self.invocations)
        world.features = Features(
            world.database,
            world.reviews,
            world.integration,
            invocations=self.invocations,
            behaviours=world.behaviours,
        )
        world.decisions._features = world.features
        self.workers: dict[str, Worker] = {}
        self.sessions: list[WorkerSession] = []
        self.left: list[str] = []

    async def staff(self, **providers: Any) -> None:
        for role, provider in providers.items():
            session = await WorkerSession.start(self.world.database, role)
            self.sessions.append(session)
            self.workers[role] = Worker(
                session,
                self.world.claims,
                self.invocations,
                provider,
                self.by_role[role],
                self.boundaries,
                self.runtime,
                then=self.world.features.reconcile,
            )

    async def work(self) -> None:
        """Every worker takes up whatever is wanted of it, until nothing more comes of
        that. Nobody but a worker and the pass does anything here."""
        tried: set[tuple[object, object]] = set()
        while True:
            async with self.world.database.connection() as connection:
                wanted = await (
                    await connection.execute(
                        # With how many calls each has had: work the control plane handed
                        # back after refusing a result is wanted again, and is offered
                        # again, as its command would be delivered again.
                        "SELECT a.*, (SELECT count(*) FROM invocations v WHERE v.assignment_id "
                        "= a.assignment_id) AS calls FROM assignments a WHERE a.project_id = %s "
                        "AND a.state = 'wanted' AND a.role = ANY(%s) ORDER BY a.created_at",
                        (PROJECT, list(self.workers)),
                    )
                ).fetchall()
            fresh = [each for each in wanted if (each["assignment_id"], each["calls"]) not in tried]
            if not fresh:
                return
            for assignment in fresh:
                tried.add((assignment["assignment_id"], assignment["calls"]))
                left = await self.workers[assignment["role"]].carry_out(assignment)
                self.left.append(f"{assignment['kind']}: {left}")

    async def done(self) -> list[object]:
        return await self.world.column(
            "SELECT kind FROM assignments WHERE state = 'done' ORDER BY created_at"
        )


async def test_a_feature_is_delivered_by_workers_and_a_persons_decisions_alone(
    delivering_world: Delivering,
) -> None:
    """S3-18.7, S3-19.8, S3-19.9: nothing here publishes a candidate, asks for a red or
    an integration, or runs a pass of its own."""
    at, world = delivering_world, delivering_world.world
    await at.staff(
        analyst=Role(You_propose_the_roadmap=[proposing(S1)], You_are_asked_to_assess=[ASSESSED]),
        verifier=Role(
            You_decide_how_a_user_story_is_shown=[B1, DEMONSTRATED],
            You_are_asked_to_vouch=[VOUCHED],
        ),
        builder=Role(You_are_the_Builder=[builds({"vat.py": VAT_APPLIES_STANDARD_RATE})]),
        qa=Role(You_are_reviewing=[NOTHING_FOUND]),
        sentinel=Role(You_are_reviewing=[NOTHING_FOUND]),
    )

    await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await at.work()
    [roadmap] = await world.stories.inbox(PROJECT)
    assert roadmap.kind == "roadmap"
    await world.decide(roadmap.gate_id)
    await at.work()

    [story] = await world.stories.inbox(PROJECT)
    assert (story.kind, story.story_id) == ("story", "S1"), at.left
    assert story.manifest["assessment"]["statement"] == "B1 shows 120 for 100, which is AC1"
    on_trunk = world.git("show", f"{world.trunk()}:vat.py", at=world.remote)
    assert on_trunk == VAT_APPLIES_STANDARD_RATE.strip()
    # The gate keeps the story's costs as they stood when it opened, its feature's own
    # work apart; a report that arrives later changes the account and not the gate
    # (S6-1.9, S6-S3-1.6).
    from relay.application.usage import story_usage
    from relay.cli import reading

    frozen = story.manifest["costs"]
    assert "usage" not in story.manifest and frozen["calls"] >= 6
    assert frozen["of_the_feature_and_no_story"]["calls"] == 1  # the roadmap's proposal
    assert await story_usage(world.database, PROJECT, "S1") == {
        each: frozen[each] for each in frozen if each != "as_of"
    }
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE invocations SET provider_cost_usd = 9 WHERE invocation_id = (SELECT "
            "v.invocation_id FROM invocations v JOIN assignments a USING (assignment_id) "
            "WHERE a.story_id = 'S1' AND a.kind = 'build' LIMIT 1)"
        )
    now = await story_usage(world.database, PROJECT, "S1")
    assert now["cost_by_the_budgets_rule"] != frozen["cost_by_the_budgets_rule"]
    assert now["cost_by_the_budgets_rule"]["by_role"]["builder"]["cost_usd_known"] == "9"
    assert now["of_the_feature_and_no_story"] == frozen["of_the_feature_and_no_story"]
    shown = await reading.gate(world.database, PROJECT, str(story.gate_id))
    assert shown is not None and shown["manifest"]["costs"] == frozen
    assert shown["manifest_digest"] == story.manifest_digest
    await world.decide(story.gate_id)
    await at.work()

    assert await world.feature() == "completed", at.left
    assert await at.done() == [
        "plan",
        "specify",
        "red",
        "build",
        "review",
        "review",
        "integrate",
        "specify",
        "seal",
        "assess",
        "complete",
    ]
    assert await world.column(
        "SELECT count(*) FROM assignments WHERE state IN ('wanted', 'granted')"
    ) == [0]


def metered(reply: Any, *, cost: float | None = 0.01) -> ProviderResult:
    """A reply as the real CLI reports one: with what it used and what it cost."""
    envelope: dict[str, Any] = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "structured_output": reply,
        "modelUsage": {
            "claude-haiku-5-5": {
                "inputTokens": 100,
                "outputTokens": 20,
                "cacheReadInputTokens": 5,
                "cacheCreationInputTokens": 0,
                "cacheCreationEphemeral5mInputTokens": 0,
                "cacheCreationEphemeral1hInputTokens": 0,
            }
        },
    }
    if cost is not None:
        envelope["total_cost_usd"] = cost
    return ProviderResult(Outcome.RETURNED, Terminal(envelope))


class Metered(Role):
    async def invoke(self, request: Request, **named: Any) -> ProviderResult:
        result = await super().invoke(request, **named)
        assert result.terminal is not None
        return metered(result.terminal.structured_output)


async def test_a_features_summary_says_what_its_calls_used_by_role_as_known_when_it_completed(
    delivering_world: Delivering,
) -> None:
    """S3-18.10: totals over the calls that had ended, and beside them how many had not.
    Never shown as zero: what is not known is said to be unknown."""
    at, world = delivering_world, delivering_world.world
    await at.staff(
        analyst=Metered(
            You_propose_the_roadmap=[proposing(S1)], You_are_asked_to_assess=[ASSESSED]
        ),
        verifier=Metered(
            You_decide_how_a_user_story_is_shown=[B1, DEMONSTRATED],
            You_are_asked_to_vouch=[VOUCHED],
        ),
        builder=Metered(You_are_the_Builder=[builds({"vat.py": VAT_APPLIES_STANDARD_RATE})]),
        qa=Metered(You_are_reviewing=[NOTHING_FOUND]),
        sentinel=Role(You_are_reviewing=[NOTHING_FOUND]),  # reports nothing of what it used
    )
    await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await at.work()
    await world.decide(await world.gate())
    await at.work()
    # A call still in flight when the feature completes: its use is not known then.
    await world.column(
        "INSERT INTO invocations SELECT gen_random_uuid(), assignment_id, project_id, grant_id, "
        "attempt + 1, worker_id, role, provider, model, effort, agent_name, agent_path, "
        "agent_sha256, agent_revision, agent_dirty, effective_agent_sha256, briefing, "
        "briefing_sha256, schema_sha256, schema, evidence, admitted_on, expects, NULL, "
        "'uncertain' FROM invocations WHERE role = 'qa' RETURNING 1"
    )
    await world.decide(await world.gate())
    await at.work()

    summary = await world.summary()
    assert summary is not None
    usage = summary["usage"]
    assert usage["calls_not_known"] == 1
    assert usage["by_role"]["verifier"] == {
        "calls": 3,
        "input_tokens": 300,
        "output_tokens": 60,
        "cache_read_tokens": 15,
        "cache_write_tokens": 0,
        "provider_cost_usd": "0.03",
        "estimated_cost_usd": usage["by_role"]["verifier"]["estimated_cost_usd"],
        "calls_with_no_use_reported": 0,
        "estimated_by_table": usage["by_role"]["verifier"]["estimated_by_table"],
    }
    # 3C-S3-1.6: frozen by the table that made them, one table here, and they are the sum.
    [by_table] = usage["by_role"]["verifier"]["estimated_by_table"]
    assert by_table["calls"] == 3 and by_table["price_table"] != "unknown"
    assert by_table["usd"] == usage["by_role"]["verifier"]["estimated_cost_usd"]
    assert usage["by_role"]["verifier"]["estimated_cost_usd"] != "unknown"
    assert usage["by_role"]["analyst"]["calls"] == 2
    # 3B-S4-1.12: the call that was in flight reports afterwards. The summary keeps what
    # was known when the feature completed; what is known now is read live.
    [late] = await world.column("SELECT invocation_id FROM invocations WHERE state = 'uncertain'")
    # 3C-1.9: the live account is read from the calls themselves, and has the late report
    # too, beside a summary that does not change.
    before = await live_usage(world.database, PROJECT, "F1")
    assert before["calls_whose_end_is_not_known"] == 1
    await at.invocations.record(late, metered(NOTHING_FOUND, cost=0.02))  # type: ignore[arg-type]
    live = await live_usage(world.database, PROJECT, "F1")
    assert live["calls_whose_end_is_not_known"] == 0 and live["calls"] == before["calls"] + 1
    assert Decimal(live["charged_by_the_provider"]["usd"]) == Decimal(
        before["charged_by_the_provider"]["usd"]
    ) + Decimal("0.02")
    assert live["by_role"]["qa"]["calls"] == 2
    assert live["calls_with_no_use_reported"] == 1  # the Sentinel's, which said nothing
    # PO-8: each role's own spend, the late report in the role that made it.
    assert Decimal(live["by_role"]["qa"]["charged_by_the_provider"]["usd"]) == Decimal("0.03")
    assert live["by_role"]["sentinel"]["charged_by_the_provider"]["usd"] == "unknown"
    assert live["by_role"]["verifier"]["input_tokens"] == 300
    assert (await live_usage(world.database, PROJECT))["calls"] == live["calls"]  # one feature
    # 3C-S3-2.4: what `relay costs F1 --summary` shows of it, the same in text and JSON:
    # estimates by table, no sum without one, and the frozen counters.
    live, stored = await beside_its_summary(world.database, PROJECT, "F1")
    assert stored is not None and stored["usage"] == usage
    frozen = frozen_account(stored)
    assert "estimated_cost_usd" not in frozen["by_role"]["verifier"]
    assert frozen["by_role"]["verifier"]["estimated_by_relay"] == [by_table]
    assert frozen["by_role"]["verifier"]["calls_with_no_estimate"] == 0
    assert frozen["by_role"]["verifier"]["cache_read_tokens"] == 15  # the frozen counter
    assert frozen["by_role"]["sentinel"]["estimated_by_relay"] == []
    assert frozen["by_role"]["sentinel"]["calls_with_no_estimate"] == 1
    assert frozen["calls_not_known_then"] == 1
    assert f"price table {by_table['price_table']}): {by_table['usd']} USD over 3" in summary_text(
        stored
    )
    now = await world.features.usage_of(PROJECT, "F1")
    assert (await world.summary()) == summary
    assert now["calls_not_known"] == 0
    assert (now["by_role"]["qa"]["calls"], now["by_role"]["qa"]["provider_cost_usd"]) == (2, "0.03")
    assert usage["by_role"]["qa"]["calls"] == 1
    assert usage["by_role"]["sentinel"] == {
        "calls": 1,
        "input_tokens": "unknown",
        "output_tokens": "unknown",
        "cache_read_tokens": "unknown",
        "cache_write_tokens": "unknown",
        "provider_cost_usd": "unknown",
        "estimated_cost_usd": "unknown",
        "calls_with_no_use_reported": 1,
        "estimated_by_table": [],
    }
