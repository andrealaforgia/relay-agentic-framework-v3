# Slice 7, step 1: the server, the roadmap and the ledger (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**Packaging.** `relay[dashboard]` is Starlette, uvicorn and Jinja2. `httpx` is a development dependency, for tests. Nothing else of Relay imports them.

**Access (`relay.dashboard.access`).** Rules with no web framework in them:

- `settle` decides the way of serving or refuses to start: local binds to loopback only; published needs an `https` origin and a token of at least 32 characters; `--require-token` needs the token too.
- `reached` asks of the socket's peer, then of the headers. Local: a loopback peer, the served `Host`, and no forwarded header. Published: a peer that is loopback or a trusted proxy, `X-Forwarded-Proto: https`, and the public origin's host.
- `admitted`: no token where none is asked; else the session cookie, which holds a value derived from the token, or the token as a bearer.
- `login`: the dashboard's own origin exactly, scheme, host and port, and the token.

**The application (`relay.dashboard.app`).**

- `Guard` wraps everything: pages, script, stream. It refuses what did not come the right way, redirects a browser with no session to the login and answers 401 to anything else, and puts the same headers on every reply: a Content-Security-Policy of `'self'` only with no inline script, `nosniff`, `no-referrer`, `no-store`.
- Routes: `GET /` (roadmap), `GET /ledger`, `GET /ledger/stream`, `GET` and `POST /login`, and the static script and stylesheet. The login reads one field from a urlencoded body with no forms library.
- Every read is in a `REPEATABLE READ READ ONLY` transaction of the one project the dashboard was started for.
- Templates escape everything. The script writes every value with `textContent`.
- `relay dashboard [--port] [--bind] [--public-origin] [--trusted-proxy]... [--require-token] [--project]` prints how it is served on its first line, and runs uvicorn with `proxy_headers` off, so the peer is the socket's.

**Roadmap (`reads.roadmap`).** Every feature, with apart: the story of it that holds the project's place, what `standing()` says stops it, and who approves its stories, the person or the policy in force with what it has left. Each story has its outcome, criteria, what stops it, its latest gate with whose it is, and its behaviours with state, criteria shown, red execution, candidate and counts of findings.

**Ledger (`reads.ledger_window`, `ledger_after`).**

- Attribution is from what was recorded then: the invocation an event names, the assignment it or that invocation names, the worker a grant event recorded. Never today's holder.
- Filters: event, feature delivery, story, behaviour, role, worker, provider, agent definition, invocation.
- The page is the latest 200 matching, with older pages by sequence. `through` is the greatest sequence the snapshot has for the project.
- The stream sends matching events above a cursor, each with its sequence as its `id`, resumes from `Last-Event-ID`, reads in windows of 200, holds no connection while it waits, and advances past events that do not match.
- **What is published of a payload** is a list of named fields: identities, counts and states. What somebody wrote (a problem, a reason, an answer, a claim) is not shown in the ledger. One list for every event type, not a view per type.

## Where this departs from the contract

- **The published-mode test is not through a real TLS proxy in a container.** It drives the application with the peer and headers a proxy would give, and those of a direct plaintext request.
- **The payload view is one allowlist for all event types,** not a view per type with "details not shown" for the rest. An event with none of the named fields shows "details not shown".
- **The manual browser check is not done.** It is the Product Owner's, and is recorded as outstanding.
- **Only two pages exist.** A gate, an execution and a conversation have no detail page yet: the roadmap gives the `relay show` command for a gate.

## Tests

- `test_dashboard_access.py` (unit): both modes, refusals to start, the session, the login's origin.
- `test_dashboard.py`: the roadmap with a policy set while a gate is open, and markup in a problem shown and not run; two features with the holder, a budget's stop and the approver apart; another project's dashboard shows nothing of this one; marker values in unpublished fields reach neither page nor stream; 201 matching events with others between them across the window, its history and the handoff; the stream over a real socket, cut and resumed with `Last-Event-ID`; a local dashboard asking for its token, by its form, with the stream; and requests that did not come the right way.
- `test_dashboard_attribution.py`: a grant lost before any call found under the worker who lost it; two invocations of one assignment; `invocation.intended` found by provider; a person's retry of a worker's call.
- `test_dashboard_packaging.py`: the wheel carries the pages and script; Relay without the extra starts and says how to get the dashboard; with it the application loads from the installed wheel.

## What I know is thin

- **No browser has loaded this.**
- **The two-project test uses a project with no data** for the other project, and asks for no detail by identity, since no detail route exists yet.
- **The retry test writes the event itself** instead of parking a call and retrying it.
- **The filter choices are read from the whole project,** and the worker filter lists workers by identity alone.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 7 step 1 as built), saying for each finding whether a real entry point can reach it.
