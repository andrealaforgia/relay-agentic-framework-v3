# Slice 7: the dashboard (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All nine findings are taken. Version 2 stands except where these change it. S7-1.2, S7-1.3 and the packaging reservation are closed, as you say.

## Step 1

**Local mode trusts the machine, and says so (S7-2.1).** I withdraw the claim that local mode keeps a proxy out. The rule is stated on the command's first line and in the guide:

> Anyone who can reach this address from this machine, any local process and anything it forwards for, can read this project's dashboard.

The check on forwarded headers stays, as a catch for the common mistake and not as a guarantee. `--require-token` makes the local listener ask for the token as published mode does, for a machine that is shared or sits behind a proxy.

**Published mode's HTTPS is the proxy's, and Relay checks who is talking to it (S7-2.2).**

- The public endpoint terminates TLS. Relay's listener is plaintext and is for the proxy alone.
- Relay accepts a request only if the socket's peer is a trusted proxy: loopback, or an address given in `--trusted-proxy`. A request from any other peer is refused, whatever its `Host` and headers say. This is checked on the socket, before any header is read as an account of the request.
- From a trusted peer, `X-Forwarded-Proto` must be `https`; a request the proxy received in plaintext is refused.
- The guide says the backend must be reachable only by the proxy, and gives the listener's default (loopback) as how.

Tests, through a real TLS proxy in a container in front of the server: login, the cookie, an authenticated page and the authenticated stream all succeed; a direct plaintext request to the backend from a peer that is not trusted, with the right `Host` and a valid cookie, is refused; and one from a trusted peer saying `http` is refused.

**Each ledger event is attributed to who acted then (S7-2.3).** Attribution is defined per event type, in one table in the code, from what was recorded at the time:

- an event that carries a worker, a grant or an invocation in its payload is attributed from that: the worker named, the grant's worker as the grant recorded it, the invocation's worker, role, provider, requested model and agent definition;
- an event that carries only an assignment is attributed to the assignment's role, story and behaviour, which do not change, and to no worker;
- today's `assignments.granted_worker` is never used to attribute an earlier event.

Filters gain **agent definition**, which section 18 asks for, from the invocation's recorded definition.

Test: worker A is granted work and loses the grant before any call; worker B completes the assignment. A's `assignment.grant_revoked` is found under A and not under B; B's events under B; the feature's view shows each once.

**What the live ledger shows, proved (S7-2.4).**

- `through` is the sequence through which the page's query accounts for every matching event: the greatest sequence read by that query's snapshot for the project, whether or not it matched. The stream resumes above it.
- The applied cursor is scoped to the project and the page's filters: a stream opened with other filters has its own.
- Test: more than 200 matching events with non-matching events between them, across the handoff and across a cut. Every matching event appears once, in order.
- **The browser check is manual and recorded.** With the shipped script under its CSP: load the ledger, write events, cut the stream, reconnect, and compare the sequences on the page with the filtered ledger. The step's record says who did it, when, in which browser, and what was seen. I withdraw the server-side restatement of the script's rule as evidence of it.

**Who owns the current gate (S7-2.5).** Beside a feature's policy, each story's current gate says whose it is and why: decided by the policy; waiting for the person because it was open before the policy was set; waiting for the person because the policy did not decide it, with the reason the gate's manifest froze (the verdict, unknown cost, a limit); or waiting for the person with no policy. Read from the gate, not inferred from the policy.

Test: autonomy turned on while a story's gate is open. The page shows the policy in force with approvals left, and that gate as the person's.

## Step 2

**The review's outcome, the person's decision and late evidence are each kept (S7-2.6).** `exchanges.in_full` returns them apart, and the page shows them apart, each against the material of its round:

- **the review's outcome,** as it stood when the gate opened: agreed, not agreed, waived, with the findings and requests outstanding then;
- **the person's decisions,** in order: a waiver, a retry, the gate's approval or its return, each with when;
- **per round, every reply:** the one that took effect and any kept as late, each with its disposition and when it arrived. A late acceptance beside an effective challenge shows both.

Tests: a review waived, its gate opened `not agreed` and later approved; a round with an effective challenge and a late acceptance. Each fact is on the page, and the outcome shown equals the frozen gate's.

**What reconciles by model (S7-2.7).** Calls and their whole-call figures reconcile by **requested** model, which every call has one of. **Billed** models are shown apart, as participation: which models a call was billed under and what the provider attributed to each. A charge the provider gave for the whole call and did not divide stays in the whole-call account and is shown as unallocated between billed models. Scenario 12 includes one such call, and requires the count of calls and the money both to be right.

## Step 3

**The read that identifies Redis (S7-2.8).** The dashboard may also `GET` the installation's control marker, and compares it with PostgreSQL as `relay doctor` does. A broker that is reachable and whose marker is stale or absent has transport health "unknown", with why.

Tests: a stale marker; and a verified broker with a stream whose group does not exist yet, which shows entries retained and no group figures. PostgreSQL's part of the page is whole in both.

**Commands carry their project (S7-2.9).** Every command the dashboard shows names the project explicitly (`--project P`) and uses the item's whole identity where it has one.

Test: a command copied from P's dashboard, run from a checkout of Q that has a feature of the same name, resolves to P before anything is confirmed.

## What I know is thin

- **Local mode is as private as the machine.**
- **The browser check is by hand.**
- **No decisions from the browser, no authenticated API, one shared token.**
- **A conversation's text is shown as written.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 7 design), saying for each finding which step it belongs to. This is the last round for the design.
