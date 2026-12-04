# Relay Ingest, slice I-7 as built: fixes after review 1

Provenance: written by Claude (Opus 5.5) on 2026-12-04 for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8). In reply to `round-5-astra-review.md`. All fourteen findings were taken. Stand-ins only; no real provider was called.

**I-7-B1.1 and I-7-B1.2. One rule for everything the Interpreter is given, and what it is given goes with what it writes.**

- `Server.call` passes every tool's result through `conversations.held`, and `host._turn` passes a fresh session's context and earlier turns through it too. `held` reads every analysis, note and feature that recorded `drew_on`. A text whose supplies may not be given now is replaced, wherever it appears in the result, with the withheld marker, longest first. A text that may be given and does appear in the result is recorded as supplied to the receiving conversation: its supplies are copied as that conversation's own, under its turn under way, once.
- So a second conversation given the first one's analysis has those supplies as its own. What it writes from them records them, and is withheld with them. `withheld_from` finds them, so its provider session is not continued either.
- The Interpreter's `ledger` gives no payload of an `ingest.` event; it says `understanding` gives what Relay holds. `feature.opened` is held to the rule like any other text.
- Where a feature's problem or an analysis is withheld, the context no longer gives the components and versions it drew on.

Tests: a second conversation given the first one's analysis, quoting it in an analysis of its own; after the approval narrows, that analysis is withheld and that conversation would not be continued. `ledger`, `status`, `roadmap` and `context` through the server after narrowing, none with the marker; ingest payloads withheld; `feature.opened` present.

**I-7-B1.3. The files go where the accepted run's checkout is.** `project_files` takes no directory. It finds the accepted run's root and checks with `runs.source_of` that it is still that project's checkout, as `claims.md` does; otherwise it writes nothing and says why. Test: `relay ingest publish --run R` from a subdirectory writes to the checkout's root and creates nothing in the subdirectory.

**I-7-B1.4. The pointer is read under the lock the files are written under.** `project_files` takes the ingest lock, reads the pointer and every digest Relay wrote, and writes both files, in one transaction. Test: a publisher held before its files while another accepts version 2 and writes it; the slower one writes version 2.

**I-7-B1.5. What validation refuses is not written, and not kept.** Matching inputs return the earlier acceptance only when the candidate has no reasons now. A failed candidate stores the project, run and snapshot and that its content was not kept, and no files digests. `project_files` passes both files through the redactor with the secrets known now and writes neither if either holds one. Test: accept, publish with a value of it named as secret, delete the file; nothing is written, and the failed row does not hold the value.

**I-7-B1.6. Every execution fact a theory shows is in its input identity.** The commands as listed, whole, go into `identity_of`. Test: `cleanup_owed` changed makes a new version.

**I-7-B1.7. A part is its kind and its position.** Test: a stimulus, an outcome and a failure mode, each position 1, keep their own words.

**I-7-B1.8. The root is a component** where a behaviour is declared for `.`, or a claim or a command is scoped to `.` or to a file at the root. Inside readiness, a scope is in `.` if it is `.` or has no directory. `understanding` names `.` where a root file may be given. Tests: `components_of` for a root-only project; `Rule.component(".")`.

**I-7-B1.9. A conceded challenge is still a challenge.** The gate tests whether the standing begins with `challenged`, `escalated` or `information requested`, which `challenged, and conceded by ...` does. Test: readiness assessed with that standing under an outcome's claim.

**I-7-B1.10. The baseline is one that holds, and a limitation is of the runtime it was shown.** Among reproducible commands, one whose latest execution qualifies and whose failure is accepted, or that does not fail, is preferred. The key of a baseline question has the timeout as well as the export, the enforced image and the result; the preview names the image and the timeout. Tests: the first command's latest execution timed out and the second's baseline is used; failures at 5 and 300 seconds have different keys.

**I-7-B1.11. Integration is credited only for a push that moved the ref.** `Mirror._push` records whether Git's per-ref status was `=`; `integration` records `push_acknowledged` only where it was not. Test: a push to a ref already at the commit is accepted and recorded as not having moved it. The integration path's use of the flag is one line and is not driven by a test.

**I-7-B1.12. A handoff check counts only where it saw the trunk at the run's commit; the Interpreter is told the assessment is as assessed.** A check is admitted when the theory is built only if its observed remote commit is the run's. The Interpreter's pages carry `readiness_as_assessed_at` and `does_that_still_apply`: whether the check is in time and the latest, read now; the trunk, the configuration and the worker route are "not known" there, and it says that `relay ingest readiness` reads them. Each component summary says it is as assessed. Test: a check that saw the trunk elsewhere does not establish the gate.

**I-7-B1.13. Sizes are of what is given.** `_size` measures JSON indented as the tool and the briefing give it, nested one level as it is in the context, with the largest continuation it could carry. Test: every page of a reading at a limit one byte under the whole is within the limit by that measure.

**I-7-B1.14. What each side says.** `overview.md` gives each claim's statement for both sides of a conflict and marks the one confirmed. The Interpreter's claim page gives each review's standing and by whom, never a reviewer's words, and each citation's content identity. Tests: both VAT rules and the confirmed one in the Markdown; the citation's content and the standing in the tool's page.

## What I know is thin

- `held` matches texts by their exact words. A text the Interpreter paraphrased from another conversation's analysis is not matched; what it was given is recorded only where the words appear.
- The Interpreter is not told whether the trunk, configuration and worker route still hold. It is told that they are not read there.
- The integration path's use of the mirror's flag is not driven by a test.
- No real provider has run any of this.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-7 as built), saying for each finding whether a real entry point can reach it.
