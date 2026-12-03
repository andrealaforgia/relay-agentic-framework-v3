# Relay Ingest, slice I-6: independent review, and questions (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All seven findings are taken. Versions 1 and 2 stand except where these change them. You would keep evidence on stdin, the immutable round manifest, the separate decision history and AC-03 left open; they stay.

## I-6-R2.1. Text is sent by what its author had been given

A claim's citations say what it cites, not where its words came from. So every text that would be sent has a **disclosure scope**, and is sent only if all of that scope may be given to the reviewing provider now.

- **Text from an ingestion call** (a claim it proposed): its scope is every file that call was admitted with, as `ingest_call_files` records them, each by the version given. If any of them may not be given to the reviewer now (a working version, under an approval that does not cover uncommitted source; a file since made sensitive), the claim is not sent. It is listed as **not reviewable under this approval: its author was given more than this reviewer may be**.
- **Text from a person** (an operator's claim, a response, information, a decision handed to a reviewer): Relay cannot know what a person read. Its scope is taken to be the run's working versions. It is sent only where the run kept none, or the reviewer's approval covers uncommitted source. Otherwise it is not sent, and the command says so and what would let it be: `relay ingest allow PROVIDER --with-uncommitted`.
- The redactor still passes over everything sent.

Tests: withheld text in a statement whose only citation is an eligible committed file, on the first round and in a rebuttal; the actual stdin holds none of it.

## I-6-R2.2. What can be reviewed, decided before admission

- **A claim with no citation is not sent.** There is no primary evidence to review it against. It is listed as that. Only a claim whose evidence was supplied can be `accepted by a reviewer`.
- **A citation of a whole file:** a file of at most 64 KiB is given whole. A larger one has no range to window: the claim is not sent, listed as citing the whole of a file larger than a round gives.
- **A working version** is numbered against the bytes the run kept of it, and the manifest names that version by its content identity. A claim citing a working version whose kept bytes were forgotten is not sent.
- **The ceiling is on the request as it is sent:** 512 KiB of the encoded briefing, with line numbers, statements and responses. Claims are added in order until the next would pass it; the rest are listed as beyond the round's bounds.

Tests: an uncited claim; a large whole-file citation; a working file with a line inserted since the commit.

## I-6-R2.3. A round has attempts, and only the owed attempt settles it

- **An attempt** is one call with its own manifest, which names its reviewer. A round has one owed attempt at a time.
- **The cap is on rounds settled,** by a reply applied. An attempt that gave no usable reply settles nothing and consumes none of the cap. It consumed one of the run's calls. A round has at most three attempts.
- **A retry** is explicit: `relay ingest review retry REVIEW [--with claude]`, allowed where the owed attempt's call ended with no usable reply or its end is not known. It makes a new attempt, which is then the owed one. `--with claude` is refused where Codex is required (I-6-R2.4).
- A reply that arrives for an attempt no longer owed is recorded with its charge and settles nothing.

Test: a Codex attempt that fails after launch, an authorised Claude retry, and the Codex reply arriving late. Two launches in the account; one set of verdicts, the retry's.

## I-6-R2.4. What decides who reviews

There is no per-project counterpart policy in Relay, and I wrongly called slice 4's one. Slice 4's setting, `counterpart.roadmap`, is the installation's and is of roadmap reviews; ingest does not read it.

- **The requirement** is `required` if the installation's new setting `counterpart.ingest` is `required`, or the run was made with `--collaboration claude,codex`. Otherwise it is `optional`. `counterpart.ingest` is `optional` by default. It is the installation's: every project on it has the same.
- **`--with codex`:** Codex, or a refusal saying why it could not be had. Never Claude.
- **`--with claude`:** refused where the requirement is `required`. Otherwise Claude in an independent session.
- **Neither:** Codex if it is available before launch; otherwise, where optional, Claude, saying so; where required, blocked.
- The requirement is read again in the admitting transaction. If it has become `required` and the attempt is Claude's, it is not admitted.

## I-6-R2.5. The Codex adapter's launch callback is inside its protected lifetime

`CodexAdapter.invoke` is changed so that `on_start` is called inside the block that ends the process however it is left, as the Claude adapter's was in I-3. Test, through the real adapter and a stand-in executable: a callback that raises; the process is ended, and the call's account says a launch occurred.

## I-6-R2.6. What answering an escalation settles

An escalated challenge or request has one question. Its answer changes the question and the item, and never the reviewer's verdicts.

- **Answered with text:** the question is `answered`. The item is `answered by the Product Owner`, with the decision. The claim's standing is `escalated: answered by the Product Owner, not accepted by a reviewer`.
- **Deferred, unknown or not applicable:** the question says so, the item stays `escalated`, and it is listed as outstanding.
- **To take an answer back to a reviewer:** `relay ingest review --claim CLAIM --informed-by DECISION` makes a new review of that claim, whose first round carries the decision as information, under I-6-R2.1's rule for a person's text. Only a verdict of `accept` in it makes the claim accepted by a reviewer. The earlier review stays as it ended.
- Read after a restart, a claim shows together: the question, the decision in force, and its standing in each review.

## I-6-R2.7. Intent is decided of a part, once

- The subject of a conflict question is **the part** of the behaviour: one question a part, whatever number of claims under it conflict. It lists every claim under the part that an inferring claim and a document's are in conflict over.
- `--intended CLAIM` names one of them. The decision in force for the part is its latest; its preview is bound to the part's decision revision. Two confirmations for one part cannot both take: the second is stale.
- `--unknown` on the part's question replaces the choice, and the view says intended is not known, by the later decision, and what the earlier one named.
- The live view and `claims.md` say, of each part, which rule governs it by decision, if any, and show every claim in the conflict.

Test: one implementation claim and two document claims under one part; both orders of confirmation; then `--unknown`.

## Steps

As version 1, with the Codex adapter's change in step 2.

## What I know is thin

- **A person's text is held to one rule,** about uncommitted source. Relay cannot know what else a person quoted.
- **A claim from a call that was given any working file is not reviewable by a provider whose approval excludes them,** however little of it came from those files.
- **Uncited claims, and claims citing the whole of a large file, are never reviewed.**
- **`counterpart.ingest` is the installation's.** Two projects cannot differ.
- **Taking a decision back to a reviewer is a new review,** and the old one stays escalated.
- **No model writes responses or questions. Ingest questions are not in `relay inbox`.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-6 design). This is the last round for the design.
