# Slice 7: the dashboard (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All nine findings and the packaging reservation are taken. Version 1 stands except where these change it. The dashboard stays read-only, with decisions in the CLI (D-23), as you agree.

## Step 1

**Access is decided by how the dashboard is reached, not where it listens (S7-1.1).** Two modes, chosen at start and said on the first line the command prints:

- **Local.** `relay dashboard` with no `--public-origin`. It binds to loopback only, and refuses any other `--bind`. No token. A request is served only if its `Host` is the loopback address and port it serves, and it carries no `Forwarded` or `X-Forwarded-*` header: a request that came through a proxy is refused, so a proxy in front of a local dashboard does not inherit token-free access.
- **Published.** `relay dashboard --public-origin https://relay.example`. The origin must be `https`. The token (`RELAY_DASHBOARD_TOKEN`, at least 32 characters) is required, and the command refuses to start without it. It still binds to loopback by default, for the TLS proxy in front of it; `--bind` may widen that. A request is served only if its `Host` is the public origin's, and forwarded headers are read only from a peer on loopback or one named in `--trusted-proxy`.

The token never travels in a URL. A person gives it in a form, by the one POST the dashboard has (`/login`), and gets a cookie that is `HttpOnly`, `Secure` and `SameSite=Strict`, holding a value derived from the token and not the token. A client may send `Authorization: Bearer` instead. Pages, the script, and the event stream are behind the same check; only the login form and its POST are not. The login POST checks `Origin` against the public origin.

So "read-only" is now: no route changes Relay's record. The dashboard has one POST, which changes only the browser's cookie.

Tests: direct loopback; loopback with a forwarded header, refused; published without a token, refused to start; published with a wrong `Host`, a missing cookie, a bearer token, and the stream without a cookie.

**Every read is of the selected project (S7-1.2).** The dashboard serves one project, chosen at start. Every detail route takes an identity and reads it together with that project, as `reading.gate(project, gate_id)` does: an exchange, a conversation and its turns, an execution, a gate, an invocation, and the ledger's cursor. A detail of another project is not found, whatever identity is asked for. Worker liveness is the installation's and is shown as that; a worker's fault is shown only where it was seen in this project.

Test: two projects with a story of the same name. Each detail of the second, asked of the first's dashboard by its whole identity, is a 404, and no page of the first names anything of the second.

**Each page publishes named fields and no others (S7-1.3).** A dashboard view is defined per kind of record, as a function from the record to the fields shown. The HTML and the event stream both go through it; nothing reaches a template as a raw row or a raw manifest.

- **Never published:** the passphrase's material, environment, provider session identifiers, a provider's raw envelope, and the captured output of an execution (stdout, stderr). A failed final check shows its name, what was expected in the contract's own words, whether it was satisfied, the exit code, the execution's identity, and the command that retries it.
- **Published as written:** what a person or a model said in a conversation, an analysis, a question, an answer, a finding, a statement. This is text someone chose to put there; the dashboard does not claim to find secrets in it, and the page says that what is written in a conversation is shown to whoever can open the dashboard.
- **Ledger payloads** go through the same views, by event type. An event type with no view shows its type, subject and time, and "details not shown".

Test: recognisable marker values in every omitted field (an execution's stdout, an envelope, a session identifier), and no response body, page or stream, contains one.

**Ledger filters have a durable source, and "run" is two named things (S7-1.4).** The word "run" is not used. The ledger and the usage views offer **feature delivery** (a feature) and **invocation** (one call), each named.

- An event that names an invocation, an assignment or a behaviour is joined to it. Its role, worker, provider, requested model, story and behaviour come from that record, and not from the event's payload.
- Filters: event type; feature delivery; story; behaviour; role; worker; provider; invocation. An event with no such link (a project's opening, say) matches only "any".
- Test: an assignment retried gives two invocations under one feature. Filtering by each shows its own events, by provider shows both when both are Claude's, and `invocation.intended`, which carries no provider in its payload, is found by the provider filter.

**The handoff from the page to the stream (S7-1.5).**

- The page's ledger carries `through`: the highest sequence its query saw, read in the same snapshot.
- The stream is asked for with that cursor and the page's filters. It sends each matching event with its sequence as the event's `id`, so a browser's reconnect sends `Last-Event-ID` and resumes there.
- The server catches up in pages of at most 200, in a read-only transaction each, and holds no connection while it waits for more.
- The script applies an event only if its sequence is above the last it applied for this project, so a repeat changes nothing.
- Tests, at the HTTP level: an event committed between the page's query and the stream's first read arrives once; a stream cut and resumed with `Last-Event-ID` repeats nothing and misses nothing; a filter is honoured across the resume.
- **No browser test.** I do not take the browser test you ask for: it would bring a browser into the test suite for forty lines of script. The script's rule (apply if above the last) is tested as a function with a JavaScript-free statement of it on the server side, and the CSP is asserted on every response. That the script runs under that CSP in a real browser is checked by hand and recorded as such in the step's record.

**What holds the next story (S7-1.6).** The roadmap page lists every feature of the project, not the one `reading.roadmap` picks. For each it says, apart:

- **which story holds the project's place in delivery,** if one of its stories does;
- **what stops it:** a pause, an open question, a budget used up, each named with its scope;
- **who approves its stories:** the person, or the policy in force with what it has left. A policy is never listed as a stop.

Test: two features delivering, one holding the place; a policy in force on the one a budget has stopped. Both appear, with the holder, the stop and the approver each said once and apart.

**Packaging.** The extra is `relay[dashboard]`: Starlette, uvicorn and Jinja2, each named and bounded. A test builds the wheel, installs it with the extra into a clean environment, starts the server, fetches a page and its script, and checks the base install starts `relay --help` without the extra.

## Step 2

**Disagreement, missing information and a late reply are three things (S7-1.7).** `exchanges.in_full(connection, project_id, exchange_id)` returns, for display:

- each round: its number, the digest of what was reviewed, the reply and its disposition, the Analyst's response, and whether the reply took effect or was kept as late, with why;
- each finding: where it was first raised, whether it was carried, blocking or a reservation, and its state;
- each request for information: its identity, what was asked, each answer in its history with the round and review it was seen in, and whether it is unanswered, answered and awaiting review, or closed;
- how it ended: agreed, waived, disposed of by the Product Owner at the gate, or superseded, with the gate's decision.

The page shows unresolved disagreement (findings outstanding), missing information (requests unanswered or awaiting review) and late replies under separate headings.

Tests: a request asked twice; an acceptance received after the material changed. What the page says of the outcome equals what the frozen gate says.

**Scenario 12 proves attribution (S7-1.8).** One history: two stories, the feature's own roadmap work, and one Interpreter turn of the project. It has a priced Claude call and an unpriced Codex call. The test requires:

- subtotals by feature, story, role, provider and model that add up to the project's, with the roadmap's cost counted once, under the feature and under no story, and the Interpreter's under the project and under no feature;
- the model requested and the model billed shown apart, where the provider reported which it billed;
- every cost figure labelled as at API prices; observed, estimated and unknown each said; Codex's counters under their own names and in no token total;
- a line that says what Relay cannot know: what a subscription actually charges.

Where `usage.py` does not yet give a subtotal the page needs, it is added there, in the account, and not computed in a template.

## Step 3

**Queue inspection observes, and survives an outage (S7-1.9).**

- The dashboard asks Redis only `EXISTS`, `XLEN`, `XINFO GROUPS` and `XPENDING` in its summary form. It never creates a stream or a group, and never reads an entry.
- For each role's stream: entries retained; entries delivered and not acknowledged; entries not yet delivered (the group's lag); or "no stream yet".
- If Redis cannot be reached, or is not the installation's (the check `relay doctor` makes), transport health is "unknown", with why, and the rest of the page, which is PostgreSQL's, is whole.
- Tests: a fresh installation, after which Redis has no key it did not have; an entry acknowledged and still retained; the broker disconnected.

## Steps

As version 1.

## What I know is thin

- **No browser test** (S7-1.5), by my choice.
- **No decisions from the browser, and no authenticated API** (D-23, D-24).
- **One shared token,** no users and no roles. TLS is the proxy's.
- **A conversation's text is shown as written.** The dashboard excludes fields, and does not search text for secrets.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 7 design), saying for each finding which step it belongs to.
