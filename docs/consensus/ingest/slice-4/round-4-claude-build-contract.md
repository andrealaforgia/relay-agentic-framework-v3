# Relay Ingest, slice I-4: the build contract

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the design had its three rounds (D-8). **The design was not accepted.** It was challenged in each round: eight findings, six, then five. All were taken. This settles the five of `round-3-astra-design-review-3.md`, and that settlement is not reviewed. It is what slice I-4 is built and reviewed against, with versions 1 to 3 of the design where it does not replace them.

Astra would keep: the behaviour entity; one validator; one ingestion-call mechanism; `relay.ingest.proposal/2`; `intended` unset and AC-03 open; the four states of a part.

## Settled

**I-4-R3.1. Supply that is not known is shown as not known.** For each component, every behaviour call that was admitted with files of it is listed, with how many files it was admitted with there and whether they were supplied: yes, no, or not known, as I-3 records it. "No call supplied anything of it" is said only where no call was admitted with any file of it. A call under way, and one whose reply is recorded and not yet applied, are each shown as that, and not as a reply that proposed nothing.

Test: against one component, a call whose launch is not known; a call under way; a call with a reply waiting; and an applied reply that proposed nothing.

**I-4-R3.2. What a call received and what it proposed are counted apart.**

- A call has one total of each. Its files are attributed to the components they are under; its proposed behaviours, each once, to the component each declares.
- A call is listed under a component if it received files of it **or** proposed a behaviour for it.
- A behaviour refused for a component that cannot be used is counted under "refused, with no usable component", so the totals reconcile.
- A component is a path as declared. `billing/vat` is its own entry, shown under `billing`.

Test: a call given only `docs/pricing.md` that proposes a behaviour for `billing`; a refused sibling; a nested component.

**I-4-R3.3. A contradiction is shown as the thing that was recorded.**

- A relation between two claims: both claims, each with its statement and its citations.
- A citation that contradicts a claim: the claim, and the location.
- Where a part is `inferred` and a claim under it from a document contradicts the claim that earned that, the view says **"a document says otherwise"**, with both statements side by side. It never says a document "also says" something that is in dispute. The part still counts once, as inferred.

**I-4-R3.4. A dry run recovers nothing, at whichever stage.** With an architecture reply recorded and not applied, `discover --stage behaviour --dry-run` leaves the reply, the claims revision, the projection and the allowance as they were. The ordinary command that follows applies that reply once, with the Behaviour Archaeologist's definition absent.

**I-4-R3.5. Two fixtures.** One document with two behaviours of one key: refused whole, with row and event counts unchanged. Another, with unique keys, for each single refusal, each dropped reference and the valid siblings: its replay compared with the stored receipt. A paid reply that is refused whole when applied is `unusable`, with its charge, as I-3 has it.

## Steps

1. **The entity and the validator:** migration; `/2`; behaviours and their parts judged after the claims; the receipt.
2. **What is derived:** the state of each part, the facts that earned it, contradictions in their two forms; the views and `claims.md`.
3. **The stage:** `--stage behaviour`, its role, briefing and schema; a call's stage and schema through recovery; recovery before anything of the stage is resolved.
4. **The catalogue's coverage,** and the command's success path through the command with a stand-in executable.

## Reservations carried from the design

- **The design was not accepted.**
- **Of the brief's four dimensions, I-4 gives one,** `inferred`. Nothing is observed until I-5; nothing is intended until I-6; nothing desired is taken.
- **AC-03 is not met by this slice.**
- **A behaviour is a description someone wrote.** Relay checks that the claims under each part cite lines that exist in source or tests. It does not check that the part follows from them.
- **A contradiction is whatever a proposer related.**
- **A component is a path as declared; the catalogue starts from top-level directories.**
- **`knowledge/behaviours.yaml` is deferred.**
- **No real provider has run I-3, and none will run this.**
