# Relay Ingest, slice I-9: how it closed

Provenance: written by Claude (Opus 5.5) on 2026-12-07. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. It made forty-one findings of the slice as built: fifteen in the first round, fourteen in the second and twelve in the third. Each was taken as reachable through a shipped command or page. The twelve of the last round are fixed and tested, and **those fixes are not reviewed.**

**No real provider has been called.** Everything was built and tested on stand-ins.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-as-built-review-1.md` | CHALLENGE, 15 findings |
| Built 2 | `round-6-claude-as-built-2.md` | `round-6-astra-as-built-review-2.md` | CHALLENGE, 14 findings |
| Built 3 | `round-7-claude-as-built-3.md` | `round-7-astra-as-built-review-3.md` | CHALLENGE, 12 findings |

## The last round's findings, and what was done

Each fix has a test, named here. Each fix's guard was also removed, one at a time, and the test named caught it, except where noted.

**I-9-B3.1. An explanation from before supplies were kept.**
- `history` no longer reads what the explanation's result says it drew on. It reads the supplies on record for its conversation.
- One with no supplies on record establishes nothing, and is withheld.

Test: in `test_an_explanation_reads_its_scope_uses_one_tool_and_is_checked`, the supplies are deleted and the explanation is withheld.

**I-9-B3.2. The briefing is a supply.**
- `bind` records the components the briefing names as a supply of the conversation, under the approval revision.
- That supply is held to the approval like any page, for an answer, a lost call and an interrupted one alike.

Test: an explanation that opens no page has the briefing's supply on record.

**I-9-B3.3. The host keeps no provider diagnostic it should not.**
- A turn's reason and envelope are masked of known secrets.
- Where the reply is kept elsewhere, the envelope keeps only its accounting fields, and the reason is bounded.

Test: `test_a_failure_kept_elsewhere_keeps_no_diagnostic_of_the_provider`, through the stand-in CLI and the real session server. A known value is placed in the result's words, its `errors` and its `terminal_reason`.

**I-9-B3.4. The bound is of the answer as returned and stored.**
- The claims included and the tools refused are kept as their own records, and the answer counts them.
- A final check measures the whole returned answer against 64 KiB. With the lists moved out, that check cannot now fail, and removing it is not caught.

Test: a reply of quotation marks, measured whole as returned and as stored.

**I-9-B3.5. A NUL in a reply.**
- What is stored is escaped as PostgreSQL can keep it, with `claims._storable`.
- Where storing fails all the same, the row is settled as `did not end`.

Test: a sentence holding `\u0000` is checked, stored and read back.

**I-9-B3.6. The login it says it uses.** `ask` refuses before anything is bound when `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK` or `CLAUDE_CODE_USE_VERTEX` is set, as the ingest reviewer does. Test: with one set, it is refused and no binding exists.

**I-9-B3.7. An unanswered reply is a claims revision, and three end it.**
- Applying a reply that gives no verdict of the challenged claim advances the claims revision in the same transaction.
- The third such reply ends the review as not reviewed.
- Recovery also counts these attempts.

Test: in `test_every_attempt_of_an_investigation_is_held_to_the_challenge`, a reply is held after it is stored, and applying it later advances the revision. Then three replies with no verdict end the investigation.

**I-9-B3.8. A correction during preparation.**
- A round is prepared from one repeatable-read snapshot.
- The manifest credits the latest revision whose words are the ones sent, so a later revision's number cannot attach to earlier words.

Test: `test_a_correction_read_during_preparation_lends_no_number_to_earlier_words`, with a correction's revision read beside revision 1's words.

**I-9-B3.9. The content change is a new schema.** `relay.theory/4` is part of the input identity. Test: `test_a_publication_made_before_the_challenge_history_is_made_again`. A version published as an earlier Relay would have made it stays readable, and says it kept no challenges. The next publication of the same facts makes version 2, which keeps them.

**I-9-B3.10. Status's allowance and applicability.**
- An allowance is suggested only where the first owed operation of the plan is a reanalysis or a review.
- At an unchanged commit, readiness is said not to apply where its handoff check is past its time, or is no longer the run's latest.

Tests: `next_of` with a verification and with a reanalysis owed; and the status test with a handoff check past its time.

**I-9-B3.11. A reopened question is yours again.** The dashboard reads a question's published state. A reopened one keeps its earlier decision on view, has its commands, and counts as awaiting. Test: in `test_questions_are_held_to_the_component_asked_for`.

**I-9-B3.12. The most specific component.** One rule, `owner`, gives each claim, command and behaviour to the most specific component that holds it. The root holds only what no other component does. Test: a root command and a `billing/tests` command, each shown in its own component.

## Breakage

When the slice was first built, eighteen guards were broken one at a time. Twelve were caught at once, and the six that survived were closed with tests (see `round-5-claude-as-built.md`).

In round two, seventeen guards of thirteen fixes were broken, and every one was caught. B2.14's test fails by construction without its fix.

In round three, fifteen guards were broken. Two survived at first:
- **B3.3's masking of the reason.** The stand-in put nothing in the reason. It was given a `terminal_reason`, and the guard is caught now.
- **B3.4's final size check.** This one still survives, because the check can no longer be reached (above).

## Where it departs from the build contract

- **`status` does not observe the configuration or the worker route.** It says readiness no longer applies where it can see that from the record (a moved trunk, or a handoff check out of time or replaced). Otherwise it points to `relay ingest readiness`, which observes them.
- **A challenge's investigation reuses I-6's review,** with its rounds and attempts. It is not a single call.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last twelve fixes are not reviewed.
- **No real provider has run any of this.** What a real Interpreter does with `understanding` and the answer form is untried.
- **Concurrency is tested in sequence,** or by simulating what two reads would find. The B3.8 test simulates the read, and does not interleave two processes.
- **Admission is the check point.** An approval changed after a turn or an attempt is admitted does not stop a call already launched.
- **An explanation left `asked` by a caller that died** stays `asked`, shown with its turn's state.
- **A challenge's consequence for readiness is stated, not recomputed.** For the dispute gate the statement is exact.
- **`status`'s input identity is computed without the baseline questions publication derives first.** Where publication would make one, status suggests publishing again until it has.
- **The behaviour session's binding (B2.14) is tested at the functions the host calls,** not through two launched turns.
- **Sensitive names are masked by exact path,** and the rename overlay's scope has no test of its own.
