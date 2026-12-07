"""The dashboard's web application. It has one route that is not a GET, the login, which
changes a cookie and nothing of Relay's record (D-23). Every read is in a transaction
that can write nothing, and of the one project the dashboard was started for."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from starlette.types import ASGIApp, Receive, Scope, Send

from relay.application import tail
from relay.application.leadership import installation_of
from relay.dashboard import access as rules
from relay.dashboard import operations, reads, understanding
from relay.dashboard.access import Access

HERE = Path(__file__).parent

# Scripts and styles from the dashboard itself and nowhere else, and none inline: text
# that reaches a page is shown, and is never run.
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "content-security-policy": POLICY,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}
# How long the stream waits before it looks again, in seconds.
EVERY = 1.0
OPEN_TO_ALL = ("/login", "/static/style.css")
# The most lines the Logs page keeps on screen.
SHOWN = 2000
# A token, every byte of it percent-encoded, and its field's name.
LONGEST_FORM = 3 * rules.LONGEST_TOKEN + 64


class Guard:
    """Asks of every request, pages, script and stream alike, whether it came by a way
    this dashboard is served by and may read; and puts the same headers on every reply."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self._app, self._access = app, access
        # Set when the dashboard is told to stop: its streams end on it.
        self.stopping = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope)
        peer = request.client.host if request.client else None
        headers = {name.lower(): value for name, value in request.headers.items()}
        refused = rules.reached(self._access, peer, headers)
        reply: Response | None = None
        if refused is not None:
            reply = PlainTextResponse(f"relay dashboard: {refused.why}\n", refused.status)
        elif scope["path"] not in OPEN_TO_ALL and not rules.admitted(
            self._access, headers, request.cookies
        ):
            reply = (
                RedirectResponse("/login", 303)
                if "text/html" in headers.get("accept", "")
                else PlainTextResponse("relay dashboard: a token is required\n", 401)
            )

        async def with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                kept = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.decode().lower() not in HEADERS
                ]
                message["headers"] = kept + [
                    (name.encode(), value.encode()) for name, value in HEADERS.items()
                ]
            await send(message)

        await (reply or self._app)(scope, receive, with_headers)


def create(
    pool: Any, project_id: str, access: Access, *, every: float = EVERY, broker: Any = None
) -> Guard:
    """The dashboard of one project, over a pool it reads from, and the broker whose
    queues it observes, if it was given one."""
    stopping = asyncio.Event()
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    # Everything shown is text somebody else wrote: escaped where it is rendered, always.
    templates.env.autoescape = True
    templates.env.globals.update(project=project_id, asks_for_token=access.asks_for_token)

    @asynccontextmanager
    async def reading() -> AsyncIterator[Any]:
        async with pool.connection() as connection:
            await connection.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            try:
                yield connection
            finally:
                await connection.execute("ROLLBACK")

    def page(request: Request, name: str, **facts: Any) -> Response:
        return templates.TemplateResponse(request, name, facts)

    async def roadmap(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.roadmap(connection, project_id)
        return page(request, "roadmap.html", roadmap=facts)

    async def gate(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.gate(connection, project_id, request.path_params["gate"])
        if facts is None:
            return PlainTextResponse("relay dashboard: this project has no such gate\n", 404)
        return page(request, "gate.html", gate=facts)

    def missing(what: str) -> Response:
        return PlainTextResponse(f"relay dashboard: this project has no such {what}\n", 404)

    async def conversations(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.conversations(connection, project_id)
        return page(request, "conversations.html", said=facts)

    async def review(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.review(connection, project_id, request.path_params["exchange"])
        return missing("review") if facts is None else page(request, "review.html", review=facts)

    async def session(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.session(connection, project_id, request.path_params["conversation"])
        return missing("session") if facts is None else page(request, "session.html", session=facts)

    async def usage(request: Request) -> Response:
        async with reading() as connection:
            facts = await reads.usage(connection, project_id)
        return page(request, "usage.html", usage=facts)

    async def operating(request: Request) -> Response:
        async with reading() as connection:
            facts = await operations.record(connection, project_id)
        # After the record is read, and whatever becomes of it: Redis being away leaves
        # the page whole, with transport's health said to be unknown.
        queues = (
            await operations.transport(broker, facts["installation"], facts["term"], project_id)
            if broker is not None
            else {"known": False, "why": "this dashboard was given no Redis to ask", "streams": []}
        )
        if queues["known"]:
            async with reading() as connection:
                if await operations.term_now(connection) != facts["term"]:
                    queues = {
                        "known": False,
                        "why": "the control plane changed while Redis was being looked at: "
                        "what was seen may be of the Redis it used before",
                        "streams": [],
                    }
        return page(request, "operations.html", operating=facts, queues=queues)

    async def understood(request: Request, name: str, build: Any) -> Response:
        """A page of the Understanding section (I-9): one publication, chosen by the query,
        read in one transaction, masked whole before it is rendered (D-39)."""
        query = request.query_params
        component = query.get("component") or None
        names: tuple[str, ...] = ()
        try:
            async with reading() as connection:
                names = await understanding.sensitive_names(connection, project_id)
                chosen = await understanding.selected(
                    connection, project_id, query.get("version"), query.get("publication")
                )
                understanding.component_of(chosen, component)
                facts = await build(connection, chosen, component)
        except understanding.Missing as missing_what:
            text = understanding.mask(f"relay dashboard: {missing_what}\n", names)
            return PlainTextResponse(text, 404)
        # Links keep the publication this page resolved to, by its identity, whatever is
        # accepted by the time one is followed; and the component (I-9-B2.10).
        theory = chosen["theory"]
        selection = {
            name: value for name, value in
            (("publication", None if theory is None else str(theory["theory_id"])),
             ("component", component)) if value
        }  # fmt: skip
        # The selection is shown too, in the page and in its links: masked like the rest.
        return page(
            request, name, facts=understanding.mask(facts, names),
            chosen=understanding.mask(chosen, names),
            component=understanding.mask(component, names),
            keep=urlencode(understanding.mask(selection, names)),
        )  # fmt: skip

    async def understanding_overview(request: Request) -> Response:
        return await understood(
            request, "understanding.html",
            lambda c, chosen, component: understanding.overview(c, project_id, chosen, component),
        )  # fmt: skip

    async def understanding_claims(request: Request) -> Response:
        query = dict(request.query_params)
        return await understood(
            request, "understanding_claims.html",
            lambda c, chosen, component: understanding.claims_of(c, chosen, component, query),
        )  # fmt: skip

    async def understanding_claim(request: Request) -> Response:
        identity = request.path_params["claim"]
        return await understood(
            request, "understanding_claim.html",
            lambda c, chosen, component: understanding.claim(c, project_id, chosen, identity),
        )  # fmt: skip

    async def _now(value: Any) -> Any:
        return value

    async def understanding_behaviours(request: Request) -> Response:
        return await understood(
            request, "understanding_behaviours.html",
            lambda c, chosen, component: _now(understanding.behaviours_of(chosen, component)),
        )  # fmt: skip

    async def understanding_verification(request: Request) -> Response:
        return await understood(
            request, "understanding_verification.html",
            lambda c, chosen, component: _now(understanding.verification_of(chosen, component)),
        )  # fmt: skip

    async def understanding_questions(request: Request) -> Response:
        return await understood(
            request, "understanding_questions.html",
            lambda c, chosen, component: _now(
                understanding.questions_of(chosen, project_id, component)
            ),
        )  # fmt: skip

    async def understanding_runs(request: Request) -> Response:
        return await understood(
            request, "understanding_runs.html",
            lambda c, chosen, component: understanding.progress(c, project_id),
        )  # fmt: skip

    narrowing = ("role", "worker", "call", "search")

    async def tailed(request: Request, cursor: str | None = None) -> dict[str, Any]:
        """The project's log tail as it may be read now: authorised afresh on each read,
        by the reader the command uses (slice 8). Nothing is changed by it."""
        if broker is None:
            return {"state": "unreadable", "why": "this dashboard was given no Redis to ask",
                    "session": None, "lines": [], "cursor": None, "replaced": False,
                    "kept": None}  # fmt: skip
        async with reading() as connection:
            installation = await installation_of(connection)
        asked = {name: request.query_params.get(name) or None for name in narrowing}
        # Each of the reader's two checks in a transaction that can write nothing, with
        # the look at Redis between them (S8-S2-1.3).
        return await tail.read(
            pool, broker, installation, project_id, cursor=cursor, connecting=reading, **asked
        )

    async def logs(request: Request) -> Response:
        found = await tailed(request)
        asked = {name: request.query_params.get(name, "") for name in narrowing}
        return page(
            request,
            "logs.html",
            tail=found,
            asked=asked,
            # The newest of them, as many as the page keeps, and how many older there are
            # that it does not show (S8-S2-2.1).
            shown=[tail.line_text(each) for each in found["lines"][-SHOWN:]],
            older=max(0, len(found["lines"]) - SHOWN),
            most=SHOWN,
            stream="/logs/stream?"
            + urlencode({**{k: v for k, v in asked.items() if v}, "cursor": found["cursor"] or ""}),
        )

    async def logs_stream(request: Request) -> Response:
        # Where a browser that reconnects had got to, or where the page had.
        # Only a cursor that is one: what a reader types is not carried further.
        cursor = tail.cursor_of(request.headers.get("last-event-id")) or tail.cursor_of(
            request.query_params.get("cursor")
        )

        async def lines() -> AsyncIterator[str]:
            at, standing = cursor, None
            yield "retry: 2000\n\n"
            while not stopping.is_set() and not await request.is_disconnected():
                found = await tailed(request, at)
                # With why it cannot be read, if it cannot: another reason is other news
                # (S8-S2-2.3).
                now = (
                    found["state"],
                    (found["session"] or {}).get("revision"),
                    found.get("why") if found["state"] == "unreadable" else None,
                )
                if now != standing or found["replaced"]:
                    # How the tail stands, said whenever it changes: off, on, cannot be
                    # read, or its session or stream replaced under this reader.
                    standing = now
                    said = {
                        "state": found["state"],
                        "why": found.get("why"),
                        "session": found["session"],
                        "replaced": found["replaced"],
                    }
                    yield f"event: tail\ndata: {json.dumps(said)}\n\n"
                if found["state"] == "on":
                    # Each line with where a reader has got to once it has that line.
                    for each, reached in zip(found["lines"], found["cursors"], strict=True):
                        yield (
                            f"id: {reached}\nevent: line\n"
                            f"data: {json.dumps({'text': tail.line_text(each)})}\n\n"
                        )
                    # And then past what was read and did not match, with nothing lost.
                    at = found["cursor"]
                    yield f"id: {at}\nevent: read\ndata: {{}}\n\n"
                elif found["state"] == "off":
                    at = None
                # A bounded wait, and then the session is asked about afresh (S8-3.4).
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stopping.wait(), min(every, tail.WAIT))

        return StreamingResponse(lines(), media_type="text/event-stream")

    async def ledger(request: Request) -> Response:
        filters = reads.Filters.of(request.query_params)
        before = _whole(request.query_params.get("before"))
        async with reading() as connection:
            window = await reads.ledger_window(connection, project_id, filters, before=before)
            choices = await reads.ledger_choices(connection, project_id)
        asked = filters.as_asked()
        return page(
            request,
            "ledger.html",
            window=window,
            filters=asked,
            choices=choices,
            # Followed live only where the page is the latest window: an older page is
            # history, and does not grow.
            follows=before is None,
            stream="/ledger/stream?" + urlencode({**asked, "after": window["through"]}),
            older=(
                "/ledger?" + urlencode({**asked, "before": window["older"]})
                if window["older"] is not None
                else None
            ),
            latest="/ledger?" + urlencode(asked),
        )

    async def stream(request: Request) -> Response:
        filters = reads.Filters.of(request.query_params)
        # A browser that reconnects says where it had got to: that, and not where the
        # page began, is where it resumes (S7-1.5).
        resumed = _whole(request.headers.get("last-event-id"))
        after = resumed if resumed is not None else (_whole(request.query_params.get("after")) or 0)

        async def events() -> AsyncIterator[str]:
            cursor = after
            yield "retry: 2000\n\n"
            # Until the reader goes, or the dashboard is told to stop: an open tab does
            # not keep it running (S7-S1-1.10).
            while not stopping.is_set() and not await request.is_disconnected():
                async with reading() as connection:
                    found, cursor = await reads.ledger_after(
                        connection, project_id, filters, cursor
                    )
                for each in found:
                    yield f"id: {each['sequence']}\nevent: ledger\ndata: {json.dumps(each)}\n\n"
                if len(found) < reads.WINDOW:
                    # No connection is held while waiting for more.
                    yield f": through {cursor}\n\n"
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(stopping.wait(), every)

        return StreamingResponse(events(), media_type="text/event-stream")

    async def login_form(request: Request) -> Response:
        if not access.asks_for_token:
            return RedirectResponse("/", 303)
        return page(request, "login.html", refused=False)

    async def login(request: Request) -> Response:
        # The one field of the one form, read as what a browser's form sends: no library
        # for forms is needed for it, and nothing larger than a token is read.
        # Bounded as it is read, by what the longest token could be once encoded: more
        # than that is no login, and is not read (S7-S1-1.9).
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > LONGEST_FORM:
                return PlainTextResponse("relay dashboard: that is not a login\n", 413)
        offered = (parse_qs(body.decode("utf-8", "replace")).get("token") or [""])[0]
        headers = {name.lower(): value for name, value in request.headers.items()}
        if not rules.login(access, headers, offered):
            reply = page(request, "login.html", refused=True)
            reply.status_code = 403
            return reply
        reply = RedirectResponse("/", 303)
        reply.set_cookie(
            rules.COOKIE, access.session, httponly=True, samesite="strict",
            secure=access.published, path="/",
        )  # fmt: skip
        return reply

    routes = [
        Route("/", roadmap),
        Route("/gate/{gate}", gate),
        Route("/conversations", conversations),
        Route("/review/{exchange}", review),
        Route("/session/{conversation}", session),
        Route("/usage", usage),
        Route("/understanding", understanding_overview),
        Route("/understanding/claims", understanding_claims),
        Route("/understanding/claim/{claim}", understanding_claim),
        Route("/understanding/behaviours", understanding_behaviours),
        Route("/understanding/verification", understanding_verification),
        Route("/understanding/questions", understanding_questions),
        Route("/understanding/runs", understanding_runs),
        Route("/operations", operating),
        Route("/logs", logs),
        Route("/logs/stream", logs_stream),
        Route("/ledger", ledger),
        Route("/ledger/stream", stream),
        Route("/login", login_form, methods=["GET"]),
        Route("/login", login, methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(HERE / "static")), name="static"),
    ]

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        yield
        stopping.set()

    guarded = Guard(Starlette(routes=routes, lifespan=lifespan), access)
    guarded.stopping = stopping
    return guarded


def _whole(said: str | None) -> int | None:
    try:
        return int(said) if said is not None and int(said) >= 0 else None
    except ValueError:
        return None


Handler = Callable[[Request], Awaitable[Response]]
__all__ = ["HEADERS", "POLICY", "Guard", "HTMLResponse", "create"]
