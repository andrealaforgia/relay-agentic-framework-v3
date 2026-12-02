"""Relay as separate operating-system processes: a control plane and a worker for each
role, with nothing in common but the database, Redis and the filesystem. A feature is
delivered between them, and part-way through the control plane loses its hold on the
installation and is replaced while it is still alive. The provider is a stand-in that
acts each role; everything else is real."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

from relay.application.boundaries import Boundaries
from relay.application.leadership import lock_key
from relay.application.stories import Stories
from relay.domain.story import HumanAction
from relay.providers.boundary_suite import Observation, SuiteResult, runtime_now
from relay.providers.confinement import boundary_digest, confinement_for
from relay.runtime import DEFAULT_BUDGET_USD, ROLES, configure, wake
from tests.integration.completion_world import CompletionWorld
from tests.integration.conftest import DATABASE_URL, REDIS_URL
from tests.integration.fixtures import PRODUCT_OWNER, VAT_APPLIES_STANDARD_RATE
from tests.integration.test_roadmap_task import S1, proposing
from tests.integration.test_workers_deliver import AGENTS, ASSESSED, B1, DEMONSTRATED, VOUCHED
from tests.integration.trunk_world import PROJECT

ACTING = Path(__file__).resolve().parent.parent / "fixtures" / "claude" / "acting_claude.py"
STATED = "none: stated by the test of the processes"
NOTHING_FOUND = {
    "outcome": "delivered",
    "assumptions": [],
    "delivered": {"findings": [], "carried": []},
}
SCRIPT = {
    "You propose the roadmap": [proposing(S1)],
    "You are asked to assess": [ASSESSED],
    "You decide how a user story is shown": [B1, DEMONSTRATED],
    "You are asked to vouch": [VOUCHED],
    "You are the Builder": [
        {
            "__files__": {"vat.py": VAT_APPLIES_STANDARD_RATE},
            "reply": {
                "outcome": "delivered",
                "assumptions": [],
                "delivered": {"note": "applied the standard rate"},
            },
        }
    ],
    "for the tests and the design of the tests": [NOTHING_FOUND],
    "for security": [NOTHING_FOUND],
}


class Running:
    """The processes of one installation, as an operator would have started them."""

    def __init__(
        self, world: CompletionWorld, namespace: str, tmp_path: Path, broker: redis.Redis
    ) -> None:
        self.world, self.tmp, self.broker = world, tmp_path, broker
        self.environment = {
            **os.environ,
            "RELAY_DATABASE_URL": DATABASE_URL,
            "RELAY_REDIS_URL": REDIS_URL,
            "RELAY_DATABASE_SCHEMA": namespace,
        }
        self.started: list[subprocess.Popen[bytes]] = []
        self.stories = Stories(world.database)
        self.requests = 0
        self.installation = ""
        self.cli = tmp_path

    def start(self, *command: str) -> subprocess.Popen[bytes]:
        log = open(self.tmp / f"{'-'.join(command)}-{len(self.started)}.log", "wb")  # noqa: SIM115
        process = subprocess.Popen(
            [sys.executable, "-m", "relay.cli.main", *command],
            env=self.environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        self.started.append(process)
        return process

    def said(self, process: subprocess.Popen[bytes]) -> str:
        at = self.started.index(process)
        [log] = list(self.tmp.glob(f"*-{at}.log"))
        return log.read_text()

    async def until(self, what: str, sql: str, wanted: object, within: float = 240.0) -> None:
        async with asyncio.timeout(within):
            while await self.world.column(sql) != [wanted]:
                for process in self.started[1:6]:
                    assert process.poll() is None, self.said(process)
                await asyncio.sleep(0.3)

    async def decide(self, gate: Any, action: str = "approve") -> None:
        """A person's decision, made by a command: it commits, wakes the control plane,
        and is gone."""
        self.requests += 1
        await self.stories.decide(
            HumanAction(PRODUCT_OWNER, f"process-test-{self.requests}", str(gate), action, {})
        )
        await wake(self.world.database, self.installation, PROJECT)

    def stop_all(self) -> None:
        for process in self.started:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in self.started:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.fixture
async def running(
    database: AsyncConnectionPool,
    broker: redis.Redis,
    namespace: str,
    tmp_path: Path,
    runner_image: str,
) -> AsyncIterator[Running]:
    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    cli = tmp_path / "cli" / "claude"
    cli.parent.mkdir()
    shutil.copy(ACTING, cli)
    (cli.parent / "script.json").write_text(json.dumps(SCRIPT))
    agents = tmp_path / "definitions"
    agents.mkdir()
    for name in AGENTS:
        (agents / f"{name}.md").write_text(f"---\nname: {name}\n---\nDo the work.\n")
    workspaces = tmp_path.resolve() / "workspaces"
    await configure(
        database,
        workspaces=str(workspaces),
        mirrors=str(world.mirrors),
        image=runner_image,
        definitions=[str(agents)],
        cli=str(cli),
        profiles={"default": {"model": "claude-haiku-5-5", "timeout": 120}},
    )
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE installation SET policy = jsonb_build_object('statement', %s::text)", (STATED,)
        )
        row = await (
            await connection.execute("SELECT installation_id::text AS id FROM installation")
        ).fetchone()
    assert row is not None
    # As `relay doctor --boundary` will: the bounds of each role, seen to hold on this
    # runtime. Here they are taken as seen; the suite itself is 3b's.
    runtime = runtime_now(STATED, str(cli))
    for role in ROLES:
        withheld = [world.mirrors] if role == "builder" else []
        bounds = confinement_for(role, workspaces / "run" / "tree", withheld=withheld)
        await Boundaries(database).record(
            SuiteResult(
                role,
                boundary_digest(bounds, runtime),
                runtime,
                (Observation("taken as seen by the test of the processes", True, ""),),
                None,
            )
        )
    running = Running(world, namespace, tmp_path, broker)
    running.cli = cli.parent
    running.installation = row["id"]
    yield running
    running.stop_all()
    keys = [key async for key in broker.scan_iter(f"{row['id']}:*")]
    if keys:
        await broker.delete(*keys)


@pytest.mark.timeout(900)
async def test_a_feature_is_delivered_between_processes_and_through_a_change_of_control_plane(
    running: Running,
) -> None:
    """3C-1.1, 3C-1.2: the Builder's worker has no oracle and publishes nothing. The
    control plane does both. And a control plane whose lock connection is cut, alive, is
    replaced: the second one finishes the feature, and the first stops by itself."""
    world = running.world
    # A timer far longer than the test: every step that needs the control plane is
    # taken up because it was woken, by a worker or by a person's command.
    key = lock_key(running.installation)
    first = running.start("up", "--every", "600")
    for role in ROLES:
        running.start("worker", "start", "--role", role)
    await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await wake(world.database, running.installation, PROJECT)

    await running.until(
        "the roadmap is put to the person", "SELECT count(*) FROM gates WHERE state = 'open'", 1
    )
    [roadmap] = await world.stories.inbox(PROJECT)
    assert roadmap.kind == "roadmap"
    await running.decide(roadmap.gate_id)
    # The first control plane loses its hold: the connection its lock is on is ended
    # under it, as a network fault would. The process is alive and its pool works.
    await running.until("a term is open", "SELECT term FROM installation", 1)
    # Exactly that connection: the one holding this installation's lock, in this
    # database. Another holder of an advisory lock beside it is left alone.
    bystander = await world.database.getconn()
    await bystander.execute("SELECT pg_advisory_lock(%s, 1)", (key ^ 1,))
    await bystander.commit()
    holder = (
        "FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
        "WHERE d.datname = current_database() AND l.locktype = 'advisory' AND l.granted "
        f"AND l.objsubid = 2 AND l.classid = {key} AND l.objid = 1"
    )
    assert await world.column(f"SELECT count(*) {holder}") == [1]
    await world.column(f"SELECT pg_terminate_backend(l.pid) {holder}")
    second = running.start("up", "--every", "600")

    await running.until("a new term is open", "SELECT term FROM installation", 2)
    await running.until(
        "the story is put to the person",
        "SELECT count(*) FROM gates WHERE state = 'open' AND kind = 'story'",
        1,
    )
    [story] = await world.stories.inbox(PROJECT)
    await running.decide(story.gate_id)
    await running.until(
        "the feature is completed",
        "SELECT state FROM features WHERE feature_id = 'F1'",
        "completed",
    )

    on_trunk = world.git("show", f"{world.trunk()}:vat.py", at=world.remote)
    assert on_trunk == VAT_APPLIES_STANDARD_RATE.strip()
    # The first control plane stopped by itself, saying why; the second is still serving.
    assert first.wait(timeout=30) == 0, running.said(first)
    assert "This control plane stops" in running.said(first)
    assert second.poll() is None
    # One attempt was published and one green took effect, for one call of the Builder.
    assert await world.column("SELECT count(*) FROM invocations WHERE role = 'builder'") == [1]
    assert await world.column(
        "SELECT count(*) FROM events WHERE event_type = 'behaviour.green_verified'"
    ) == [1]
    # Every effect that is the control plane's was carried out under a term: by a
    # control plane, and by no worker's own pass.
    assert await world.column(
        "SELECT count(*) FROM invocation_effects WHERE name IN ('publish', 'green')"
    ) == [2]
    assert await world.column(
        "SELECT count(*) FROM invocation_effects WHERE name IN ('publish', 'green') "
        "AND term IS NULL"
    ) == [0]
    # The bystander's connection was not touched.
    await bystander.execute("SELECT pg_advisory_unlock(%s, 1)", (key ^ 1,))
    await bystander.commit()
    await world.database.putconn(bystander)
    # 3C-S1A-1.9: every run was launched with a cap on what it may cost, the default
    # here, since the settings of this installation say none.
    launched = [
        json.loads(line) for line in (running.cli / "launched.jsonl").read_text().splitlines()
    ]
    runs = [each for each in launched if "--session-id" in each]
    assert [len(runs)] == await world.column("SELECT count(*) FROM invocations")
    assert all(each[each.index("--max-budget-usd") + 1] == str(DEFAULT_BUDGET_USD) for each in runs)
    # And commands travelled on streams named under the installation.
    streams = [
        key async for key in running.broker.scan_iter(f"{running.installation}:*", _type="stream")
    ]
    assert streams != []


@pytest.mark.timeout(600)
async def test_a_worker_process_tails_its_own_call_when_the_tail_is_on(running: Running) -> None:
    """Slice 8, S8-S2-2.4: through `relay worker start`, as a process of its own. The
    tail is on before the worker starts; the control plane marks the broker; and what the
    Analyst's call did is in the tail, from its launch to its end, once."""
    from relay.application import tail
    from relay.application.stories import set_logs
    from relay.domain.story import HumanAction

    world = running.world
    receipt = await set_logs(
        world.database,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER, "logs-on", "logs", "logs_on",
            {"level": "activity", "minutes": "30", "as_shown": "0"},
        ),
    )  # fmt: skip
    assert receipt.disposition == "effective"
    running.start("up", "--every", "600")
    running.start("worker", "start", "--role", "analyst")
    await world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await wake(world.database, running.installation, PROJECT)
    await running.until(
        "the roadmap is put to the person", "SELECT count(*) FROM gates WHERE state = 'open'", 1
    )

    async def kinds() -> list[str]:
        found = await tail.read(world.database, running.broker, running.installation, PROJECT)
        assert found["state"] == "on", found
        return [each["kind"] for each in found["lines"] if each["role"] == "analyst"]

    for _ in range(200):
        if "call.ended" in await kinds():
            break
        await asyncio.sleep(0.1)
    said = await kinds()
    assert said.count("call.launched") == 1 and said.count("call.ended") == 1, said
    assert said.index("call.launched") < said.index("call.ended")
    assert await world.column("SELECT count(*) FROM invocations WHERE role = 'analyst'") == [1]
