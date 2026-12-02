"""Scenario 13 of the specification, by name: given a worker is active, the Product Owner
may enable a live, redacted stream of authorised log output.

A worker's call is already running when the tail is turned on. The Product Owner turns it
on through the deciding command; sees ordinary words beside a mask through the
dashboard's authenticated stream while that same call goes on; changes its level; and
turns it off. The call then finishes, once, normally. A second project has no tail
throughout. No provider is called: the worker's provider is a stand-in that is held open.

The worker is a real `Worker` making its call through the code a worker process runs,
with its capture; it is in this process, and not a process of its own."""

from __future__ import annotations

import asyncio
import json
import socket
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import redis.asyncio as redis
import uvicorn

from relay.application import tail
from relay.application.leadership import installation_of
from relay.application.stories import set_logs
from relay.application.worker import Worker
from relay.application.workers import WorkerSession
from relay.cli import deciding
from relay.dashboard import access
from relay.dashboard.app import create
from relay.processes import capture_for
from relay.providers.claude import ProviderResult, Request
from relay.providers.stream import Said, ToolCall
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_review_task import replying
from tests.integration.test_roadmap_task import S1, proposing
from tests.integration.test_scenario_10 import plan, proposed
from tests.integration.test_workers_deliver import Delivering
from tests.integration.trunk_world import PROJECT

SECRET = "the-workers-own-secret-0123456789"
TOKEN = "a-token-nobody-could-guess-0123456789"


class Speaking:
    """An Analyst's provider that has launched, and says each thing when it is told to."""

    def __init__(self, reply: Any) -> None:
        self._reply = reply
        self.launched, self.finish = asyncio.Event(), asyncio.Event()
        self.to_say: asyncio.Queue[Any] = asyncio.Queue()
        self.launches = 0

    async def invoke(
        self,
        request: Request,
        *,
        on_start: Any = None,
        on_result: Any = None,
        on_event: Any = None,
        **_: Any,
    ) -> ProviderResult:
        self.launches += 1
        if on_start is not None:
            on_start(4242)
        self.launched.set()
        while not self.finish.is_set():
            try:
                event = await asyncio.wait_for(self.to_say.get(), 0.05)
            except TimeoutError:
                continue
            if on_event is not None:
                on_event(event)
        result = replying(self._reply)
        if on_result is not None:
            on_result(result)
        return result


async def until(holds: Any, what: str, patience: float = 20.0) -> None:
    """Wait for something to be observed, and not for a time to pass."""
    waited = 0.0
    while not holds():
        assert waited < patience, f"never observed: {what}"
        await asyncio.sleep(0.02)
        waited += 0.02


async def test_scenario_13_a_running_call_is_tailed_live_and_redacted_while_enabled(
    delivering_world: Delivering, broker: redis.Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    at = delivering_world
    pool = at.world.database
    async with pool.connection() as connection:
        installation = await installation_of(connection)
        row = await (await connection.execute("SELECT term FROM installation")).fetchone()
        await connection.execute(
            "INSERT INTO projects (project_id, repository) VALUES ('another', 'file:///nowhere')"
        )
    await broker.set(f"{installation}:control", str(int(row["term"]) if row else 0))

    # A worker, with its capture, as a worker process has it; and its call under way
    # before anyone has enabled anything.
    # Made as a worker process makes it: it finds for itself which values of its own
    # environment are secrets.
    monkeypatch.setenv("WORKER_SERVICE_TOKEN", SECRET)
    capture = capture_for(SimpleNamespace(pool=pool, installation=installation), broker, every=0.05)
    stop = asyncio.Event()
    capturing = asyncio.create_task(capture.run(stop))
    await at.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    provider = Speaking(proposing(S1))
    session = await WorkerSession.start(pool, "analyst")
    at.sessions.append(session)
    worker = Worker(
        session, at.world.claims, at.invocations, provider, at.by_role["analyst"],
        at.boundaries, at.runtime, then=at.world.features.reconcile, capture=capture,
    )  # fmt: skip
    serving = asyncio.create_task(worker.carry_out(await plan(at)))
    await provider.launched.wait()

    async def say(event: Any) -> None:
        await provider.to_say.put(event)
        # Until the worker has taken it and published whatever it made of it.
        await until(
            lambda: provider.to_say.empty() and capture._queue.empty() and capture.held == 0,
            "the event taken up",
        )

    await say(Said("said BEFORE-THE-TAIL"))

    # The dashboard, asking for its token, on a real socket.
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    port = listening.getsockname()[1]
    serving_as = access.settle(
        bind=None, port=port, public_origin=None, token=TOKEN, require_token=True
    )
    app = create(pool, PROJECT, serving_as, every=0.05, broker=broker)
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=3)
    )
    dashboard = asyncio.create_task(server.serve(sockets=[listening]))
    while not server.started:
        await asyncio.sleep(0.01)
    address = f"http://127.0.0.1:{port}"
    relay: Any = SimpleNamespace(
        pool=pool,
        installation=installation,
        streams=SimpleNamespace(client=broker),
        features=SimpleNamespace(logs=lambda project, action: set_logs(pool, project, action)),
    )

    def knows(revision: int | None, level: str | None = None) -> bool:
        view = capture._view(PROJECT)
        if revision is None:
            return view is None
        return view is not None and (view.revision, view.level) == (revision, level)

    async def decided(request: str, asked: str, revision: int | None, level: str | None) -> None:
        decision = await deciding.resolve(relay, PROJECT, "logs", "logs", asked)
        assert (await decision.carry_out(request)).disposition == "effective"
        await until(lambda: knows(revision, level), f"the worker learning of {asked}")

    seen: list[str] = []
    standings: list[dict[str, Any]] = []

    async def following(reader: httpx.Response) -> None:
        kind = ""
        async for line in reader.aiter_lines():
            if line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: ") and kind == "line":
                seen.append(json.loads(line[6:])["text"])
            elif line.startswith("data: ") and kind == "tail":
                standings.append(json.loads(line[6:]))

    def stands(state: str, revision: int | None = None, level: str | None = None) -> bool:
        if not standings or standings[-1]["state"] != state:
            return False
        session = standings[-1]["session"] or {}
        return revision is None or (session.get("revision"), session.get("level")) == (
            revision,
            level,
        )

    try:
        async with httpx.AsyncClient(timeout=60) as browser:
            # Without the token there is no tail to read.
            assert (await browser.get(f"{address}/logs/stream")).status_code == 401
            taken = await browser.post(
                f"{address}/login", data={"token": TOKEN}, headers={"origin": address}
            )
            assert taken.status_code == 303
            assert "The tail is off" in (await browser.get(f"{address}/logs")).text

            # One reader, open from before the tail is on until after it is off.
            async with browser.stream("GET", f"{address}/logs/stream") as reader:
                assert reader.status_code == 200
                reading = asyncio.create_task(following(reader))
                await until(lambda: stands("off"), "the reader told the tail is off")

                # The Product Owner enables it, at the text level, while the call goes on.
                await decided("on-text", "on|text|30", 1, "text")
                await until(lambda: stands("on", 1, "text"), "the reader told it is on at text")
                await say(Said(f"ordinary words beside {SECRET} in TEXT-INTERVAL"))
                await until(
                    lambda: any("TEXT-INTERVAL" in each for each in seen), "the line on the stream"
                )
                # A live, redacted line of the call that was already running.
                [words] = [each for each in seen if "TEXT-INTERVAL" in each]
                assert (
                    "ordinary words beside [redacted: a value of this worker's environment]"
                    in words
                )
                assert SECRET not in "\n".join(seen) and "BEFORE-THE-TAIL" not in "\n".join(seen)
                page = (await browser.get(f"{address}/logs")).text
                assert "at the text level, as session 1" in page and "TEXT-INTERVAL" in page
                assert SECRET not in page
                # The other project's call says something too, on the same worker and
                # while this tail is live at text: none of it is anywhere.
                elsewhere = capture.observer("another", "analyst", "w-other", "call-other")
                elsewhere(Said("OTHER-PROJECT-MARKER"))
                await until(
                    lambda: capture._queue.empty() and capture.held == 0, "the other's event passed"
                )
                assert [key async for key in broker.scan_iter(f"{installation}:logs:*")] == [
                    tail.stream_of(installation, PROJECT, 1)
                ]
                assert "OTHER-PROJECT" not in "\n".join(seen)
                assert "OTHER-PROJECT" not in str(
                    await broker.xrange(tail.stream_of(installation, PROJECT, 1))
                )

                # Its level changes under the same reader, who is told; and from then
                # what is written is not shown, and what happens is.
                before = len(seen)
                await decided("on-activity", "on|activity|30", 2, "activity")
                await until(
                    lambda: stands("on", 2, "activity"), "the reader told it is now at activity"
                )
                await say(Said("said in ACTIVITY-INTERVAL"))
                await say(ToolCall("t-1", "Read", {"file_path": "/etc/ACTIVITY-INPUT"}))
                await until(lambda: len(seen) >= before + 2, "the two activity lines")
                since = seen[before:]
                assert "model.said" in since[0] and "tool.called  tool=Read" in since[1]
                assert "ACTIVITY" not in "\n".join(since)

                # Turned off, with the call still running: the reader is told, and
                # nothing said after is anywhere.
                await decided("off", "off", None, None)
                await until(lambda: stands("off"), "the reader told the tail is off again")
                shown = len(seen)
                await say(Said("said AFTER-THE-TAIL"))
                await asyncio.sleep(0.5)  # nothing is expected: time for it to be wrong
                assert len(seen) == shown and "AFTER-THE-TAIL" not in "\n".join(seen)
                reading.cancel()
            after = await tail.read(pool, broker, installation, PROJECT)
            assert after["state"] == "off" and after["lines"] == []
            assert "The tail is off" in (await browser.get(f"{address}/logs")).text
        # The other project had no tail, and has nothing.
        other = await tail.read(pool, broker, installation, "another")
        assert other["state"] == "off" and other["session"] is None
        assert [key async for key in broker.scan_iter(f"{installation}:logs:*")] == []

        # The call goes on to its one normal end, as if nobody had looked.
        provider.finish.set()
        assert await asyncio.wait_for(serving, 30) == "applied"
        assert provider.launches == 1
        assert await proposed(at) == [S1["title"]]
        assert capture.failures == 0
        async with pool.connection() as connection:
            calls = await (
                await connection.execute("SELECT state FROM invocations ORDER BY started_at")
            ).fetchall()
            said = await (
                await connection.execute(
                    "SELECT event_type FROM events WHERE event_type LIKE 'logs.%' ORDER BY sequence"
                )
            ).fetchall()
        assert [each["state"] for each in calls] == ["applied"]
        assert [each["event_type"] for each in said] == [
            "logs.enabled",
            "logs.enabled",
            "logs.disabled",
        ]
    finally:
        provider.finish.set()
        stop.set()
        server.should_exit = True
        app.stopping.set()
        await asyncio.wait_for(asyncio.gather(capturing, dashboard, return_exceptions=True), 15)
