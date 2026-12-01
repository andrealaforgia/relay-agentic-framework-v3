# Slice 5, step 1: the record

Provenance: written by Claude (Opus 5.5) on 2026-12-01 after `round-7-astra-step-1-review-3.md`, the third and last review of this step (D-8). Not sent for review. All five findings of the last round are reachable and are fixed here without a further round. What remains is recorded as reservations.

## The last round's findings, fixed

**S5-S1-3.1: a successor handling an entry due for burial.**

- Each handling now begins with a row in `handling_attempts` (migration 0038), named by the identity its failure would have.
- It is resolved by succeeding, or by its failure being recorded in the same transaction as the failure.
- A worker that reads an entry whose handling by another live worker is unresolved leaves it unacknowledged to that worker, and handles nothing.
- A worker that is stopped rather than failing resolves its attempt as it goes. One that is gone holds nothing.

Tests:

- the third failure's record rolled back, then a second worker reclaims before the first settles: it leaves the entry, the first buries it on settling, and the second then only acknowledges it;
- a gone worker's unresolved attempt does not hold the entry.

**S5-S1-3.2: migration drift.** 0037 is restored byte for byte to what `4b07119` recorded (`72697906…`). `grant_proposed` and `handling_attempts` are in 0038, and both are pinned.

**S5-S1-3.3: the grant a deferred give-back finds.** A grant owed back is kept with the identity of the failure that held it. When the give-back goes through, the grant it found is written to that failure, or to the failure still waiting to be written. Nothing is counted. Test: a claim's answer lost and the first give-back failing; after settling, the failure names the held grant.

**S5-S1-3.4: a boolean version.** The version must be an `int` equal to this build's. The routing test has `true` among its cases.

**S5-S1-3.5: a previous consumer's name.** It is kept twice. Its bytes are always recorded, as hex (`previous_consumer_hex`). Its text is recorded only when it is text with no control character, and is null otherwise. Test, three names: a byte that is not text, a NUL, and the four characters `\xff`, which are kept apart from the byte.

## Deliberate breakage

Nine breakages of these fixes. Eight were caught at once. The ninth, a successful handling left unresolved, was caught once a test checked that success resolves it.

## Reservations

- **A failure that dies with its worker is lost.** A worker that stops, or dies, before it has written again a failure it could not record leaves the entry to the next reader with that failure uncounted, as a crash's would be. The count can then fall short by one per such death. The rows of a gone worker's attempts are kept, so its unresolved handlings can be read.
- **An entry left to a live worker** is reclaimed and left again by others every five minutes, until that worker settles or dies. That is visible as a pending entry, not on the ledger.
- **The step has had three rounds and was not accepted.** This round's fixes are not reviewed.
- **Recovery from 0037 as first shipped is tested on the latest schema.** The test inserts three failures and no burial. 0038 adds nullable columns and a table, and changes no row 0037 wrote.
