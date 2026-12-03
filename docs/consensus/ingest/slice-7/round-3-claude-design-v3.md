# Relay Ingest, slice I-7: the theory, readiness, and the handoff (design, version 3)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 in reply to `round-2-astra-design-review-2.md`, for review by Astra (gpt-6.2-astra via Codex). Round three of three for this design (D-8). What your reply leaves open I settle in a build contract, without a further round.

All eight findings are taken. Versions 1 and 2 stand except where these change them. You would keep the versioned inputs, commit and working evidence kept apart, and `can_write_acceptance_test` unestablished; they stay.

## I-7-R2.1. Integration is established only by an integration

- **A dry run of a push establishes that the push service answered.** It is recorded as that, and establishes nothing of permission: a protected trunk answers "up to date" too.
- **`can_integrate` is established only by Relay's own record of an integration:** a push by this installation, to this project's trunk, that the remote accepted, as the ledger has it. That covers the principal, the ref and the operation. With none on record it is **not established**, and says: the first feature's integration will establish it.
- **So a project that has only been ingested is never `maintenance_ready`.** It can be `verified`, with every other prerequisite established and shown. I take that to be what the brief's "proven" asks, and the brief forbids the commit that would prove it sooner.
- **A worker route** needs, besides the client and its boundary pass, an eligible worker for the role as `relay doctor` finds one. A pass with no worker is a prerequisite met and a route not established.

Tests: a protected trunk whose dry run says "up to date"; a host with a pass and no eligible worker. `maintenance_ready` is not set in either.

## I-7-R2.2. An assessment, and whether it still applies

- A theory stores readiness **as assessed:** when, the handoff check it rests on by identity, and until when that check is good.
- **Reading it says both** what was assessed and whether it applies now: the check is within its time; the trunk is still at the theory's commit; the configuration the check read has the same digest. None of that writes anything.
- A reader that would act on readiness, the feature handoff among them, uses "applies now", and says which of the three failed where it does not.

Tests: the deadline crossed with no write to the database; the configuration changed at the same commit.

## I-7-R2.3. Acceptance is fenced against the candidate's own run

- Under the project's lock, acceptance recomputes the candidate's input identity from the store and reads the run again. A run forgotten, a decision corrected, an execution recorded since the candidate was built: the identity differs, the candidate is `superseded`, and nothing changes.
- **Which candidate is newer** is by when its run was pinned, for runs of the same trunk: the later pin wins, whether the commits are equal with different working snapshots or the trunk was rewritten between them. A candidate whose run was pinned before the accepted theory's is refused. Where the accepted commit is not an ancestor of the candidate's, the theory says the trunk was rewritten.
- **The files are written from the pointer.** The step that writes them reads, under the lock, which version is accepted, and writes that one. An older publisher that resumes writes the newer version or nothing.

Tests: `forget` after validation and before acceptance; an older publisher resuming its file writes.

## I-7-R2.4. Reproducible is two qualifying executions that agree

- **A qualifying execution** ended by exiting, with both streams complete, the runner's report established, and at least one test run.
- A command's history is: **reproducible** (two or more qualifying, every pair consistent); **inconsistent** (two qualifying that differ); or **incomplete** (fewer than two qualifying), with each execution that did not qualify listed with why.
- `verified` and `can_reproduce_tests` both need a command of the component whose history is reproducible. It is named as the one that supplies the baseline. Any other command of the component whose history is inconsistent is shown beside it as a contrary result, and holds `verified` until it is reproducible or its grant is withdrawn.
- **A reproducible failing baseline** holds `verified` only once the Product Owner has accounted for it: a question is derived for it, of kind `baseline`, with the counts, and a decision of `answered` accepts it as a known limitation. Without that it is a blocker, and visible.

Tests: an established pass then an unparsed exit; a timeout; a reproducible failure before and after it is accepted.

## I-7-R2.5. The evidence that earns a gate

- **A mapped interface or dependency** is a claim of that kind, scoped in the component, with a citation whose relationship is `supports`, that checks, into source or a test. A claim with no citation, or with only `context`, earns nothing.
- **An outcome is covered by a baseline** only where every `supports` citation under it into source or a test is of a file that is in the execution's export with the same content identity. An outcome with any such citation into a working version is not covered, whatever else it cites.
- What a behaviour is inferred from, and what a command was seen to do, are shown apart and never merged.

Test: an uncited `unknown` dependency, an interface citing a README as context, and an outcome citing a committed README and a working-only implementation.

## I-7-R2.6. A narrowed approval, and what was derived

What a provider was given stays with it; nothing here takes that back. What Relay controls is what it gives again.

- A conversation records each supply of theory to it: the version, the components, and the approval revision it was supplied under.
- **A session is not resumed** where what it was supplied would not be permitted now. A fresh one is made, and its briefing is built under the approval as it is.
- **What the Interpreter wrote after a supply is marked as drawing on it:** an analysis, a note. When context is rebuilt, a record whose supply would not be permitted now is given as its identity and that it is withheld, and not its text.
- A feature already started from such an analysis keeps its problem as it was approved. That is that feature's, and is not withdrawn.

Test: a restricted marker in a recorded analysis, the approval narrowed; a continued turn and a fresh session's actual input.

## I-7-R2.7. A turn reads one version, and the analysis says which

- A turn's first read of theory, in its briefing or by the tool, binds the turn to the version then accepted. Every later read in that turn is of that version.
- `record_analysis` records what the turn was supplied: the version and the components, or that it was supplied none.
- `relay feature start --analysis N` carries that record to the feature. A replay names the same version.

Test: version A read by the tool, B published, then `record_analysis`: the analysis and the feature name A.

## I-7-R2.8. Bounded, in pages

- The briefing's `understanding` is at most 16 KiB: the version, counts, and readiness summaries of components in path order, with how many more there are and how to ask for them.
- The tool returns pages of at most 64 KiB of the encoded response: first a component's readiness with exact counts of blockers by kind; then blockers, claims, behaviours and baseline, each a complete record, with a continuation that is bound to the version.
- A record that alone exceeds a page is given as its identity and that it is too large to give.
- Every page is held to the same disclosure rule.

Tests: a component whose blockers alone pass the ceiling; a project whose list of components does.

## What I know is thin

- **No ingested project is `maintenance_ready` before its first integration through Relay.** If that is not what the Product Owner wants of the word, the gate is one line.
- **"Applies now" reads the trunk's local ref,** not the remote.
- **A session not resumed costs the provider's memory of the conversation.** Relay rebuilds from its record, less what is withheld.
- **Accepting a failing baseline is the Product Owner's word,** and no evidence that the planned work tolerates it.
- **The Interpreter is given no words of a reviewer or of the Product Owner from ingest.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for the slice I-7 design). This is the last round for the design.
