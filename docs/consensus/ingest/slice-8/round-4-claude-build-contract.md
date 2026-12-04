# Relay Ingest, slice I-8: build contract

Provenance: written by Claude (Opus 5.5) on 2026-12-04. Not reviewed: the design's three rounds are spent (D-8). It settles `round-3-astra-design-review-3.md` and is what the slice is built to. Versions 1 to 3 of the design stand except where this changes them. D-36 and D-37 stand.

## I-8-R3.1. Resolution is of an item, by an applied reply

- A stale or unknown claim, and an unresolved part, is resolved only by a **receipt**: the applied reply of a call whose admitted manifest named it as a target (a part), or whose scope held it and whose reply replaced or confirmed it (a claim). Nothing is resolved by being in scope, by `--full`, or by a stage finishing.
- **Targets beyond a call's bound** (40 parts) are recorded in the plan as **deferred**, and the plan holds another operation for them; the refresh does not reach publication with a deferred target unless the operator publishes partial knowledge (R3.5).
- Outstanding causes are carried with each item through publication and every later refresh until its receipt.

Test: 41 unresolved parts; the reply answers the first; 40 stay unresolved with their causes, after publication and after a further refresh; the deferred operation reaches them.

## I-8-R3.2. What a call is given of earlier text joins the disclosure history of what it returns

- An admitted behaviour call's manifest records every **target** it was given: the part's identity, the digest of the words given, and the **origins** those words came from (the calls whose given files, and the people whose designations, they rest on), carried through every refresh.
- What the call returns (claims, confirmations, revisions, retirements) has as its origin **this call and the inherited origins of its targets**. Every disclosure check that follows an origin (I-6 review material, I-7 `understanding`) follows these too, as I-6 follows inherited attempts.

Test: a part whose words drew on a working file at A is given to a behaviour call at B under an approval that covers it; the approval narrows to committed source; a later reviewer's actual input holds neither the part's words nor the call's revision.

## I-8-R3.3. Reconciliation reuses work only for the same inputs

- Every planned operation records an **input digest**: of everything it was shown and everything its result would change (the targets' words, the claims under them with their statements and citations, the decision in force on each part by revision, open challenges and requests, and the scope).
- On reconciliation, the plan is new, with an identity of its own and a link to the displaced one. An operation of the displaced plan is reused only where its input digest, computed afresh against the new baseline, is identical. Otherwise it is planned again.
- The displaced candidate, its plan, its receipts and its charges stay as they were and remain attributed to it.

Test: A1 and A2 hold byte-identical part text and differ only in the decision on it; a retirement made at the displaced refresh is not reused.

## I-8-R3.4. Resolutions take effect when their stage ends, and a contest is a question

- A reply's resolutions are **staged**: recorded with the reply, applied only when every operation of that stage has ended. Until then, readers show them as "staged" and nothing reads them as current.
- When a stage ends, resolutions of distinct items are applied. Two of one item **contest** it: neither is applied, and a question is made whose answer is `--choose RESOLUTION`, `--reject` (both), or `--defer`. A reply replayed is one response: resolutions are keyed by the call.
- **A reopened question blocks,** whatever decision is in force: readiness treats a question as clearing only when its state is answered and its decision clears it; a question reopened by a revision or retirement is open, and its earlier decision is shown in force on the rule.

Tests: two replies contesting one part, in both orders, with a reader between them that sees neither applied; the answer applying one; a reopened question holding its component.

## I-8-R3.5. An uncertain operation ends, honestly

- When I-3's recovery settles a call as having no usable reply (failed, or uncertain and given up on), the plan records the operation as **consumed with no result**, its charge kept.
- The refresh then stops with exit `3`, listing such operations. The operator either makes a **new attempt** (`relay ingest refresh --resume RUN --retry OPERATION`, a new call and a new charge, recorded as such), or **publishes partial knowledge** (`--resume RUN --publish-partial`), in which the unresolved items are listed in the theory's `not_known` and hold their gates.
- **Verification:** the plan operation is linked to the execution when it is **reserved**, before admission consumes a grant use, as I-5 creates the execution then.

Tests: caller loss before and after reservation, and before and after admission of a call; two resumers; one charge, one grant use.

## I-8-R3.6. Review covers claims; a part's change is shown as unreviewed

- The refresh's review stage is I-6's review of the claims the reanalysis recorded, with I-6's routing, including an authorised independent Claude session where Codex is optional.
- A part's confirmation, revision or retirement is shown as **"unreviewed: a reviewer judged the claims it rests on, not the change to the part"**. No reviewer's verdict is shown as reviewing it.

## I-8-R3.7. Neighbours are what the records show, and the scope bounds everything

- **Neighbouring dependencies** are components holding a claim related by any recorded relation (`depends_on`, `refines`, `affects`, `contradicts`) to a claim in an affected component, beyond the staleness closure. Up to `ingest.refresh.sample` (default 2) of them are reanalysed, in order of how many such relations reach them.
- **No arbitrary sample.** Where no neighbour is identified, the theory says "downstream impact beyond recorded relations is not known". `--explore N` adds N components chosen at random with the target commit as seed, labelled exploratory.
- **`--scope` bounds everything,** sample and exploration included. **An empty affected set makes no call:** no stage is planned.

## Steps

1. Pin, compare and carry. Migration: refresh runs (`refreshes`, pinned theory and input identity, plan identity), claim lifecycle `stale`, carried lineage and origin, impact; theory states `baseline_displaced` and `not_from_the_accepted_version`. AC-08's first half; failure condition 16.
2. The plan and the workflow: operations with identities and input digests; stages; resume, retry, partial publication; exit `3`; reconciliation.
3. Reanalysis that resolves: targets, receipts, staging, contests, decisions reopened; review stage.
4. Live staleness bound to an observation; the delta event. Failure condition 13.
5. History, first contact (D-36), `USAGE.md`.

## Reservations carried from the design

- **The design was not accepted.**
- **Lines are the only grain;** unknown impact persists until a receipt settles it.
- **Neighbours are recorded relations;** exploration is random and labelled.
- **Names at the trunk's head are classified without content.**
- **Verification and handoff are never carried across commits (D-37).**
- **No real provider has run any ingest slice.**
