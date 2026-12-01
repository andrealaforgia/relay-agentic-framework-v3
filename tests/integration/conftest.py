"""Real PostgreSQL and Redis from compose.yaml. Each test gets its own schema and key prefix."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

from relay.persistence.database import migrate, open_pool

DATABASE_URL = os.environ.get(
    "RELAY_TEST_DATABASE_URL", "postgresql://relay:relay-dev-only@localhost:55432/relay"
)
REDIS_URL = os.environ.get("RELAY_TEST_REDIS_URL", "redis://localhost:56379/0")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "integration" in str(item.path):
            item.add_marker(pytest.mark.integration)


@pytest.fixture
def namespace() -> str:
    return f"t{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def database(namespace: str) -> AsyncIterator[AsyncConnectionPool]:
    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    async with open_pool(DATABASE_URL, schema=namespace) as pool:
        await migrate(pool)
        yield pool
    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        # A test that fails halfway through a choreography of held transactions leaves
        # a session holding locks, and dropping the schema would wait for it for ever.
        await connection.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE application_name = %s AND pid <> pg_backend_pid()",
            (f"relay:{namespace}",),
        )
        await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


@pytest.fixture
async def broker(namespace: str) -> AsyncIterator[redis.Redis]:
    client = redis.from_url(REDIS_URL, decode_responses=True)
    yield client
    keys = [key async for key in client.scan_iter(f"{namespace}:*")]
    if keys:
        await client.delete(*keys)
    await client.aclose()


@pytest.fixture(scope="session")
def runner_image() -> str:
    """A digest-pinned image for the oracle's container."""
    subprocess.run(["docker", "pull", "-q", "python:3.14-alpine"], check=True, capture_output=True)
    return subprocess.run(
        [
            "docker",
            "image",
            "inspect",
            "python:3.14-alpine",
            "--format",
            "{{index .RepoDigests 0}}",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
async def delivering_world(
    database: AsyncConnectionPool, tmp_path: Path, runner_image: str
) -> AsyncIterator[Any]:
    """A project whose every role is a worker's: see `test_workers_deliver`."""
    from tests.integration.completion_world import CompletionWorld
    from tests.integration.test_workers_deliver import Delivering

    world = CompletionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    delivering = Delivering(world, tmp_path)
    yield delivering
    await delivering.invocations.close()
    for session in delivering.sessions:
        await session.stop()


@pytest.fixture
async def building(
    database: AsyncConnectionPool, tmp_path: Path, runner_image: str
) -> AsyncIterator[Any]:
    """A behaviour with a verified red, waiting for its Builder: see `test_build_task`."""
    from tests.integration.decision_world import DecisionWorld
    from tests.integration.story_world import STANDARD_RATE
    from tests.integration.test_build_task import Building

    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    await world.decide(await world.roadmap(STANDARD_RATE))
    await world.awaiting_builder("B1")
    building = Building(world, tmp_path)
    yield building
    await building.invocations.close()
    for session in building.sessions:
        await session.stop()


@pytest.fixture
def as_installation() -> Iterator[str]:
    """A process that knows which installation it is, as every real one does: what it
    publishes and looks for in a repository is under that name."""
    from relay.git.checkout import name_attempts_under

    name_attempts_under("installation-a")
    yield "installation-a"
    name_attempts_under("")


@pytest.fixture
def shell(namespace: str, tmp_path: Path) -> dict[str, str]:
    """The environment of the person's shell."""
    return {
        **os.environ,
        "RELAY_DATABASE_URL": DATABASE_URL,
        "RELAY_REDIS_URL": REDIS_URL,
        "RELAY_DATABASE_SCHEMA": namespace,
        "RELAY_STATE_DIR": str(tmp_path / "state"),
    }


# Credentials that bill per call. A call made with any of them could cost more than the
# Product Owner's subscriptions, which no run of these tests may do (D-20).
BILLED_PER_CALL = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
)


def subscription_problem(
    providers: Any = ("claude", "codex"), environ: Any = os.environ
) -> str | None:
    """Why a run with these real providers could be billed beyond the subscriptions, or
    None. A credential billed per call set; a CLI not signed in, or signed in otherwise
    than to its subscription, by its own status command, which has to succeed. And since
    a subscription can be set to buy usage beyond its plan, which no CLI says, nothing is
    run until the person has confirmed that it is not (`RELAY_WITHIN_SUBSCRIPTIONS=1`):
    only then does reaching a plan's limit stop the run (S4-S4-3.2)."""
    billed = [name for name in BILLED_PER_CALL if environ.get(name)]
    if billed:
        return f"a credential billed per call is set: {', '.join(billed)}"
    if environ.get("RELAY_WITHIN_SUBSCRIPTIONS") != "1":
        return (
            "nobody has confirmed that the subscriptions buy no usage beyond their plans "
            "(extra usage on claude.ai, credits on ChatGPT): set RELAY_WITHIN_SUBSCRIPTIONS=1 "
            "once they are confirmed off"
        )
    import json as _json

    if "claude" in providers:
        try:
            claude = subprocess.run(
                ["claude", "auth", "status"], capture_output=True, text=True, timeout=30,
                check=False, env=dict(environ),
            )  # fmt: skip
            said = _json.loads(claude.stdout or "{}") if claude.returncode == 0 else {}
        except OSError, subprocess.TimeoutExpired, ValueError:
            said = {}
        if not (
            said.get("loggedIn") is True
            and said.get("authMethod") == "claude.ai"
            and said.get("apiProvider") == "firstParty"
        ):
            return "the Claude CLI is not signed in with a claude.ai subscription"
    if "codex" in providers:
        try:
            codex = subprocess.run(
                ["codex", "login", "status"], capture_output=True, text=True, timeout=30,
                check=False, env=dict(environ),
            )  # fmt: skip
        except OSError, subprocess.TimeoutExpired:
            return "the Codex CLI could not say how it is signed in"
        if codex.returncode != 0 or "Logged in using ChatGPT" not in codex.stdout + codex.stderr:
            return "the Codex CLI is not signed in with a ChatGPT plan"
    return None


@pytest.fixture(autouse=True)
def within_the_subscriptions(request: pytest.FixtureRequest) -> None:
    """Every test marked as calling real providers runs only within the subscriptions, or
    not at all, before anything is launched (D-20, S4-S4-3.1)."""
    stop_unless_within(request.node)


def stop_unless_within(node: Any, environ: Any = os.environ) -> None:
    """Skip the test before anything is launched if it calls real providers and could
    then be billed beyond the subscriptions."""
    marked = node.get_closest_marker("real")
    if marked is None:
        return
    if (problem := subscription_problem(marked.args, environ)) is not None:
        pytest.skip(f"would not stay within the subscriptions: {problem}")
