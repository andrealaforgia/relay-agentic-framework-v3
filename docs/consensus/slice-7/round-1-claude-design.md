# Slice 7: the dashboard (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). No code of slice 7 exists.

The slice answers specification section 18 (dashboard) but for live logs, which are slice 8's, and scenario 12 (usage transparency).

## What exists

**The old Relay has no web dashboard.** I inspected it: 72 Python files, no HTML, no web framework, no listener. Its views are terminal programs: a board, an events table, a token table per role and turn, a costs report and a log tail with no redaction. Slice 3c carried the board, events and tokens into `relay watch` over PostgreSQL (PO-8, PO-9). So there is no dashboard behaviour to preserve beyond what `relay watch` and `relay costs` already keep, and nothing here invents compatibility with one.

**Relay v3 has every read but no server.**

| Section 18 asks | What reads it today | Gap |
|---|---|---|
| Roadmap: features, stories, behaviours, status, criteria, evidence | `reading.status_in`, `reading.roadmap`, a gate's manifest | dependencies between stories; one view of all of it |
| Ledger, filterable by run, story, behaviour, agent, provider, type | `reading.ledger`, by subject and sequence | the other filters |
| Conversations: proposals, critiques, replies, decisions, disagreements | summaries only (`reviews_under_way`) | a read of an exchange's rounds and findings in full; analyses by version; decisions; session turns |
| Tokens and cost by run, story, role, provider, model | `live_usage`, `story_usage` | by story across a feature in one view |
| Operations: workers, queue health, leases, errors, controls, blocked decisions | `watching.board`, `Inbox`, budgets, autonomy | queue health (stream lengths, pending, the outbox) |

The runtime has two dependencies, psycopg and redis. There is no HTTP library and no HTTP server.

## Decisions the design rests on

I recommend these, and will record them in `DECISIONS.md` as delegated decisions.

**D-23. The dashboard reads, and decides nothing.** Every decision in Relay is the Product Owner's, confirmed with a passphrase at a terminal they hold. A web page that could approve, retry, pause or cancel would need its own authentication of a person, and a browser is a weaker place to prove one. So section 18's "retry controls, pause/resume/cancel" are shown as what can be done and the command that does it, and are done in the CLI. This is a recorded gap against section 18.

**D-24. One process, local by default.** `relay dashboard` serves on `127.0.0.1:8787` and reads PostgreSQL directly, as the CLI does. Bound to any other address it requires a token, set by the operator, and refuses to start without one. It is not the "authenticated API" of the architecture, which stays unbuilt: the CLI and the dashboard both read the database.

**D-25. Server-rendered HTML, no build step, one new dependency pair.** Starlette and uvicorn, as an optional extra (`relay[dashboard]`): the rest of Relay installs and runs without them. Pages are rendered on the server from the same read functions the CLI uses. No JavaScript framework and no bundler. One small script, served by Relay, follows the ledger over server-sent events and refreshes the part of a page that shows it.

## What is built

**S7-1. The server.**

- `relay dashboard [--bind ADDRESS] [--port N] [--project P]`. Without the extra installed it says how to install it, and exits.
- Read-only by construction: it holds a pool whose every transaction is `READ ONLY`, and it has no route that takes anything but GET.
- **Everything shown is untrusted text.** Model output, provider reports, file paths and a person's words are all escaped where they are rendered, by the template layer and never by hand. A strict Content-Security-Policy allows scripts and styles from the dashboard itself only, and no inline script.
- **Access.** On loopback, no token. Elsewhere, a token in `RELAY_DASHBOARD_TOKEN`, compared in constant time, given once in a query and then kept in an `HttpOnly`, `SameSite=Strict` cookie. Requests whose `Host` is not the address served are refused, against DNS rebinding.
- **What is never shown:** the passphrase's hash, environment variables, provider session identifiers, and the raw envelope of a provider's terminal event. Slice 8 owns redaction of logs; this slice shows no logs.

**S7-2. Roadmap.** Features with their state and what stops them (a pause, a question, a budget, a policy in force). Under each, stories in order with their criteria, and under each story its behaviours with their state and their evidence: the red and green executions, the candidate, the reviews and their findings, the integrated revision. A story's gate, open or decided, links to what it showed. "Dependencies" are the roadmap's order and what each story waits on; Relay has no other dependency between stories, and the view says so.

**S7-3. Ledger.** Chronological, append-only, paged by sequence. Filters: event type, subject (feature, story, behaviour), role, worker, provider, and a call's identity for "run". Role, worker and provider are read from each event's payload where it has them; an event that has none is shown under every such filter's "any" and under none of its values. Live: new events arrive over SSE, by a cursor on the sequence, so a reconnect misses nothing and repeats nothing.

**S7-4. Conversations.** Three kinds, each versioned, each showing who said it and never anything presented as a model's private reasoning:

- **Roadmap reviews:** an exchange's rounds in order: the material reviewed with its digest, the counterpart's reply and disposition, the Analyst's response, each finding with its state, and what is outstanding or was disposed of by the Product Owner. Unresolved disagreement is the findings still outstanding.
- **Analyses and decisions:** the Interpreter's analyses by version, questions asked and how each was answered, and decisions in force, a person's told apart from a model's assumption.
- **Session turns:** what the person said and what the Interpreter replied, per conversation.

A new public read, `exchanges.in_full`, returns an exchange's rounds and findings for display.

**S7-5. Usage and cost (scenario 12).** By feature, story, role, provider and model. Every figure is one of three kinds and is labelled as it is in `relay costs`: observed (tokens the provider reported, and what it charged), estimated (Relay's, with its price table), or unknown, never shown as zero. A story's view has the cost call by call and the feature's own work apart, as `relay costs --story` does. Calls in flight and of unknown end are counted beside the rest.

**S7-6. Operations.** Workers and whether each is alive and can launch; work owed, to whom, for how long; calls in flight; what waits for the Product Owner, with the command for each; budgets and autonomy policies as they stand; and queue health: each role stream's length and pending count, the dead letters, and outbox rows not yet published. Stream figures are read from Redis and labelled as transport, not record.

## Steps

1. **The server, the roadmap and the ledger:** S7-1 to S7-3, with the SSE cursor.
2. **Conversations and usage:** S7-4, S7-5, and scenario 12 by name.
3. **Operations and the record:** S7-6, `USAGE.md`, the slice's record.

Each step test-first, through an in-process client of the real application against a real database, and reviewed in at most three rounds.

## What I know is thin

- **No decisions from the browser** (D-23): a gap against section 18.
- **No authenticated API** (D-24): a gap against the architecture's own sentence that the CLI and dashboard talk only to the API.
- **A token in an environment variable is one shared secret,** with no users and no roles.
- **TLS is not Relay's:** bound beyond loopback, it should sit behind something that provides it, and the page says so.
- **"By run" in the ledger is by a call's identity.** The specification does not define a run.
- **No browser test.** Pages are tested as HTML and as their facts, not rendered.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice 7 design), saying for each finding which step it belongs to.
