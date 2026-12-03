# Relay Ingest, slice I-7: the theory, readiness, and the handoff (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8).

The brief: "Define deterministic scoped gates and prove a feature can load theory into the existing Relay interpreter." Sections 4.8, 6.3, 6.4, 7 and 12; AC-03 as left open by I-6, AC-07, AC-09; failure condition 15.

No model is called by this slice. What it hands to the Interpreter is read by a model only when the Product Owner next talks to it.

## 1. A published theory

**What it is.** A Project Theory version is an immutable record of what Relay holds of a project at one moment, from one ingestion run: its snapshot, its claims with their evidence and relations, its behaviours with their parts and what is known of each, its questions and the decisions in force, each claim's standing in review, its verification commands and what their executions showed, its readiness (section 2), and what is not known: the inventory's gaps, unanswered questions, claims not reviewed, behaviours none of whose outcomes is inferred.

**`relay ingest publish [--run RUN]`** makes a candidate from the run and validates it, with no model:

- **schema:** the candidate is of `relay.theory/1`;
- **source references:** every citation of every claim is checked again against the bytes the run pinned;
- **contradictions:** each recorded contradiction has both its ends in the candidate;
- **redaction:** every text passes the redactor with the installation's known values; one that cannot be classified fails it;
- **provenance:** every claim has its proposal, and every behaviour's part its claims;
- **the run:** published, not forgotten, and its claims file at its current revision.

- **Passing,** it becomes version N of the project's theory: a row with its content, its digest and when. It is the **accepted** theory from then.
- **Failing,** it is kept as a failed attempt, with each reason, and the accepted theory is unchanged (failure condition 15). A command killed between the candidate and its acceptance leaves a candidate and no change.
- A theory is published **even when partial.** Being partial is not a failure: what is missing is in it.
- Publishing the same run at the same claims revision again is the same version.

**The projection.** `.relay/knowledge/theory.json`, the content, and `.relay/knowledge/overview.md`, for a person: both made from the stored version alone, with the schema, the version, the snapshot and when it was generated; written by the publisher that keeps a person's edit (I-2). Nothing is committed.

**AC-03, finally.** A fixture with the code's claim, the document's, the Product Owner's decision for the document's and the marker for investigation is published, and all four are in the stored version and in both files.

## 2. Readiness, by component

Readiness is computed by rule from the accepted theory's content when it is published, and stored in it. It is a vector for each component, never one grade for the project. A component is as I-4 has it: a top-level directory, or a path a behaviour declared.

Each level is a list of gates. A gate has a name, whether it holds, the evidence it rests on by identity, and the reason where it does not.

**`discovered`:**
- the run listed the component whole: no gap of the inventory is in it;
- an architecture claim is scoped to it, with a citation that checks;
- a behaviour is declared for it, with an outcome that is inferred.

**`verified`:** discovered, and
- a verification command whose directory is in it has two comparable executions that are consistent (I-5): a reproducible baseline, passing or failing. A failing one holds the gate and is shown as a limitation;
- no part of its behaviours is for investigation;
- no claim under an outcome or failure mode of its behaviours is challenged or escalated with no answer.

**`maintenance_ready`:** verified, and
- a handoff check for this run passed (section 3);
- no question that holds the component up is open.

**Capabilities,** each with what it rests on:
- `can_explain`: discovered.
- `can_reproduce_tests`: the reproducible baseline.
- `can_write_acceptance_test`: that baseline, with the runner's own report established.
- `can_build` and `can_integrate`: from the handoff check's workspace and integration findings.
- `requires_human_decision`: an open question holds it up, or a part is for investigation.

`relay ingest readiness [--component C]` shows it. AC-07: a fixture with one component that has a reproducible baseline and one that has none; their vectors and reasons differ, and nothing says the repository is ready.

## 3. The handoff check

`relay ingest handoff-check [--run RUN]` is the brief's non-mutating dry run. It records, for the run, what `relay doctor` finds (which changes nothing and calls no model), and whether the project's trunk can be read at its remote. It creates no commit, pushes nothing, and starts no worker. Its record is the evidence of the `maintenance_ready` gate, and it is good for the commit it was made at.

## 4. What the Interpreter is given

When the Product Owner talks to the Interpreter (`relay session`), Relay's context for it gains, for a project with an accepted theory:

- **`understanding`:** the theory's version, its commit, whether the trunk has moved since, and for each component its readiness and its counts of claims, behaviours and open questions.
- **A tool, `understanding(component)`:** for one component, at most 64 KiB: its architecture claims and behaviours with their citations and what is known of each part, the decisions in force, the contradictions, the open questions, the verification baseline, and its readiness with the reasons. Each claim says what its citations earn and what a reviewer said; nothing is called verified.

- It is read from the accepted version only. A run in progress, a candidate, a failed attempt: none of them.
- **Disclosure.** A claim is in what the Interpreter is given only if the project's source is approved for Claude now and everything its author was given may be given to Claude now (I-6's rule). A reviewer's own words are not included; its verdict is. What is left out is counted.
- Ingestion authorises nothing: the ordinary path from Interpreter to Analyst, Verifier and Builder, with its gates, is unchanged.

AC-09: with a component maintenance-ready, a session's first briefing carries `understanding`, and the tool returns that component's sourced knowledge. Tested on the session's own stand-in.

## Steps

1. The theory: candidate, validation, acceptance, the projection; AC-03.
2. Readiness: gates and capabilities; AC-07.
3. The handoff check, and `maintenance_ready`.
4. The Interpreter's context and tool; AC-09; `USAGE.md`.

## What I know is thin

- **Readiness gates are mine.** The brief names the levels and not their tests.
- **`maintenance_ready` rests on `relay doctor` and a read of the remote.** No worker is run to prove the ATDD path.
- **The trunk having moved is said, and nothing is made stale by it.** Invalidation is slice I-8.
- **The projection is two files,** not the brief's tree.
- **The Interpreter chooses the component it asks about.** Relay does not infer a feature's scope from its problem.
- **No real provider has run I-3, I-4, I-6 or this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-7 design).
