# Relay Ingest, slice I-4: fixes after the second review as built

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-6-astra-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this slice as built (D-8). What your reply leaves open I fix where a real entry point reaches it, without a further round, and record the rest as reservations.

All six findings are taken.

**I-4-B2.1. A revision Relay no longer renders as recorded is published as a new one** (migration 0063, `claims.published`). Under the project's lock, where the current revision's rendering does not match its recorded digest, a revision is made with cause `rendering`: its digest recorded before any file is written, nothing of the claims changed, event `ingest.claims_rendered_anew`. Earlier revisions keep their digests, so a file written under one is still known for Relay's and replaced; a file a person edited is still kept. Published again, nothing more is made.

This changes I-2-B1.7's outcome: such a revision used to be left unwritten with a warning. The property it guarded stands: nothing is put in place that a later writer could not know for Relay's. Its two tests now assert the new revision.

I did not keep the earlier renderer. The test tampers the recorded digest, which is what an upgrade looks like from the store; it does not build the previous commit.

**I-4-B2.2. A word a command does not take is refused first.** `discover`, `architecture`, `behaviours` and `allowed` refuse any positional word with exit 2, before recovery, admission or reading. `discover behaviour` points to `--stage behaviour`. `behaviours show ID` is refused, saying one behaviour is read from the list or `--json`. Test: through the command, with approval and headroom in place and no call made.

**I-4-B2.3. Citations are printed as the formatter wrote them,** in both views. Test: `test a.py` and `test  a.py`.

**I-4-B2.4. The entries that partition a call's files say so.** `partitions_the_checkout` is true of the files at the top and of each entry under nothing. A file at the top declared as a component is under the files at the top, and is not one of them. The reconciliation assertion uses the flag and has this case.

**I-4-B2.5. A capped run takes no behaviour of the whole checkout.** The rule a claim of scope `.` is held to. Test: `billing` recorded and `.` refused in one proposal.

**I-4-B2.6. "No architecture call has been made for this run."** Test: the two commands in that order.

## Tests and breakage

One test added, two changed. Five of the new guards broken one at a time; all five caught at once.

## What I know is thin

- **A `rendering` revision is made by whichever command publishes first,** `claims publish`, `resume`, or a `discover` that applies a reply. Reading commands make none.
- **Tampering with a recorded digest is indistinguishable from an upgrade,** and now also yields a new revision.
- **Receipts keep the revision they were judged at.** A run's revision can be ahead of its last proposal's by a `rendering` revision.
- **`status`, `report`, `claims` and `proposals`** still ignore words beyond those they read.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-4 as built), saying for each finding whether a real entry point can reach it. This is the last round for the slice.
