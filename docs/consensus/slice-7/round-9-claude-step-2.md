# Slice 7, step 2: conversations and usage (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**`exchanges.in_full(connection, project_id, exchange_id)`.** A review of the project's, whole, or None for any other identity. It returns the outcome as stored (`agreed`, `not_agreed`, `not_reviewed`, or none before its gate opens); each round with its roadmap revision, digest, state and its retained replies; each finding with the round it was raised in, whether carried, blocking, its state and the Analyst's answer; and each request for information with its state, answer and history.

**Retained replies (`_retained`).** The reply that took effect, if one did, and one kept as late. A reply stored as both `reply` and `late_reply` is shown once and took no effect. Arrival is "time not recorded": a round keeps no arrival time.

**Pages.**

- `/conversations`: reviews with their state and rounds; analyses by version with who wrote each; questions with who asked and why; decisions with their source, a person's or a model's assumption, and whether replaced; sessions.
- `/review/<identity>`: the outcome; what people decided about it, from the events that name the review or its gate and carry `by`; unresolved disagreement (findings outstanding); information missing (requests unanswered, or answered and awaiting review); replies kept that took no effect; the rounds; findings settled; requests closed.
- `/session/<identity>`: each turn's words and reply. The provider's session and envelope are not read.
- `/usage`: the whole project; each feature, with its own work of no story apart and each story; the project's own, the Interpreter's turns; and each model asked for.

**Usage (`reads.usage`, `usage_of`).** One read of the project's calls and one of its turns, then grouped: every call is in the whole once, in one feature or in none, in one story or in none. Each part is `account_of` with the cost call by call beside it, and is printed in the words `relay costs` uses. Calls reconcile by the model asked for. The model billed is the account's `by_model`, where a call billed under two appears under both.

## Where this departs from the contract

- **A reply is shown by its disposition and how many findings it raised,** not whole. What it raised is the findings and requests, shown themselves.
- **A person's decisions about a review are the events that name it and carry `by`.** The page shows the event's type as the ledger has it (`gate.approved`), not a sentence.
- **Requested and billed models are not shown side by side per call.** Each account has billed models; the page adds accounts by the model asked for.
- **Usage is rendered as the text `relay costs` prints,** in preformatted blocks, not as tables.

## Tests

- `test_dashboard_conversations.py`: the two storage histories of retained replies; a review not agreed and then approved, with the outcome unchanged, the approval beside it, markup shown and not run, and another project's dashboard not finding it; a late acceptance kept and shown; questions, decisions and a session, with the session of another project not found.
- `test_dashboard_usage.py`, scenario 12 by name: two stories, the feature's roadmap work, an Interpreter's turn, a priced Claude call, an unpriced Codex call with its own counters, and a call asked of one model and billed under two with one undivided charge. The parts add up to the whole by calls and by known cost; the roadmap is counted once; unknown is unknown; asked-for models reconcile and billed models do not.
- `test_dashboard_attribution.py`: the usage page with a real call under its feature and story and a real turn.

## What I know is thin

- **Scenario 12's history is rows given to the account,** not calls made. One real call and one real turn go through the page.
- **Not driven:** a request asked twice; a review waived before any reply and then approved; a waiver after disagreement.
- **No analysis is recorded in any test of the page.**
- **The usage read is two statements in one snapshot,** calls and turns.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 7 step 2 as built), saying for each finding whether a real entry point can reach it.
