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
    assert f'href="/gate/{gate}"' in text and "green run" in text and "on the trunk as" in text
    assert "S2" in text and "Greeting" in text
    async with world.database.connection() as connection:
        facts = await reads.roadmap(connection, PROJECT)
    [feature] = facts["features"]
    assert feature["holds_the_place"] == "S1" and feature["stopped_by"] is None
    assert feature["approver"]["who"] == "the autonomy policy"
    [behaviour] = feature["stories"][0]["behaviours"]
    evidence = behaviour["evidence"]
    assert evidence["red_execution"] and evidence["green_execution"] and evidence["candidate"]
    assert evidence["integrated_revision"] == evidence["candidate"]
    assert {each["role"] for each in evidence["review"]["reviewed"]} == {"qa", "sentinel"}
    # The gate's own page: what it showed, frozen, and whose it is. Of this project only.
    async with local(world.database) as browser:
        shown = await browser.get(f"/gate/{gate}")
        assert (await browser.get("/gate/not-a-gate")).status_code == 404
    async with local(world.database, "another") as elsewhere:
        assert (await elsewhere.get(f"/gate/{gate}")).status_code == 404
    assert shown.status_code == 200 and "B1 shows 120 for 100" in shown.text
    assert (
        "waiting for you" in shown.text and f"relay show {gate} --project {PROJECT}" in shown.text
    )
    # The same account of whose it is as the roadmap gives (S7-S1-2.4).
    assert "it was open before the policy was set" in shown.text
    # Decided by a person, the page says by whom and when, from the ledger.
    await world.decide(gate)
    async with world.database.connection() as connection:
        decided = await reads.gate(connection, PROJECT, str(gate))
    assert decided is not None and decided["decided_at"] is not None
    assert decided["whose"].startswith("decided by ") and decided["outcome"] == "approved"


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
    await note(world, "unheard.of", gate_id="g-0", count=1)  # no family Relay names
    await note(
        world, "gate.told", said=MARKER, text=MARKER, reason=MARKER, envelope={"x": MARKER},
        provider_session=MARKER, stdout=MARKER, by="product-owner", gate_id="g-1", count=3,
    )  # fmt: skip

    async with local(world.database) as browser:
        page = await browser.get("/ledger", params={"event": "gate.told"})
        other = await browser.get("/ledger", params={"event": "unheard.of"})
    async with world.database.connection() as connection:
        events, _ = await reads.ledger_after(connection, PROJECT, reads.Filters("gate.told"), 0)
        unknown, _ = await reads.ledger_after(connection, PROJECT, reads.Filters("unheard.of"), 0)
    # An event of no family Relay names shows nothing of what it carries (S7-S1-1.5).
    assert unknown[0]["details"] == {} and "details not shown" in other.text
    assert "g-0" not in other.text and unknown[0]["actor"] == "not recorded"

    assert page.status_code == 200 and MARKER not in page.text
    assert MARKER not in json.dumps(events)
    [event] = events
    assert event["details"] == {"gate_id": "g-1"}  # a gate event's fields: no count
    assert reads.shown_of("exchange.replied", {"disposition": "CHALLENGE", "reply": MARKER}) == {
        "disposition": "CHALLENGE"
    }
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
    app = create(pool, PROJECT, serving, every=0.05)
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=3)
    )
    running = asyncio.create_task(server.serve(sockets=[listening]))
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}", serving
    finally:
        server.should_exit = True
        app.stopping.set()  # as `relay dashboard` does when it is told to stop
        await asyncio.wait_for(running, 10)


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
            StoryDraft("S7", "Greeting", "the shopper is greeted", {"AC1": "hello"}),
            StoryDraft("F1", "Thanks", "the shopper is thanked", {"AC1": "thanks"}),
            feature="F2",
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
    # A name is read as what its event is about: F2 has a story called F1, and that
    # story's event is F2's, not the feature F1's (S7-S1-1.2).
    await note(world, "story.checked", subject="F1")
    async with world.database.connection() as connection:
        [of_the_story] = (
            await reads.ledger_window(connection, PROJECT, reads.Filters("story.checked"))
        )["events"]
        of_f1 = await reads.ledger_window(
            connection, PROJECT, reads.Filters("story.checked", feature="F1")
        )
    assert of_the_story["concerns"] == {"story": "F1", "feature": "F2"}
    assert of_f1["events"] == []


async def test_the_dashboard_stops_though_a_page_is_still_following_the_ledger(
    world: StoryWorld,
) -> None:
    """S7-S1-1.10: the reader stays connected; the server ends its stream and goes."""
    await note(world, "test.matching")
    async with httpx.AsyncClient(timeout=20) as browser:
        async with served(world.database) as (address, _):
            reader = await browser.send(
                browser.build_request("GET", f"{address}/ledger/stream"), stream=True
            )
            assert reader.status_code == 200
        # Left: the server has stopped with the reader never having closed.
        await reader.aclose()


async def test_a_login_larger_than_a_token_could_be_is_not_read(world: StoryWorld) -> None:
    """S7-S1-1.9."""
    async with local(world.database, token=TOKEN) as browser:
        huge = await browser.post(
            "/login",
            content=b"token=" + b"x" * 100_000,
            headers={"origin": "http://127.0.0.1:8787"},
        )
        longest = await browser.post(
            "/login", data={"token": TOKEN}, headers={"origin": "http://127.0.0.1:8787"}
        )
    assert huge.status_code == 413 and longest.status_code == 303
    # The longest token there can be, of characters that are each two bytes (S7-S1-2.6).
    wide = "é" * 256
    async with local(world.database, token=wide) as browser:
        taken = await browser.post(
            "/login", data={"token": wide}, headers={"origin": "http://127.0.0.1:8787"}
        )
    assert taken.status_code == 303


@asynccontextmanager
async def behind_tls(backend: int, certificate: Path, key: Path) -> AsyncIterator[int]:
    """A proxy that terminates TLS and passes each request on in plaintext, saying it
    came over https: what a published dashboard sits behind."""
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)

    async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError, asyncio.CancelledError:
            pass
        finally:
            writer.close()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        first, _, rest = head.partition(b"\r\n")
        kept = [
            line
            for line in rest.split(b"\r\n")
            if line and not line.lower().startswith((b"x-forwarded-", b"forwarded", b"connection"))
        ]
        onward = b"\r\n".join(
            [first, *kept, b"X-Forwarded-Proto: https", b"Connection: close", b"", b""]
        )
        to_reader, to_writer = await asyncio.open_connection("127.0.0.1", backend)
        to_writer.write(onward)
        await asyncio.gather(pipe(reader, to_writer), pipe(to_reader, writer))

    proxy = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
    try:
        yield proxy.sockets[0].getsockname()[1]
    finally:
        proxy.close()


async def test_a_published_dashboard_is_used_through_its_tls_proxy_and_not_around_it(
    world: StoryWorld, tmp_path: Path
) -> None:
    """S7-2.2, S7-S1-1.8: login, the cookie, a page and the stream through TLS; and a
    plaintext request straight to the backend, with the right Host and the cookie,
    refused."""
    certificate, key = tmp_path / "proxy.pem", tmp_path / "proxy.key"
    made = await asyncio.create_subprocess_exec(
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-keyout", str(key), "-out", str(certificate), "-subj", "/CN=localhost",
        "-addext", "subjectAltName=DNS:localhost",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    assert await made.wait() == 0
    await note(world, "test.matching")
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    backend = listening.getsockname()[1]
    async with behind_tls(backend, certificate, key) as public:
        origin = f"https://localhost:{public}"
        serving = access.settle(
            bind=None, port=backend, public_origin=origin, token=TOKEN, require_token=False
        )
        app = create(world.database, PROJECT, serving, every=0.05)
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=3
            )
        )
        running = asyncio.create_task(server.serve(sockets=[listening]))
        while not server.started:
            await asyncio.sleep(0.01)
        try:
            import ssl

            trusting = ssl.create_default_context(cafile=str(certificate))
            async with httpx.AsyncClient(verify=trusting, timeout=20) as browser:
                assert (await browser.get(f"{origin}/ledger")).status_code == 401
                taken = await browser.post(
                    f"{origin}/login", data={"token": TOKEN}, headers={"origin": origin}
                )
                assert taken.status_code == 303 and "Secure" in taken.headers["set-cookie"]
                page = await browser.get(f"{origin}/ledger")
                assert page.status_code == 200 and "test.matching" in page.text
                async with browser.stream("GET", f"{origin}/ledger/stream") as reader:
                    assert reader.status_code == 200 and await following(reader, until=1)
            # Around the proxy: plaintext, to the backend, saying everything right.
            session = {"cookie": f"{access.COOKIE}={serving.session}"}
            async with httpx.AsyncClient(timeout=20) as direct:
                straight = await direct.get(
                    f"http://127.0.0.1:{backend}/ledger",
                    headers={"host": f"localhost:{public}", **session},
                )
                lying = await direct.get(
                    f"http://127.0.0.1:{backend}/ledger",
                    headers={"host": "elsewhere", "x-forwarded-proto": "https", **session},
                )
            assert straight.status_code == 403 and "https" in straight.text
            assert lying.status_code == 421
        finally:
            server.should_exit = True
            app.stopping.set()
            await asyncio.wait_for(running, 10)


async def test_what_stops_a_story_is_found_under_the_story_and_relays_own_acts_are_relays(
    world: StoryWorld,
) -> None:
    """S7-S1-2.1, S7-S1-2.2: a budget used up is the story's, and Relay's act; a policy's
    limit is Relay's act and not the person's who set the policy; a review is its
    reviewer's."""
    from relay.application import budgets
    from relay.application.budgets import Limits
    from relay.application.closure import lock_gate
    from tests.integration.story_world import GREETS, STANDARD_RATE

    await world.decide(await world.roadmap(STANDARD_RATE, GREETS))
    await on(world, "a-1", stories=1)
    await world.deliver("B1")
    await world.seal()
    await world.assess("B1 shows 120 for 100", verdict="met")  # the policy's one story
    async with world.database.connection() as connection, connection.transaction():
        await lock_gate(connection, PROJECT, exclusive=True)
        await budgets.set_limits(connection, PROJECT, "story", "S2", Limits(0), "product-owner")

    async def of(**narrowed: Any) -> list[dict[str, Any]]:
        async with world.database.connection() as connection:
            window = await reads.ledger_window(connection, PROJECT, reads.Filters(**narrowed))
        events: list[dict[str, Any]] = window["events"]
        return events

    [stopped] = [each for each in await of(story="S2") if each["event"] == "budget.exhausted"]
    assert stopped["actor"] == "relay" and stopped["concerns"]["feature"] == "F1"
    assert "budget.exhausted" not in [each["event"] for each in await of(story="S1")]
    [limit] = await of(event="autonomy.limit_reached")
    assert limit["actor"] == "relay" and limit["concerns"]["feature"] == "F1"
    by_qa = await of(event="review.submitted", role="qa")
    assert by_qa and {each["actor"] for each in by_qa} == {"qa"}
