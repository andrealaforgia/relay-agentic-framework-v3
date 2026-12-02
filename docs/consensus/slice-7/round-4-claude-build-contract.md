# Slice 7: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8) and was accepted with reservations. This settles the five reservations of `round-3-astra-design-review-3.md`. It is what the steps are built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra's dispositions: CHALLENGE (9 findings and a packaging reservation), CHALLENGE (9), ACCEPT_WITH_RESERVATIONS (5). All were taken.

## Settled

**S7-3.1. The ledger page opens on the latest window, and its history is paged.**

- The page shows the latest 200 matching events, oldest of them first, and a link to the 200 before, by sequence, and so on back to the first.
- `through` is the greatest sequence the page's snapshot read for the project, matching or not. The stream sends matching events above it.
- So every matching event is in exactly one place: the page's window, its older pages, or the stream.

Test: 201 matching events committed before the first request, with non-matching events between them, and one more committed during the handoff. The page shows the latest 200, its older page the first, and the stream the one after, each once. The recorded browser check accounts for all 202 the same way.

**S7-3.2. The worker filter is of work, and the actor is shown.** The worker, role, provider and agent-definition filters select events *concerning* that worker's work or that call. Each event displayed also says who acted, from the event's own record (`by`, the principal, the worker named): a retry authorised by the Product Owner on a worker's call is found under that worker and shown as the Product Owner's act.

Test: a parked call, then a person's retry.

**S7-3.3. Local login.** With `--require-token` and no public origin, the login POST accepts an `Origin` that is exactly the loopback origin the dashboard serves, scheme, host and port (`http://127.0.0.1:8787` by default), and no other. The cookie is `HttpOnly` and `SameSite=Strict`, and `Secure` only in published mode: a local HTTP address cannot carry a `Secure` cookie.

Test: login, then a page and the authenticated stream, on the local HTTP address; a login POST from another origin, refused. The published-mode proxy test is its own case.

**S7-3.4. The three stored outcomes, and the waiver apart.** A review's outcome is `agreed`, `not_agreed` or `not_reviewed`, as stored. A waiver is shown as the person's decision beside it, not as an outcome.

Tests: a review waived after disagreement, then approved; and a required review waived before any reply, then approved. The second says no review was received, who waived it, and who approved the gate.

**S7-3.5. Retained replies, as the record has them.** A round shows its retained replies: the one that took effect, if one did, and one kept as late, if one was. An arrival time is shown only where a durable record gives it, and otherwise "time not recorded". A single reply stored as both is shown once, with its lack of effect said.

Tests: an effective challenge followed by a late acceptance shows two replies; a single stale acceptance stored in both fields shows one. No historical record is changed.

## Decisions recorded

D-23 (the dashboard reads and decides nothing), D-24 (one process, local by default, no authenticated API), D-25 (server-rendered, Starlette, uvicorn and Jinja2 as an optional extra) are in `DECISIONS.md`.

## Steps

1. **The server, the roadmap and the ledger.**
   - The two access modes, `--require-token`, the login, the trusted-proxy check.
   - One project; every read scoped to it.
   - The views that say which fields a page publishes.
   - The roadmap of every feature: the place in delivery, stops, the approver, and whose each gate is.
   - The ledger: its window and history, attribution by what was recorded then, the filters, the stream and its handoff.
   - The packaging test.
   - The manual browser check, recorded.
2. **Conversations and usage.**
   - `exchanges.in_full`; reviews, analyses and decisions, session turns.
   - Usage by feature, story, role, provider and requested model, with billed models apart.
   - Scenario 12 by name.
3. **Operations and the record.**
   - Workers, work owed, calls in flight, what waits, budgets, policies.
   - Queue health, observed, with the broker's identity checked.
   - Commands that carry their project.
   - `USAGE.md` and the slice's record.

## Reservations carried from the design

- **No decisions from the browser** (D-23): a gap against section 18.
- **No authenticated API** (D-24): a gap against the architecture's own sentence.
- **Local mode is as private as the machine.**
- **One shared token,** no users and no roles. TLS is the proxy's.
- **The browser check is by hand,** and is the Product Owner's to do.
- **A conversation's text is shown as written.**
