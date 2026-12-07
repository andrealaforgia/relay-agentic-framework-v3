# Relay Ingest, slice I-9: dashboard and explain (as built)

Provenance: written by Claude (Opus 5.5) on 2026-12-07 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three of this slice as built (D-8). It is built to `round-4-claude-build-contract.md` (C-1 to C-7), which took every finding of the design's third review. Stand-ins only: no real provider was called (D-20).

## What was built, by the contract

**C-4. `relay ingest status`** (`src/relay/ingest/status.py`, `runs.status`). Everything beyond the inventory is read in one repeatable-read, read-only transaction:
- the theory accepted now, and this run's latest publication with why it was not accepted;
- readiness by component, as the highest level that holds and the first gate not held of the next;
- blockers: open questions, open challenges, unsettled calls, unfinished executions, owed plan operations, calls left, approvals in force;
- each command's baseline, and `observed_behaviours: 0` with why;
- spend in three figures, observed, estimated with its table, and the count of unknown;
- `next`, one command with `--project`. The precedence is settle, give, resume, publish (only for a run with claims), then refresh where the accepted run is behind the trunk as the CLI observed it.

Readiness here says "as assessed", and points to `relay ingest readiness` for whether it still applies. I did not observe the configuration and the worker route in `status`, which would need `doctor`'s checks. That departs from the contract's "with whether it applies now".

**C-1, C-2. The Understanding pages** (`src/relay/dashboard/understanding.py`, seven routes, seven templates):
- **Selection.** `?version=`, `?publication=` and `?component=`, with a 404 that lists what exists. With no accepted theory, the overview lists the attempts.
- **What a page keeps apart.** "As published" comes from the version's content. "Since" lists reviews, decisions, publications and challenges recorded after it was built. "Progress" covers runs, operations done and owed, calls, and spend in `relay costs`'s words. The trunk is "not known here", with the command that observes it; the publication's recorded trunk observation is shown.
- **The claim page.** Locators follow C-2:
  - committed: `git show COMMIT:PATH` and the lines;
  - working: the digest, and whether the run that supplied it still keeps the bytes;
  - history: the run and commit where it was last checked.

  The page also has relations both ways, review standing, the review history as published, provenance (the call, provider, model and stage), questions, and verification in its component with the command-level limit stated. Source text is never shown.
- **Commands.** These are built by one function that shell-quotes every argument.
- **Masking.** Everything rendered passes through `redact` with the dashboard process's known secrets, the 404 text included.

**C-3. Review history** (migration 0076, `reviews.history`, theory schema `relay.theory/3`):
- `reviews.respond` writes every response as a revision, and no longer only overwrites the item.
- `history` gives each attempt with its verdicts, and each item with every response revision and the attempts whose manifest shows that revision's digest.
- Items answered before the migration have one revision, marked `earlier_unavailable`.
- The theory's content has `review_history`, and its identity follows the claims revision, which `respond` bumps.

**C-6. Challenges** (migration 0077, `src/relay/ingest/challenges.py`):
- **Making and resolving.** `relay challenge` and `relay challenge resolve` go through the deciding path: a preview, the passphrase, a request id, a receipt. They are `ingest_challenge` and `ingest_challenge_resolve` in `stories.set_ingest`, under the ingest lock.
- **Lineage.** A challenge records the occurrence and its lineage, found by a recursive walk of `carried_from`. `claims._read` reads every challenge of the run's lineages.
- **Effect on the claim.** `reviews.standing` adds "challenged by the Product Owner" or "rejected by the Product Owner". `claims.shown` sets `rejected`, and `readiness.supported` and `behaviours._earned` give a rejected claim nothing.
- **Publication.** Its identity includes each challenge's id, revision and state.
- **Refresh.** `resolutions.targets_for` gives a rejected claim as a target.
- **Investigation.** It routes and checks the approval and `--with-uncommitted` before making any review. On a missing approval, a blocked route or a refusal of the material, it stays owed with why.
  - `reviews.start` takes the challenge as the review's decision. `material` adds its cited files to what is needed, and refuses before anything is made where one cannot be given at the version the run has, or where the claim itself is not sent.
  - `_instructions` tells the reviewer it is the Product Owner's challenge.
  - The review is bound in the `created` hook. A bound investigation is retried through `reviews.again(retry=True)`.
  - State is derived on reading: answered only by a taken verdict of the claim in an attempt whose manifest carries this challenge.
- **Resolution.** It is held to `id:revision:state` as shown.
- **The doctor.** `relay doctor` reports owed and bound investigations.

**C-5. `relay explain`** (migration 0078, `src/relay/ingest/explain.py`, `relay explain` in `main.py`):
- **The binding.** A conversation bound with kind `explain`, to the accepted version and the components. `understanding._bound` makes its turn read that version.
- **Tools.** `Server.call` refuses every tool but `understanding`, counts the refusal, and commits it before raising.
- **Scope.** `supply` holds an explanation's pages to its components: the listing, the counts (with one `outside_the_scope` figure), the overlay's paths and stale counts, and a request for another component, which is refused.
- **The record of what was included.** Each page records the claims whose complete records it included, in the transaction that builds it. The briefing names no claim, and records that.
- **The call.** `host.turn` takes a fresh briefing and a `kept` function. The reply is collected, not forwarded, and the turn's recorded reply is masked and bounded.
- **The check.** `explain.checked` parses `relay.explain/1`. It strikes claims not included, labels each sentence, and masks the text. Anything else is unchecked, masked and bounded to 64 KiB of what is kept.
- **The record.** It is kept in `ingest_explanations`. `--history` and `--show` withhold it where the approval for `claude` is no longer in force.

**C-7. A behaviour session.** `relay session --behaviour B --version N` checks that the version and the behaviour exist, and binds the conversation with the subject. The first turn reads N; later turns read the accepted version. `context` says how the behaviour stands now: the same version, unchanged, revised or absent. `record_analysis` copies the subject, and `start_feature` writes the feature's `origin` (selected, and versions read) and says it in the receipt.

## Tests

- `tests/integration/test_ingest_dashboard.py`: status through the CLI (theory, readiness, a question, a moved trunk); spend kept apart; the Understanding pages with no source shown, 404s, a masked error page, and quoting; a challenge through the commands with the passphrase.
- `tests/integration/test_ingest_challenges.py`: the checked counterevidence; two challenges, upheld and dismissed; a stale resolution; investigation by a stand-in Codex with the challenge in its briefing; owed with no review when Codex is required and unavailable, or the approval is withdrawn; the doctor's report; a working-file citation under a committed-only approval; an uphold between build and acceptance, which supersedes.
- `tests/integration/test_ingest_reviews.py`: two rebuttals, only the first shown to the reviewer.
- `tests/integration/test_ingest_refresh.py`: a rejected claim carried current, given as a target.
- `tests/integration/test_ingest_explain.py`: the scope, the one tool, and the check against what was included, through the real session server with a stand-in Interpreter; an answer not in the form asked for; refusals before any call; the behaviour carried to two features, and a newer version said.

## Breaking it on purpose

I made eighteen single changes to the code of this slice, each one a guard or a decision a contract item relies on, and ran the tests that should catch each. Twelve were caught at once. Six survived, and I added or sharpened a test for each until it was caught:
- **Retention.** The locator no longer saying a forgotten run's bytes are gone. Now tested by `test_a_working_files_evidence_says_whether_its_bytes_are_kept`.
- **Readiness.** Readiness counting a rejected claim's citations. Now an interface claim upheld against before the build earns no gate.
- **The investigation's approval.** It survived because the review's own check refuses the same thing. The difference shows with a working-file citation: without the guard, the message asks for `--with-uncommitted` when no approval is in force at all. Now tested.
- **A challenge's counterevidence.** Sending it where the package would leave a cited file out. Now tested with a file whose name holds a known secret, under an approval that allows uncommitted source.
- **Refresh targets.** A rejected claim no longer given to the refresh. The test changed a file the author had been given, so the claim was of unknown impact and a target anyway. It now adds a file no author was given, and asserts no impact.
- **The explanation's scope.** The overview's listing of components no longer held to the scope. Now the components listed are asserted.

All eighteen are caught.

## What I know is thin

- **`status` does not say whether readiness applies now.** It says `relay ingest readiness` does.
- **No test drives `relay explain` through a launched CLI.** The stand-in calls the session server in process; the launch path is the session's own, with a fresh briefing.
- **The disconnect after a page's commit is not tested on its own.** The inclusion is written in the page's transaction, which the first explain test shows.
- **A challenge's investigation reuses I-6's review.** Its first round may have its rounds and escalation; I did not set it to one round.
- **No real provider has run any of this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-9 as built), saying for each finding whether a real entry point can reach it.
