# Relay Ingest, slice I-7: the theory, readiness, and the handoff (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eight findings are taken. Version 1 stands except where these change it. You would keep immutable versions, partial publication, and a readiness vector with evidence for each gate; they stay.

## I-7.1. A version is of all that went into it

- A candidate is built from **one consistent read** of everything readiness and the theory rest on: the run and its claims revision; every verification proposal, grant and execution of the run; every handoff check of the run; and the version of the gate rules.
- Its **input identity** is a digest over those. Publication is idempotent on it: the same inputs are the same version; anything of them changed is another.

Test: published after one execution, after a second, and again with nothing changed. Two versions, then the second again.

## I-7.2. What may become the project's accepted theory

- **Only a run of the project's trunk.** A run made with `--at-this-commit` off the trunk is published as a theory of its own snapshot, marked not of the trunk, and never becomes the accepted one. I-1 excluded it, and that stands.
- **A candidate records the accepted version it was built against.** Acceptance takes the project's lock and refuses a candidate where the accepted version is no longer that one, or where its run's snapshot is older than the accepted theory's: it is kept as superseded, and nothing changes.
- **One transaction** sets the accepted version, stores the readiness with it, and writes `ingest.theory.published`.
- **The files follow, and can be made again.** `relay ingest publish` with nothing new to publish renders the accepted version again. Each of the two files is written by the publisher that keeps a person's edit, and its result says of each file: at this version, at an older one, or a person's. An interruption between them leaves one of those states, and the next publish finishes it.
- **`relay ingest PATH` once a theory is accepted** still makes a new run, and says that an accepted theory exists and what it is of. `relay ingest refresh` is slice I-8's; until then a new run is how a theory is renewed.

Tests: an off-trunk run; two publishers finishing in reverse order; an interruption between the two files.

## I-7.3. Evidence of different source versions stays apart

- Every gate's evidence names the version of source it is of: a citation's version, an execution's export.
- **An execution covers the commit.** Where an outcome of a component's behaviour rests only on claims that cite working versions, no execution covered it, and `verified` does not hold for that component, with that reason.
- **A part with nothing under it is a gap, not a failure.** Validation does not require a part to have claims; the theory lists it among what is not known.
- **An edited or missing `claims.md` is a warning of the projection.** It fails no publication: the records are what is validated.

Test, with the AC-03 fixture: a working-version behaviour, a part with nothing under it and an edited `claims.md`; the published version has the two distinct citations with their versions, the decision's identity and the marker for investigation, and is regenerated the same.

## I-7.4. Coverage and blockers are by scope

- **A run covers a component** only if it is unscoped or one of its scopes is the component or an ancestor of it. A gap of the inventory at the component, under it, or at an ancestor of it breaks coverage.
- **`discovered`** needs coverage, and also: an `interface` claim scoped in the component, with a citation that checks (an entry point); and a `dependency` claim scoped in it. One architecture claim of any kind is not enough.
- **A blocker has a scope,** and affects a component where one is the other or contains it. So a blocker on `billing` holds `billing/vat`, and one on `billing/vat` holds `billing`, and neither holds `web`.
- **A question's scope** is taken from its subject: the component of the behaviour for a part; the claim's scope for a claim; for an escalation, the scope of the claim its item is of. Escalations are recorded with that scope from now on, and those recorded without one are resolved the same way when read.
- **What clears a question as a blocker:** a decision in force that is `answered` or `not_applicable`. `deferred` and `unknown` leave it a blocker, and the component `requires_human_decision`.

Test: an escalation of a billing claim, deferred; `billing` is held and `web` is not.

## I-7.5. What a baseline establishes

- **Which baseline:** the executions of a command whose directory is the component or within it, at the theory's commit, of the export and runtime of the latest of them. Its directory says where it was run, not what it exercises, and the gate says so.
- **Reproducible** means at least two such executions and **no pair of them inconsistent**. Pass, pass, fail is not reproducible.
- **`can_reproduce_tests`** needs that, and the runner's own report established with at least one test run. Zero tests twice is consistent and establishes nothing.
- **A reproducible failing baseline holds `verified`,** shown as a limitation with its counts.
- **`can_write_acceptance_test` is not established by anything in this slice,** and is shown as that.

Tests: zero tests twice; pass, pass, fail; a failing baseline twice the same.

## I-7.6. A handoff check establishes what it can, one capability at a time

It records, each with how it was established or that it was not:

- **workspace:** the installation's workspaces and mirrors, the runner image present, as `relay doctor` finds them;
- **worker route:** for each role the normal path uses, a client and a boundary pass on this host's runtime now;
- **gates:** the QA and Sentinel roles have definitions and passes;
- **the trunk can be read:** and at which commit the remote has it;
- **integration:** whether the remote's push service would accept a push, asked as a dry run of pushing the trunk's own commit to the trunk. That changes nothing. Where the remote gives no answer to a dry run, or the answer is no, `can_integrate` is not established.

It also records the runtime, a digest of the configuration it read, and when. **`maintenance_ready` needs every one of these established,** in a check made at the theory's commit and not more than twenty-four hours before publication.

Test: a trunk that can be read and not pushed to: `can_integrate` and `maintenance_ready` are not set, and the reason names integration.

## I-7.7. Everything the Interpreter is given is held to the approval

- **One rule for every field,** on the briefing and on the tool: a text is sent only if its disclosure scope may be given to Claude now (I-6), and it has passed the redactor.
- **Paths and component names** are sent only where the files they name may be given.
- **A reviewer's words are never sent,** in any field. An escalation is given as its identity, its kind, its claim and its state, not its prompt.
- **A Product Owner's own words are not sent.** A decision is given as its identity, kind, revision and the claim it names. They can say the rest to the Interpreter themselves.
- **What is left out is counted,** by reason.
- **The fallback.** A turn in which theory was supplied records the theory version and the approval revision it was supplied under. When a session's briefing is rebuilt from the record, a turn whose supply would not be permitted now is not replayed: its place says that it drew on project knowledge that may no longer be given.

Test: a restricted marker in a question and in a component's name, the approval narrowed; the stand-in's actual input and the tool's output, and again after the provider's session is lost.

## I-7.8. The theory follows the analysis into the feature

- The Interpreter's `record_analysis` gains `components`: the components the analysis is about. Relay records with the analysis the accepted theory version at that moment.
- `relay feature start --analysis N` carries that version and those components to the feature, which keeps them. A theory published between the analysis and the confirmation changes nothing of it: the feature says which version it was started from, and that a newer one exists.
- The tool's response is at most 64 KiB. **Blockers and readiness come first and are never cut.** What does not fit is listed by kind and count, and can be asked for by claim.

Test, through `relay session` and `relay feature start --analysis N`, with two components: a newer theory published before the confirmation; the feature's recorded version; the citations that reached the Interpreter's stand-in; a replayed start making one feature.

## What I know is thin

- **`interface` and `dependency` claims stand for entry points and dependencies mapped.** Nothing checks that they are the primary ones.
- **A baseline is attributed to a component by where its command is run.**
- **A dry run of a push is the most a non-mutating check can ask.** Where a remote answers it without checking permission, integration would be established wrongly; I do not know which do.
- **The Interpreter is given no words of a reviewer or of the Product Owner from ingest.**
- **Twenty-four hours is a choice.**
- **`can_write_acceptance_test` is never established here.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-7 design).
