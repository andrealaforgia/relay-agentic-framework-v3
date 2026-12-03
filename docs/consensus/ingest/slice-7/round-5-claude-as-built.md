# Relay Ingest, slice I-7: the published theory, readiness, and handoff (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-03 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this slice as built (D-8). Built against `round-4-claude-build-contract.md` and versions 1 to 3 of the design, none of which was accepted. Everything here was built and tested on stand-ins. No real provider has run any of it (D-20).

Commits: `058e417` (steps 1 to 3), `e54aae1` (step 4).

## What was built

**Step 1. The theory** (migration 0067, `ingest/theory.py`, `relay ingest publish`).

- `ingest_theories`: one row a candidate, in a state: `accepted`, `failed`, `superseded`, `not_of_the_trunk`, `trunk_not_established`. Only an accepted one has a version. `ingest_accepted_theory` is the project's pointer.
- `publish` first derives the question of any reproducible failing baseline, in a transaction of its own under the project's ingest lock. It then reads everything the candidate rests on in one `REPEATABLE READ READ ONLY` transaction (`_inputs`), builds the content (`built`) and validates it with no model (`validated`): the run is published and not forgotten with uncommitted source; every citation is of a row the run has, with content that can be read and lines that exist; both ends of a contradiction are in it; every claim under a behaviour is in it; and it holds nothing the redactor knows to be secret.
- `identity_of` is a digest of the inputs: the run, its claims revision and that revision's digest, every command with its grant and its executions (state, end, exit, export, image, report, captures), the export identities, the handoff check, the acknowledged integration, and the versions of the rules and the schema.
- The remote's trunk is read with `resolve_ref`, the lookup the workflow itself makes, outside any transaction.
- Acceptance is one transaction under the ingest lock. Accepted inputs published again return the version they made. Otherwise, in this order: validation reasons make it `failed`; inputs read again under the lock and found changed make it `superseded`; an accepted theory other than the one it was built against makes it `superseded`; a run not of the trunk is `not_of_the_trunk`; a remote trunk that could not be read, or is elsewhere, is `trunk_not_established`; and where the accepted theory is of the same commit from a run recorded later, it is `superseded`.
- `project_files` writes `.relay/knowledge/theory.json` and `overview.md` from the pointer and from nothing else, through `projections.advance`: over nothing, or over something Relay wrote for any version. A person's edit is kept and said.
- `sandbox._end` now takes the ingest lock before it ends an execution (I-7-R3.3). An execution records its export's manifest (path to object) by the export's identity.

**Step 2. Readiness** (`ingest/readiness.py`, `relay ingest readiness`).

- A vector by component: a top-level directory of the run's listing, or a component a behaviour declared. Three levels, each a list of gates with `holds`, `rests_on`, `why_not`.
- `discovered`: the run's scope holds the component and no gap of the listing affects it; an interface claim and a dependency claim scoped in it each have a `supports` citation into source or a test; a behaviour declared for it has an outcome in the inferred state.
- `verified`: a command run in it has a reproducible history; its latest execution qualifies; no command of it is inconsistent; a failing baseline is accepted; every outcome has a qualifying citation, of the commit, whose content is what the baseline's export manifest has at that path; no part is for investigation; no claim under an outcome or failure mode is challenged, escalated or awaiting information.
- `history_of`: of the ended executions comparable with the latest (same export, image, timeout and enforced image), those that qualify: exited, both streams complete, a runner's report established, at least one test exercised (`ran` less `skipped`, or pytest's named counts). Two or more that all compare `consistent` are `reproducible`; any pair that does not is `inconsistent`; otherwise `incomplete`. `operable_now` is whether the latest qualifies.
- A failing baseline's question has kind `baseline` and a key of the command, the export, the enforced image and a digest of the exit, the verdict and the counts. `relay ingest answer QUESTION ... --accept-limitation` is the only thing that clears it; the passphrase preview names the argv, the directory, the export and the report. Refused for any other kind of question.
- `maintenance_ready`: a handoff check in time and of the run's commit established every prerequisite; an integration with `push_acknowledged` true is on the ledger; no question's scope affects the component (a question about a part holds its behaviour's component, one about a claim that claim's scope, one about a baseline its command's directory).
- Capabilities are reported beside the levels. `can_write_acceptance_test` is always "not established".

**Step 3. The handoff check** (`relay ingest handoff-check`, `theory.handoff_check`, `theory.applies_now`).

- It runs `relay doctor`'s examination and files its findings under four prerequisites: workspace, worker route (the Claude CLI, and a worker, bounds and definition for the analyst, verifier and builder), gates (the same for qa and sentinel), trunk can be read. Each is established only if every finding it needs was looked at and passed. It records the digest of the installation's settings, the remote trunk's commit and a validity of 24 hours. It commits nothing and pushes nothing.
- `integration._converged` records `push_acknowledged` on `behaviour.integrated`: true only on the path after an accepted push.
- `applies_now` is read-only: trunk at the theory's commit, check in time, check still the run's latest, settings digest unchanged, worker route there. Each yes, no or not known.

**Step 4. The Interpreter** (migration 0068, `ingest/understanding.py`, `conversations`, `session/server.py`, `session/host.py`, `stories.start_feature`).

- `understanding.supply` gives one page: with no component, a summary of each nameable component; with a component, a section: `readiness` (levels, capabilities, counts of blockers by kind, counts withheld by reason), `blockers`, `claims`, `behaviours`, `baseline`. The briefing's is at most 16 KiB; the tool's 64 KiB. A record over half a page is given as its identity and "too large". `next` carries `after`, the version, the component and the section.
- `Rule`: a file may be given if an approval for `claude` is in force, the inventory row is one a package could hold (`package._why_not`), its name passes the redactor, and it is not a working version without `with_uncommitted`. A component is named if any file under it may be given. A claim is given only if it has an originating call, every file it cites and every file that call was given may be given, and its statement passes the redactor. A behaviour's words are given only if its own call's files may be given and every claim under it is given. A question is its identity, what it is about and its state. A baseline is its command's identity and the runner's counts. With no approval in force nothing but the version is given, and no supply is recorded.
- `_bound`: the conversation's turn under way is bound to the accepted theory at its first read (`conversation_turns.theory_id`). A continuation of another version is refused.
- Each supply is a row of `conversation_theory_supplies`: the turn, the theory, the components named, the files the given words rested on, the approval revision.
- `record_analysis` (which gains `components`) and `note_question` record `drew_on`: what the turn read, and every supply of the conversation so far. `start_feature` with an analysis copies it to `features.drew_on`.
- `conversations.context` gives, for a conversation, the `understanding` summary; and an analysis's text, a note's question and a feature's problem are replaced with a withheld marker where any supply they drew on may not be given now (`may_be_given`: approval in force, each component still nameable, each file still givable). `turns_before` replaces the Interpreter's replies from the first such turn onwards. `host._turn` does not resume the provider's session where `withheld_from` finds any.
- The feature's row is untouched: its workers are given its problem.

## Tests

`test_ingest_theory.py` (7), `test_ingest_understanding.py` (2), and two existing expectations updated.

- AC-03 through publication: the confirmed rule, the contrary implementation and the marker, with both claims and distinct evidence, in the stored version and in `overview.md`.
- Same inputs, same version; a new execution, a new version; the files written, restored when deleted, and a person's edit kept.
- A failed candidate (a known secret), with the accepted theory unchanged, and the events.
- Remote elsewhere; remote unreadable; inputs changed between read and acceptance; a run not of the trunk; a second run's theory accepted during the build; two runs of one commit published in the other order.
- AC-07: two components at different levels; an uncited claim and a README cited as context earn nothing; one execution is not a baseline; verified but not maintenance ready; reproducible but no longer operable.
- `history_of` as a table: zero tests, all skipped, an unparsed report, a timeout, three that disagree, a failing pair, a different failure.
- A failing baseline: an answer that blocks, an explicit acceptance, a refusal for another kind of question, and a different failure afterwards.
- Handoff: no eligible builder; all established with an unacknowledged integration; an acknowledged one; `applies_now` for a changed configuration, a moved trunk, an unreadable trunk, no route, a day later with nothing written, and a later failed check.
- Through the commands, each a process: publish, publish again, readiness, one component, handoff-check changing nothing, and the next version.
- AC-09 and disclosure: a marker only in a working file, quoted by a model's claim citing a committed one; the briefing and the tool before; a newer theory mid-turn; a refused continuation; an analysis, a note, a feature started from the analysis and replayed; the approval narrowed; the briefing a fresh session would be told, the tool's pages and another conversation's context, none with the marker; the feature's stored problem as approved; pages followed to the end; a record too large; no approval.

## Deliberate breakage

Twenty-eight guards broken one at a time. Twenty-six were caught at once. Two survived:

- That a gate is earned only by a `supports` citation into source or a test. The test's claim "cited as context" had been refused when it was handed in, so it was never recorded and the test asserted nothing. It now records two claims, source cited only as context and a document that supports, and each half of the rule is broken apart and caught.
- That a supply which is not on record establishes no permission. Nothing asked about one. A test now does.

Both are now caught.

## Where this departs from the contract

- **An execution made before this slice has no manifest,** and none is made again from the run's pinned objects. Its membership is "not established" and the gate says so.
- **Baseline questions are derived by `publish`,** and the revision they make is recorded with the cause `decision`.
- **The handoff's validity and commit are judged when a theory is built.** They are not part of the input identity: the same inputs published after the check has lapsed return the version already accepted, as assessed. `relay ingest readiness` says whether it applies now.
- **The session host's refusal to resume** is one line calling `withheld_from`, which is tested; the line itself is not driven through `relay session`.
- **A claim a person handed in is never given to the Interpreter,** as its identity only. There is no designation for it.
- **Why a listing gate does not hold is not given to the Interpreter,** since it names directories.
- **The paged tool returns records in the theory's order,** not blockers first within one response: blockers are a section, and the readiness page has their counts.
- **A not-accepted publication exits `8`.**

## What I know is thin

- **No real provider has run any of this.**
- **Not tested:** the gate that a claim under an outcome is in dispute; the gate for a part for investigation; an outcome citing lines absent from the export; a handoff check of another commit; `sandbox._end` waiting on a publication; a behaviour's words given or withheld to the Interpreter (the test has claims only).
- **`may_be_given` is of files and approval,** and does not pass an old text through the redactor again with secrets learned since.
- **Component names in a supply are rechecked by whether any file under them may be given.**
- **`relay ingest readiness` and `handoff-check` run the whole of `doctor`'s examination.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-7 as built), saying for each finding whether a real entry point can reach it.
