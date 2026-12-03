# Relay Ingest, slice I-6: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not sent for review: the design had its three rounds (D-8). **The design was not accepted.** It was challenged in each round: eight findings, seven, then six. All were taken. This settles the six of `round-3-astra-design-review-3.md`, and that settlement is not reviewed. It is what slice I-6 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra would keep: evidence on stdin; a manifest per attempt; one intent decision per part of a behaviour; AC-03 left open through publication.

## Settled

**I-6-R3.1. The run's mode is kept.**

| The run's `--collaboration` | Reviewer |
| --- | --- |
| `claude` | Claude, in an independent session. Never Codex unasked. |
| `auto` | Codex if it is available before launch; otherwise Claude, saying so. |
| `claude,codex` | Codex. Required. |

- `counterpart.ingest: required` on the installation makes Codex required for every run. With a run made as `claude`, that is a conflict: `review` refuses before admission, naming both.
- `--with codex`: Codex, or a refusal saying why. `--with claude`: refused where Codex is required.

Test: both providers approved and available, a `claude` run: the Claude stand-in receives the request and the Codex stand-in nothing.

**I-6-R3.2. Disclosure provenance is carried through the conversation.**

- **A reviewer's own text** (a challenge, a request, what would resolve it) has as its scope everything its attempt's manifest supplied. It is sent on only to a reviewer that may be given all of that. Where it may not be, the item's claim is left out of the round, as not reviewable under this approval.
- **A person's text is sent only by designation.** A person's claim, response, information or decision goes to a provider only where a command said so for that provider: `--send-to PROVIDER` on `review respond`, `--send-authored` on `review` for the person-authored claims it selects, and `--informed-by DECISION` with the reviewer it is run for. Each designation is recorded with who gave it. Without one, the text is recorded and stays where it is, and the command says what was not sent.
- "The run kept no working versions" permits nothing. Forgetting kept bytes changes no scope: a call's scope is what it was admitted with, as recorded.

Tests, against the receiving executable's stdin: a challenge quoting another claim's evidence, after a switch of provider; a person's response with and without designation, on a commit-only run.

**I-6-R3.3. A retry waits for the earlier provider's end; three unusable attempts end the round.**

- Admission's guarantee stands: no attempt is admitted while an earlier call of the run has its provider's end owed. `retry` is refused until recovery has established it, and says so.
- After three attempts with no usable reply, the round is **not reviewed**, durably, and the review ends as `not reviewed: no usable reply in three attempts`. Items open from earlier rounds are escalated then, each to its one question. On a first round there are none, and every claim of the review stays not reviewed.

Tests: recovery while the first provider's end is not known; a retry after it is; exhaustion with no verdict.

**I-6-R3.4. A launch is recorded even where its callback fails.** In the ingestion caller, the fact of a launch is noted before anything that can fail is attempted, and the failure path writes it. Driven through ingestion and the real Codex adapter with a stand-in executable: the process is ended, `launched_at` is set, and there is one charge.

**I-6-R3.5. The review's limit is on the bytes the adapter writes.** A review request is not held to the 64 KiB of an architecture briefing. Its limit is 512 KiB of what is written to the provider: the role definition, the separator and the briefing, encoded. The manifest records which claims fitted, decided by that same encoding. Tests: a request above 64 KiB that reaches the reviewer; one at the last byte, agreeing with its manifest.

**I-6-R3.6. An informed review is bound to the decision it discloses.** `--informed-by DECISION` is taken only where the decision is of this project and run, and of the question that the named claim's escalation made. The manifest records the decision's revision and the text as sent. A later correction changes no manifest. A claim then shows together: the earlier escalation, the owner's current answer, and any verdict under the informed review. Tests: a decision of another project; an unrelated decision of the same run; a correction after admission.

## Steps

1. **Questions and decisions:** the store; subjects; `questions derive`, `ask`, `answer`; intent decided of a part; claims revisions by cause `decision`; the views.
2. **Codex as a provider of ingestion calls:** the provider in a call's means; approvals; the adapter's callback; the launch fact; routing by the run's mode and `counterpart.ingest`.
3. **Reviews:** selection and what may be sent; the request and its limit; attempts and manifests; verdicts, counterevidence, challenges and requests; responses; rounds, retry, the cap, exhaustion, escalation; informed reviews; claims revisions by cause `review`.
4. **Views and the guide:** `relay ingest review`, `reviews`, `questions`; `claims.md`; `status`; `USAGE.md`.

## Reservations carried from the design

- **The design was not accepted.**
- **AC-03 is not closed here.** The live views show the confirmed rule, the contrary implementation and the marker; that they survive publication is the publishing slice's.
- **A reviewer sees the evidence its claims cite, in windows for a large file, and nothing else.**
- **A claim from a call that was given anything the reviewer may not be given is not reviewable by it.** Uncited claims, and claims citing the whole of a large file, are never reviewed.
- **A person's text goes nowhere without a designation,** and Relay cannot know what a person quoted.
- **`counterpart.ingest` is the installation's.**
- **Independence is by what a reviewer is given.** Nothing checks the model.
- **No model writes responses or questions. Ingest questions are not in `relay inbox`.**
- **Codex's calls have no price.**
- **No real provider has run I-3, I-4 or this.**
