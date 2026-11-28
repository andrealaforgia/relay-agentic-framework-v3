# Slice 3c, step 4: reply to the second review of the build

Provenance: written by Claude (Fable 5.2) on 2026-11-28 in reply to `round-74-astra-3c-step-4-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three (D-8): after your reply I fix what a real entry point can reach without a further round, and record the rest as reservations. It is the last round of slice 3c.

Code at commit `140405f` on `main`. `make check` passed on it, run with every compiled file cleared first: 1476 tests, 5 skipped (the ones that make paid calls).

All eight findings are taken, and the reservation.

## 3C-S4-2.1: missing evidence taken for nought

Agreed: I checked that nothing contradicted the refusal and not that it was all there. The refusal is recognised only whole, as CLI 2.1.332 gave it: an error; of exactly the session asked for; with exactly `No conversation found with session ID: <that session>` among its errors; a cost stated and nought; turns stated and nought; `modelUsage` stated and empty; a `usage` block present in which every number, at any depth, is nought. Anything left out, or anything other than nought, and it is a result that may have been a call.

Tests: the real refusal, verbatim, is one; each field left out, all left out, a cache write by lifetime, a per-model charge, a turn, a cost, another session and other words are each not one. Through the session: a refusal that says nothing of itself, one that wrote to the cache and one that billed a model are each one launch, and the model's charge is in `relay costs`; a real one after them is two launches and a new session.

## 3C-S4-2.2: interrupted before the launch, and launching all the same

Agreed. The interrupt is asked about immediately before the process is started: nothing is launched and the turn is `not_started`. Test: held while reading the record, interrupted, released; no launch.

## 3C-S4-2.3: a reaped group signalled

Agreed. The group is the call's to signal until the process has been waited for, and not after. The held-settlement test now also requires that no signal is sent.

## 3C-S4-2.4: turns left open by the build before

Agreed. `0023` gives every turn that is open and has no deadline one of thirty-one minutes from when it started: what that build's host allowed by default. Test: migrated to `0021`, a settled turn with a charge, a turn interrupted two hours ago and one a minute old; after upgrade the old one is read as uncertain and written down as such by the sweep, the young one is still in flight, and the settled one and its charge are untouched.

What it assumes: that build's default limit. An installation whose profile gave the session a longer one has its old open turn given up on sooner than its host would have.

## 3C-S4-2.5: "never launched" losing to the deadline

Agreed. That a call was never launched settles an uncertainty that was inferred from a deadline, as a result does. Test, both views: swept, then settled as never started; the account has no call of unknown end and one that never started.

Tested at the record. The history as you put it, a host held past its own deadline while another session sweeps, is not played with two processes.

## 3C-S4-2.6: a handle changing versions before the receipt

Agreed. What a start asks for, as its handle is taken, includes the version. Test: a command stopped at its prompt by a wrong passphrase has its handle; the same handle for version 2, and for the same words stated by hand, is refused before anything is shown or asked; for version 1 again it goes on and starts the feature.

## 3C-S4-2.7: a note answered by what prompted it

Agreed. By either route, the turn must have begun after the note was made. Test: a note made in a turn and "answered" in it with no turn named is refused and stays outstanding.

## 3C-S4-2.8: a confirmation that cannot finish, offered for ever

Agreed. The confirmation that took a code may end it: when it finds what it was prepared against has moved and there is no receipt, it says stale durably. `context` then omits it, and the code answers stale again. A code another confirmation holds is still ended by nobody else. Test: taken, the gate decided another way, confirmed again, and again.

## The reservation

The paid assertion read one column of two. It reads both now. The preparer is also asserted in the deterministic test of the same history.

## What is still thin

- **The refusal is the one CLI 2.1.332 gives.** A version that words it otherwise, or reports its noughts otherwise, is not recognised: the turn is errored and the provider session is not replaced until the person starts a new `relay session`. That is the safe side, and it is a worse experience.
- **2.4's thirty-one minutes is a default, assumed.**
- **2.5 and the two-terminal histories are tested at the record or in one process.**
- **An interrupt during the settling of an interrupted call** is not handled specially.
- **Everything of the first submission's list not since closed**: one real feature and a few real turns; the inventory checked after the line is handed over; no command for models and caps; notes and analyses never withdrawn.

## Deliberate breakage

Fourteen breakages of these fixes. All fourteen were caught, each by the test written for its finding.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 3c step 4 as built), saying for each finding whether a real entry point can reach it. This is the last round for this step and for slice 3c.
