# Relay Ingest, slice I-6: independent review, and questions (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design. Everything here was built and tested on stand-ins: a stand-in provider object, and an executable standing in for the Codex client behind the real Codex adapter. No real provider has run any of it (D-20).

## What was built

**Step 1. Questions and decisions** (migration 0065, `ingest/questions.py`, `stories.set_ingest`, `cli/deciding._on_ingest`).

- `ingest_questions`: a durable identity, a subject by kind and identities (`part`, `claim`, `challenge`, `request`), a `subject_key` unique in the run, the prompt, why it cannot be established, what stays unknown without it, scopes, a priority by rule.
- `ingest_decisions`: a row a revision. The latest is in force; the rest are kept.
- `relay ingest questions derive` makes one question for each part of a behaviour where a document says otherwise than what is inferred: one a part, whatever claims conflict under it. `relay ingest ask TEXT... --about CLAIM` is taken only of a claim that is disputed or asserted unknown.
- `relay ingest answer QUESTION (--text | --defer | --unknown | --not-applicable) [--intended CLAIM]` is the Product Owner's, through the deciding path. Held to the revision of the decision in force as shown.
- A decision changes no claim and no evidence. For a part, `--intended` names one of the claims in the conflict. The part then shows the decision; where that claim is not one the part is inferred from, it shows "for investigation", with both claims.
- `intended` on a behaviour is unset until a part has such a decision.
- A decision, a derived or asked question, a settled round, a response and an escalation each make a claims revision (causes `decision` and `review`) in the transaction that makes them. `claims.md` gains a Questions section and a Reviews section, only where a run has any.

**Step 2. Codex as a provider of ingestion calls** (`calls.Means.provider`, `approvals.PROVIDERS`, `providers/codex.py`).

- A call's provider is part of its means; admission asks the approval of that provider.
- `CodexAdapter.invoke` calls `on_start` inside the block that ends the process.
- The ingestion caller notes a launch before anything that can fail; the failure path writes `launched_at`.

**Step 3. Reviews** (migration 0066, `ingest/reviews.py`, `calls.Prepared`, stage `review`, reply schema `review/1`).

- `ingest_reviews`, `ingest_review_attempts` (one owed attempt a review), `ingest_review_verdicts`, `ingest_review_items`, `ingest_review_responses`.
- **Selection:** named claims, or by rule: disputed, under an outcome or failure mode, of the architecture kinds; at most 40.
- **Routing** (`reviews.routed`): from the run's `--collaboration`, `counterpart.ingest`, `--with`, and why Codex cannot be had before a launch. A blocked review is recorded as blocked.
- **What is sent** (`reviews.material`): decided before admission. A claim is left out, with the reason, where: it is a person's and was not designated; its originating call was admitted with any file that may not be given to this reviewer now, by path and version; it has no citation; it cites a file that may not be given; it cites the whole of a file over 64 KiB; an earlier reviewer's words about it were of evidence this reviewer may not be given; its response was not designated for this reviewer; or it would take the request past its limit.
- **The request:** instructions, each claim's kind, scope, basis, statement and citations, then each cited file as numbered lines, whole or in windows of twenty lines around what was cited. The working directory is empty. The limit is 512 KiB of the role's instructions, the separator and the briefing as written.
- **An attempt** records its manifest when its call is admitted: claims with a digest of what was sent of each, files with version, lines and digests, what was not sent and why, the reviewer, the decision carried, who designated.
- **Settling** (`reviews.settle`, from `calls.apply` by the call's `reply_schema`): under the project's lock, once. An attempt that is not owed, or of a review no longer open, keeps its reply and settles nothing. One verdict a claim; none, or two, is recorded as that. A challenge needs a citation found in what the round supplied and both texts. A challenge of a claim already challenged is `maintain`. An `accept` of a claim with a responded item closes the item.
- **Responses** (`reviews.respond`): `concede`, `rebut` or `inform`, by item; replayed by digest; sent on only to the providers named.
- **Rounds:** `review round` when something was responded to, with successors of concessions as claims of their own; `review retry` where the owed attempt's call gave no usable reply; three such attempts end the review as not reviewed. At the limit, and on `review escalate`, each open item becomes one question.
- **Informed reviews:** `--informed-by DECISION`, taken only of this project, this run and the escalation of the one claim named.
- **Standing** (`reviews.standing`): derived per claim and review, with by whom.

**Step 4. Commands and the guide.** `relay ingest review [round | retry | respond | escalate]`, `relay ingest reviews`. `_reviewers` builds each provider's means on this host or says why it cannot be had: a billed-per-call variable set, no client, no stated policy for the host, no boundary pass, no approval. `USAGE.md` has two sections.

## Tests

`test_ingest_questions.py` (4), `test_ingest_reviews.py` (10), one added to `test_codex_adapter.py`.

- The VAT conflict: derived once; answered with `--intended`; for investigation; nothing of the claims changed; versioned and regenerated the same; two corrections from one view; `--unknown` after.
- One part with three claims in conflict; both orders of confirmation.
- What can be asked, and every refusal of an answer.
- Through the commands, each a new process: derive, list, answer with the passphrase and its preview, a correction, ask.
- A Codex stand-in given the claims and their evidence in the request, with an empty directory; accept, challenge, a refused challenge, no verdict, two verdicts, an uncited claim.
- Rebuttal accepted; concession with a successor; request informed; the limit; escalation to one question; the answer; an informed review, and the refusals of a wrong decision.
- Routing, as a table and through reviews: blocked, fallen back, a `claude` run.
- Disclosure: a statement quoting a working file while citing a committed one; a person's claim; a response without designation.
- A failed attempt, a retry by Claude, three failures, and Claude refused where Codex is required.
- A paid reply after a crash: applied once by the next command, then two finishers.
- A reply for a round no longer owed.
- A launch recorded where noting it failed, through ingestion and the real Codex adapter.
- A large file in windows; the limit to the byte, agreeing with the manifest.
- Through `relay ingest review --with codex`, the real adapter and a stand-in executable: blocked before it can be had; a line only in the cited source reaching the client's stdin; the challenge citing it; respond; escalate.

## Deliberate breakage

Nineteen guards broken one at a time. Seventeen were caught at once. Two survived:

- That `--intended` names one of the claims in the conflict: the tests only tried it on a question about a claim, where another check refuses first. A test now names a recorded claim that is not in the conflict.
- That a call sends no review request past its limit: `material` keeps a request within it before a call is made, so nothing reached the check in the call itself. A test now hands the call a prepared request over the limit.

Both are now caught.

## Where this departs from the contract

- **The requirement is read when a review is made and when a round is asked for,** not again inside the admitting transaction.
- **A successor is named by a concession** as a claim already recorded. Nothing checks that it proposes to supersede the conceded claim.
- **Counterevidence is kept with its item,** as path, lines and version. It is not a row of the claims' evidence table.
- **A response's citations are checked for a path the run can show,** and not for their lines.
- **`counterpart.ingest` has no command.** It is a setting of the installation.
- **The Codex reviewer's model** is `profiles.counterpart-reviewer.codex_model`, by default the one this installation's counterpart is.

## What I know is thin

- **No real provider has run any of this.** What a model does with the review briefing is untried.
- **A retry waiting for the earlier provider's end** rests on I-3's admission and is not driven here.
- **The windows of a large file** are tested for one citation.
- **A claim's origin is its proposal's call.** A claim a person handed in that quotes a model's earlier words is a person's.
- **The Claude reviewer's path through the command** is not driven with a stand-in executable; Codex's is.
- **Ingest questions are not in `relay inbox`. AC-03 is not closed.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-6 as built), saying for each finding whether a real entry point can reach it.
