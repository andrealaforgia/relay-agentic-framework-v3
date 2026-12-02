# Relay Ingest, slice I-4: behaviour discovery (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design. Everything here was built and tested on a stand-in provider: no real provider has run any of it (D-20).

## What was built

**Step 1. The entity and the validator** (migration 0062, `ingest/behaviours.py`, `ingest/claims.py`).

- `ingest_behaviours`, `ingest_behaviour_parts`, `ingest_behaviour_part_claims`, `ingest_behaviour_refusals`. A part is of a kind (`stimulus`, `precondition`, `outcome`, `failure_mode`) and a position. Claims link to parts, never to a behaviour as a whole. No column holds how a part is known.
- `relay.ingest.proposal/2` may carry `behaviours` beside `claims`. `/1` is read as it was; a `/1` document with a `behaviours` member has it left unread, and its receipt says so.
- One validator. `claims.parse` refuses the whole document for: `behaviours` not a list of objects, more than 200, a key that is not a short storable text, a key used twice. Nothing is written.
- `behaviours.judge` runs inside `claims.record_in`, after the claims are judged. Each behaviour is judged alone. Refused for: a character that cannot be stored; any field Relay does not know (`observed`, `inferred` and the like, with the reason that this is Relay's to derive); capability; component (not a path of the checkout, outside the run's scopes, outside what the call was asked); the shape of parts and references; no outcome or failure mode resting on a recorded claim.
- A reference is `{"key"}` to a claim of the same proposal, or `{"claim"}` to a recorded claim of the run. One that names a refused or absent claim is dropped, the part is kept, and the receipt says which part lost which reference and why.
- The receipt gains `behaviours: {recorded, refused}`. Replay returns the stored receipt. Event `ingest.behaviours_judged`.

**Step 2. What is derived** (`behaviours.shown`, `behaviours.section`).

- A part's state, from the claims under it, by the citation and not by what its author asserted:
  - `inferred`: a claim under it has a checked citation, relationship `supports`, into a file the inventory classified as `source` or `test`.
  - `a document says`: none such, and one into `documentation`.
  - `recorded, with no qualifying source or test citation`: claims, and neither.
  - `nothing recorded under it`.
- Each part carries what earned its state (the claim and the citations), every claim under it with its asserted status and basis, and its contradictions.
- A contradiction is shown in the form recorded: a relation between two claims (both, with statements and citations), or a citation that contradicts a claim (the claim and the location). Each says it is as its proposer reported it.
- `a_document_says_otherwise`: under one part, an inferring claim and a document claim related by `contradicts`, either way. Both statements side by side. A document claim in such a pair is not listed under `a_document_says`.
- Per behaviour: `observed: false`, `intended: null`, `desired: null`, `nothing_was_run: true`, `inferred` as `in full`, `in part` or `no`, counts of parts by state, `disputed`, `conflict`.
- `claims.md` gains a Behaviours section, only where the run has behaviours or refusals of them, so earlier revisions render as they did.

**Step 3. The stage** (`ingest/calls.py`, `cli/ingesting.py`).

- `ingest_calls.stage` may be `behaviour`; `ingest_calls.reply_schema` is recorded at admission (`architecture/1` or `behaviour/1`).
- `Means.stage`. Role `behaviour-archaeologist`, in the Archaeologist's bounds, with definition `alf-atdd-developer`.
- The briefing for the stage adds what a behaviour is, that nothing was run, and not to invent intent. The reply schema has `claims` and `behaviours`, closed, with no field for how anything is known. A reply's references are by key only.
- `apply` builds the proposal by the call's recorded `reply_schema`, whatever is asked later.
- `calls.resume(pool, project, packages, run)`: recovery, and the result of a reply it applied. `relay ingest discover` calls it before it resolves the executable, the definition or the profile of the stage asked for. `--dry-run` does not call it.
- `claims.architecture` lists architecture calls only.

**Step 4. The catalogue** (`behaviours.catalogue`, `relay ingest behaviours [--conflicts] [--disputed]`).

- Components: the top-level directories of the run's paths (`.` for files at the top), and every declared component. A declared path below another entry is its own entry, with `under`.
- Per component, each behaviour call that was admitted with files of it or had a behaviour recorded or refused for it: how it stands (under way; a reply recorded and not yet applied; applied; and the other endings), files admitted of it, supplied `yes`, `no` or `not known`, behaviours recorded for it, behaviours refused for it.
- "No call was admitted with any file of it" only where that is so.
- Per call, totals: files admitted, behaviours recorded, refused, and refused with no usable component.

## Tests

`tests/integration/test_ingest_behaviours.py`, ten tests.

- Static inference is not observation: `supported` and `inferred` claims citing a test both give `inferred`; `observed: true` is refused.
- The VAT fixture: code says 20, a document says 25, related. Both kept; "a document says otherwise"; nothing intended; an undisputed document shown as saying what it says.
- The four states, one behaviour with nine parts, counted once each; two parts worded alike; a part whose only claim was refused; a README called `implemented`; the rendering made twice the same and matching the revision's digest.
- Contradictions: two tests; a contradicting citation; two uncited claims; a later proposal disputing an earlier behaviour's claim; a document with no claims, referencing by identity; replay.
- Two refusal fixtures: duplicate key and too many (rows and events unchanged); eleven single refusals with two valid siblings, replay equal to the stored receipt; `/1` with behaviours.
- A behaviour call: role, briefing, schema, `reply_schema`; a reply asserting `observed` gives nothing and is charged.
- A paid reply with two behaviours of one key: `unusable`, charged, no proposal.
- An architecture reply waiting when the behaviour stage is asked, and the reverse; a dry run changing nothing.
- The catalogue: a call given only a document proposing for `billing`; nested `billing/vat`; a refusal with no usable component; launch not known; under way; reply waiting; applied and empty. Totals reconcile.
- Through the command, with an executable standing in for the client: `discover --stage behaviour --dry-run`, the call itself, `behaviours` in text and JSON with both filters; then an architecture reply waiting, a dry run leaving it, the behaviour definition removed, and the ordinary command applying it once.

## Deliberate breakage

Seventeen guards broken one at a time. Sixteen were caught at once. One survived: with the check of a component against what the call was asked removed, the test still passed, because the behaviour's only claim had been refused for its own scope and the behaviour fell for that instead. The test now records the claim and asserts the refusal is for the component; the breakage is caught. The same run showed the command test's check of `claims.md` read the wrong path and proved nothing; it now reads the published file.

## What I know is thin

- **`inferred` is by the inventory's classification of the cited file.** A test-like file the inventory calls `source`, or the reverse, makes no difference; a source file it calls something else earns nothing.
- **A claim that both cites a test and cites a document counts as inferring,** and its document citation is not shown as a document saying it.
- **"A document says otherwise" needs a `contradicts` relation between two claims under the same part.** The same disagreement recorded under two parts, or as a contradicting citation, shows as `disputed` and not as a conflict.
- **`.` means two things.** As a declared component it is the whole checkout; in the catalogue it is the files at the top. A behaviour declared for `.` is listed under the entry that counts only top-level files.
- **A file under `billing/vat` is counted under `billing` and under `billing/vat`.** Totals reconcile over entries with no parent.
- **A reply refused by the provider's schema is `gave_nothing`,** as in I-3, and not `unusable`. That is where a reply asserting `observed` ends.
- **A behaviour of a reply that cannot be stored** is kept as its key and refused. No test drives it through a call.
- **No `relay ingest behaviours show`.** One behaviour is read from the list or from `--json`.
- **`--disputed` on behaviours** lists any behaviour touched by any recorded contradiction, including one made by a later proposal.
- **The reverse order of I-4-R3.4** (a behaviour reply waiting, an architecture command next) is tested through `calls.resume`, not through the command.
- **`knowledge/behaviours.yaml` is deferred. AC-03 is not met.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-4 as built), saying for each finding whether a real entry point can reach it.
