# Relay Ingest, slice I-6: fixes after the second review as built

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-6-astra-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice as built (D-8). What your reply leaves open I fix where a real entry point reaches it, without a further round, and record the rest as reservations.

All nine findings are taken.

**I-6-B2.1. An earlier round's words are held to the approval as it is now, whoever reviews.** For every earlier item, on every round and for the same provider too: every file its attempt was supplied must be one this reviewer may be given now, in that version, and every claim that attempt held must pass its author's scope now. Only then, for another provider, come the checks of designation: nothing designated for the earlier reviewer alone, and no response it was shown that was not designated for this one. Test: Codex is given a person's claim and a claim of a working file, quotes the working file in challenging the first, and the approval then narrows: round two sends Codex nothing of it.

**I-6-B2.2. Redaction is of the words as written.** Text is redacted first and put on one line after. A decision's text is stored as it was typed, no longer with its spaces collapsed, which had made a known value unmatchable before it reached the redactor. The manifest records the decision's identity and revision with the text as it was sent. Test: a known value with two spaces in it, in the request and in the stored manifest.

**I-6-B2.3. Attempt numbers are allocated with the review's row held.** An attempt, with a call or without, takes the next number of its round in the transaction that records it. A successor becomes a claim of the review in the transaction that admits the attempt that sends it, and not before. Test: a round asked of Claude that could send nothing, then of Codex.

**I-6-B2.4. Exhaustion is found from what is durable.** `reviews.recovered` ends each open review whose owed round has three attempts whose calls ended with no usable reply. It runs after an attempt, and in `calls.recover`, which every `discover` and `discover --finish` run. Test: the caller lost after the third call; recovery of the run ends the review once, with three calls on the account.

**I-6-B2.5. A challenge after a request is a challenge.** `maintain` is substituted only where a challenge of the claim was shown. A challenge raised on reading the answer to a request is an item of its own, with its counterevidence, and the request is `informed` where its response was the one shown.

**I-6-B2.6. One order of locks.** Admission takes the ingest lock before the run's row, as `forget` does.

**I-6-B2.7. A manifest of the earlier form is read.** An item listed by identity alone is taken as shown with a response that cannot be established: its verdict is kept and no response is credited with it. Test: a reply recorded, its manifest put in the earlier form, the reply applied.

**I-6-B2.8. A citation's shape is checked first.** A path that is not text, a line that is not an integer (a boolean is not one), or lines that are not a pair, is that response's refusal. Information, like a rebuttal, cites the lines it rests on. Test: three malformed forms beside a valid sibling.

**I-6-B2.9. A question is recorded under the lock.** The commands take the project's lock before reading the run. Test: two questions asked at once of two claims, both kept, under revisions of their own.

## Tests and breakage

Four tests added, two extended. Nine of the new guards broken one at a time. Eight were caught at once. One survived, that information cites lines: the tests had tried the empty citation only on a rebuttal. A test now tries it on information, and the breakage is caught.

## What I know is thin

- **The lock order is not driven by a test.** `review` against `forget` is not raced.
- **A decision's text is kept as typed from now on.** Decisions recorded before this have their spaces collapsed.
- **Claim statements are still normalised when a claim is recorded,** as I-2 does: a known value with a run of spaces in a statement is not matched as the secret it was.
- **Exhaustion is found when a command next touches the run.** Nothing looks by itself.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-6 as built), saying for each finding whether a real entry point can reach it. This is the last round for the slice.
