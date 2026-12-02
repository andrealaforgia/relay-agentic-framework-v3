"""Slice 7, step 1: the dashboard's server, roadmap and ledger, through its real
application over a real database: in process for pages, and over a real socket for the
stream."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from psycopg_pool import AsyncConnectionPool

from relay.dashboard import access, reads
from relay.dashboard.app import POLICY, create
from relay.persistence.ledger import append_event
from tests.integration.story_world import StoryWorld, at_the_story_gate
from tests.integration.test_autonomy import on
from tests.integration.trunk_world import PROJECT

TOKEN = "a-token-nobody-could-guess-0123456789"
MARKER = "MARKER-that-must-not-be-published"


@pytest.fixture
async def world(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> StoryWorld:
    world = StoryWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return world


def local(pool: Any, project: str = PROJECT, **how: Any) -> httpx.AsyncClient:
    """A browser on the machine, at the address a local dashboard is served at."""
    serving = access.settle(
        bind=None, port=8787, public_origin=None, token=how.get("token"),
        require_token=bool(how.get("token")),
    )  # fmt: skip
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(create(pool, project, serving), client=("127.0.0.1", 50000)),
        base_url="http://127.0.0.1:8787",
    )


async def note(world: StoryWorld, event: str, subject: str | None = "S1", **payload: Any) -> None:
    async with world.database.connection() as connection, connection.transaction():
        await append_event(connection, PROJECT, event, subject_id=subject, payload=payload)


async def test_the_roadmap_shows_every_feature_with_what_holds_stops_and_approves_it(
    world: StoryWorld,
) -> None:
    """S7-1.6, S7-2.5: a policy set while a gate is open is in force, and that gate is
    still the person's."""
    gate, _ = await at_the_story_gate(world)
    await on(world, "a-1", stories=3)
    async with world.database.connection() as connection:
        await connection.execute(
            "UPDATE features SET problem = %s", ("prices need VAT <script>alert(1)</script>",)
        )

    async with local(world.database) as browser:
        page = await browser.get("/")

    assert page.status_code == 200 and page.headers["content-security-policy"] == POLICY
    assert page.headers["cache-control"] == "no-store"
    text = page.text
    # Shown, and never run.
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text and "<script>alert" not in text
    assert "held by S1" in text and "100 net is shown as 120" in text
    assert "the autonomy policy: revision 1 approves up to 3 more" in text
    assert "waiting for you: it was open before the policy was set" in text
    assert f"relay show {gate} --project {PROJECT}" in text
    assert "S2" in text and "Greeting" in text
    async with world.database.connection() as connection:
        facts = await reads.roadmap(connection, PROJECT)
    [feature] = facts["features"]
    assert feature["holds_the_place"] == "S1" and feature["stopped_by"] is None
    assert feature["approver"]["who"] == "the autonomy policy"
    [behaviour] = feature["stories"][0]["behaviours"]
    assert behaviour["evidence"]["red_execution"] and behaviour["evidence"]["candidate"]


async def test_a_dashboard_is_of_its_own_project_and_shows_nothing_of_another(
    world: StoryWorld,
) -> None:
    """S7-1.2."""
    await at_the_story_gate(world)
    async with world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository) VALUES ('another', 'file:///nowhere')"
        )

    async with local(world.database, "another") as browser:
        roadmap, ledger = await browser.get("/"), await browser.get("/ledger")

    assert "No feature has been started" in roadmap.text
    for page in (roadmap, ledger):
        assert "S1" not in page.text and "Standard rate" not in page.text
    async with world.database.connection() as connection:
        window = await reads.ledger_window(connection, "another", reads.Filters())
    assert window == {"events": [], "older": None, "through": 0}


async def test_the_ledger_publishes_named_fields_and_nothing_else_an_event_carries(
    world: StoryWorld,
) -> None:
    """S7-1.3: in the page and in what the stream would send."""
    await note(
        world, "test.told", said=MARKER, text=MARKER, reason=MARKER, envelope={"x": MARKER},
        provider_session=MARKER, stdout=MARKER, by="product-owner", gate_id="g-1", count=3,
    )  # fmt: skip

    async with local(world.database) as browser:
        page = await browser.get("/ledger", params={"event": "test.told"})
    async with world.database.connection() as connection:
        events, _ = await reads.ledger_after(connection, PROJECT, reads.Filters("test.told"), 0)

    assert page.status_code == 200 and MARKER not in page.text
    assert MARKER not in json.dumps(events)
    [event] = events
    assert event["details"] == {"gate_id": "g-1", "count": 3}
    assert event["actor"] == "product-owner" and event["subject"] == "S1"
    assert "gate_id g-1" in page.text and "product-owner" in page.text


async def test_every_matching_event_is_in_the_window_its_history_or_the_stream_and_once(
    world: StoryWorld,
) -> None:
    """S7-3.1, S7-2.4: 201 matching events before the page, others between them."""
    for number in range(201):
        await note(world, "test.matching", number=number)
        if number % 3 == 0:
            await note(world, "test.other")
    filters = reads.Filters(event="test.matching")

    async with world.database.connection() as connection:
        window = await reads.ledger_window(connection, PROJECT, filters)
        older = await reads.ledger_window(connection, PROJECT, filters, before=window["older"])
    await note(world, "test.other")
    await note(world, "test.matching", number=201)  # committed during the handoff
    async with world.database.connection() as connection:
        late, cursor = await reads.ledger_after(connection, PROJECT, filters, window["through"])
        again, same = await reads.ledger_after(connection, PROJECT, filters, cursor)

    shown = [each["sequence"] for each in older["events"] + window["events"] + late]
    assert len(window["events"]) == 200 and len(older["events"]) == 1 and len(late) == 1
    assert older["older"] is None
    assert shown == sorted(set(shown)) and len(shown) == 202
    assert (again, same) == ([], cursor)
    async with local(world.database) as browser:
        page = await browser.get("/ledger", params={"event": "test.matching"})
        history = await browser.get(
            "/ledger", params={"event": "test.matching", "before": window["older"]}
        )
    assert page.text.count('<tr data-sequence="') == 200 and "Older events" in page.text
    assert 'data-stream="/ledger/stream?event=test.matching&amp;after=' in page.text
    # History does not grow: it is not followed.
    assert history.text.count('<tr data-sequence="') == 1 and "data-stream" not in history.text


@asynccontextmanager
async def served(pool: Any, **how: Any) -> AsyncIterator[tuple[str, access.Access]]:
    """The dashboard on a real socket of this machine."""
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    port = listening.getsockname()[1]
    serving = access.settle(
        bind=None, port=port, public_origin=None, token=how.get("token"),
        require_token=bool(how.get("token")),
    )  # fmt: skip
    server = uvicorn.Server(
        uvicorn.Config(
            create(pool, PROJECT, serving, every=0.05), log_level="warning", proxy_headers=False
        )
    )
    running = asyncio.create_task(server.serve(sockets=[listening]))
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}", serving
    finally:
        server.should_exit = True
        await running


async def following(reader: httpx.Response, until: int) -> list[tuple[int, dict[str, Any]]]:
    """The events a stream sends, as a browser would have them, until one sequence."""
    seen: list[tuple[int, dict[str, Any]]] = []
    identity = 0
    async for line in reader.aiter_lines():
        if line.startswith("id: "):
            identity = int(line[4:])
        elif line.startswith("data: "):
            seen.append((identity, json.loads(line[6:])))
            if identity >= until:
                break
    return seen


async def test_the_stream_resumes_where_a_browser_says_it_had_got_to(
    world: StoryWorld,
) -> None:
    """S7-1.5: cut and resumed with Last-Event-ID, nothing is repeated and nothing missed;
    the filter holds across the resume."""
    await note(world, "test.matching", number=1)
    async with world.database.connection() as connection:
        through = (await reads.ledger_window(connection, PROJECT, reads.Filters()))["through"]
    await note(world, "test.matching", number=2)  # between the page and the stream
    await note(world, "test.other")
    await note(world, "test.matching", number=3)
    asked = {"event": "test.matching", "after": str(through)}

    async with served(world.database) as (address, _), httpx.AsyncClient(timeout=20) as browser:
        async with browser.stream("GET", f"{address}/ledger/stream", params=asked) as reader:
            assert reader.headers["content-type"].startswith("text/event-stream")
            assert reader.headers["content-security-policy"] == POLICY
            first = await following(reader, until=through + 1)
        await note(world, "test.other")
        await note(world, "test.matching", number=4)
        last = first[-1][0]
        async with browser.stream(
            "GET", f"{address}/ledger/stream", params=asked, headers={"Last-Event-ID": str(last)}
        ) as reader:
            rest = await following(reader, until=last + 4)

    assert [each["event"] for _, each in first + rest] == ["test.matching"] * 3
    sequences = [identity for identity, _ in first + rest]
    assert sequences == sorted(set(sequences)) and sequences[0] == through + 1
    assert all(identity == each["sequence"] for identity, each in first + rest)


async def test_a_local_dashboard_that_asks_for_its_token_takes_it_by_its_form_alone(
    world: StoryWorld,
) -> None:
    """S7-3.3: login, then a page and the stream, on the local HTTP address."""
    await note(world, "test.matching")
    async with served(world.database, token=TOKEN) as (address, serving):
        async with httpx.AsyncClient(timeout=20) as browser:
            assert (await browser.get(f"{address}/ledger")).status_code == 401
            assert (await browser.get(f"{address}/ledger/stream")).status_code == 401
            asking = await browser.get(f"{address}/", headers={"accept": "text/html"})
            assert asking.status_code == 303 and asking.headers["location"] == "/login"
            assert (await browser.get(f"{address}/login")).status_code == 200
            assert (
                await browser.get(f"{address}/ledger", params={"token": TOKEN})
            ).status_code == 401
            for origin, offered in (("http://evil.example", TOKEN), (address, "wrong")):
                refused = await browser.post(
                    f"{address}/login", data={"token": offered}, headers={"origin": origin}
                )
                assert refused.status_code == 403 and "set-cookie" not in refused.headers
            taken = await browser.post(
                f"{address}/login", data={"token": TOKEN}, headers={"origin": address}
            )
            cookie = taken.headers["set-cookie"]
            assert taken.status_code == 303 and TOKEN not in cookie
            assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" not in cookie
            assert serving.session in cookie
            assert (await browser.get(f"{address}/ledger")).status_code == 200
            async with browser.stream("GET", f"{address}/ledger/stream") as reader:
                assert reader.status_code == 200
                assert await following(reader, until=1)
        async with httpx.AsyncClient(timeout=20) as script:
            bearer = {"authorization": f"Bearer {TOKEN}"}
            assert (await script.get(f"{address}/ledger", headers=bearer)).status_code == 200


async def test_a_request_that_did_not_come_the_way_the_dashboard_is_served_is_refused(
    world: StoryWorld,
) -> None:
    """S7-1.1, S7-2.2: at the application, before any page is read."""
    async with local(world.database) as browser:
        assert (await browser.get("/", headers={"x-forwarded-for": "10.0.0.9"})).status_code == 403
        assert (await browser.get("/", headers={"host": "evil.example"})).status_code == 421
        assert (await browser.post("/", data={})).status_code == 405
        assert (await browser.post("/login", data={"token": "x"})).status_code == 403
    published = access.settle(
        bind=None, port=8787, public_origin="https://relay.example", token=TOKEN,
        require_token=False, trusted_proxies=("10.0.0.2",),
    )  # fmt: skip
    proxied = {"host": "relay.example", "x-forwarded-proto": "https"}
    for peer, headers, expected in (
        ("10.0.0.9", {**proxied, "authorization": f"Bearer {TOKEN}"}, 403),  # not the proxy
        ("10.0.0.2", {**proxied, "x-forwarded-proto": "http"}, 403),
        ("10.0.0.2", proxied, 401),  # the proxy, and no token
        ("10.0.0.2", {**proxied, "authorization": f"Bearer {TOKEN}"}, 200),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                create(world.database, PROJECT, published), client=(peer, 50000)
            ),
            base_url="http://relay.example",
        ) as browser:
            assert (await browser.get("/ledger", headers=headers)).status_code == expected, peer
            if expected == 200:
                taken = await browser.post(
                    "/login",
                    data={"token": TOKEN},
                    headers={**proxied, "origin": "https://relay.example"},
                )
                assert "Secure" in taken.headers["set-cookie"]


async def test_two_features_are_both_shown_with_the_holder_the_stop_and_the_approver_apart(
    world: StoryWorld,
) -> None:
    """S7-1.6: one holds the project's place; the other has a policy in force and a
    budget that stops it. A policy is never a stop."""
    from relay.application import budgets
    from relay.application.budgets import Limits
    from relay.application.closure import lock_gate
    from relay.application.stories import StoryDraft, set_autonomy
    from relay.domain.story import HumanAction
    from tests.integration.fixtures import PRODUCT_OWNER
    from tests.integration.story_world import STANDARD_RATE

    await world.decide(await world.roadmap(STANDARD_RATE))
    await world.decide(
        await world.roadmap(
            StoryDraft("S7", "Greeting", "the shopper is greeted", {"AC1": "hello"}), feature="F2"
        )
    )
    await set_autonomy(
        world.database,
        PROJECT,
        HumanAction(
            PRODUCT_OWNER, "a-1", "F2", "autonomy_on",
            {"stories": "2", "hours": "none", "cost_usd": "none", "retries": "none",
             "findings": "none", "revision": "0"},
        ),
    )  # fmt: skip
    async with world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "feature", "F2", Limits(0), "product-owner")

    async with world.database.connection() as connection:
        first, second = (await reads.roadmap(connection, PROJECT))["features"]

    assert (first["feature"], first["holds_the_place"], first["stopped_by"]) == ("F1", "S1", None)
    assert first["approver"]["who"] == "you"
    assert (second["feature"], second["holds_the_place"]) == ("F2", None)
    assert "budget" in second["stopped_by"] and "autonomy" not in second["stopped_by"]
    assert second["approver"]["who"] == "the autonomy policy"
    async with local(world.database) as browser:
        text = (await browser.get("/")).text
    assert text.count("held by S1") == 1 and "not held by this feature" in text
