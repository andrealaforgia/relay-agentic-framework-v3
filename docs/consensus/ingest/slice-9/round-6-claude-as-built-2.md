# Relay Ingest, slice I-9: dashboard and explain (as built, round two)

Provenance: written by Claude (Opus 5.5) on 2026-12-07, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this slice as built (D-8), in reply to `round-5-astra-as-built-review-1.md`. Stand-ins only: no real provider was called (D-20).

All fifteen findings were reachable, and each is fixed. No migration was needed. Each fix has a regression test, named below.

## What changed

**I-9-B1.1. An explanation's turn keeps no copy of the reply.** `host.turn` with `kept` now records the reply only as `kept` says. The envelope keeps its accounting, but not `result` or `structured_output`. `relay explain` keeps the turn's reply as a pointer to the explanation (`explain.KEPT_AS`). Test: `test_session.py::test_a_reply_kept_elsewhere_is_not_kept_on_its_turn`, through the host with the stand-in CLI and the real session server. It checks the whole turn row for the reply's words.

**I-9-B1.2. Bound and masking apply to the result as kept.**
- `bounded` masks the whole text, then cuts.
- `checked` keeps a claim name only if it parses as an identity. Anything else is kept as `[not a claim identity]`, and repeated names count once.
- The 64 KiB bound is applied to the checked result as serialised. A result over it falls back to unchecked, masked and bounded.
- A redaction failure on the checked path falls back the same way.

Tests are in `test_ingest_explain.py`: a known value across the cut, a known value used as a claim name, and 40 sentences of 40 identities that grow past the bound once labelled.

**I-9-B1.3. Withholding follows what an explanation drew on.**
- Each explanation now records whether any claim it included cites uncommitted source.
- `history` shows it only while the approval for `claude` is in force and covers that. One recorded before this was kept is taken to have drawn on it.
- Withheld, only its identity, state and time are shown: not the question, the version or the components.
- The terminal printer handles that shape.

Test: the first explain test, under an approval narrowed for what it drew on, then withdrawn.

**I-9-B1.4. A scoped explanation names nothing outside its scope.**
- `Rule` has `within`. A claim given under it carries no citation of a file outside the scope; those are counted as `citations_outside_the_scope`.
- The overlay holds both ends of a rename to the scope.
- `explain.bind` refuses a component that `Rule.nameable` says may not be named to Claude, before the briefing is written.

Tests: a billing claim that also cites `web/app.ts`, whose page holds no `web` path; and `deploy`, whose only file has a sensitive name, refused before any call. The rename overlay has no test of its own.

**I-9-B1.5. A challenge goes only to the counterpart the Product Owner named, and only while open.**
- `investigate` takes the challenge's recorded provider. A different `--provider` is refused, and so is a challenge that names none.
- The binding update requires `state = 'open'` and the revision prepared from. A resolution made meanwhile ends it before anything is sent.

Test: `test_a_challenge_goes_only_to_the_counterpart_named_and_only_while_open`, with a dismissal made inside `reviews.start`.

**I-9-B1.6. A reviewed claim's page renders.** The template reads `review["items"]`. Test: `test_every_response_is_kept_and_which_one_a_reviewer_was_shown` now publishes and fetches the claim page through the HTTP route, with a published disagreement and two rounds.

**I-9-B1.7. A failed publication is read as one.**
- The overview treats content without `readiness` as withheld, and says so.
- `status` takes readiness from the run's latest publication that kept an assessment. It says which version that was, and whether the latest publication failed.

Test: the status test inserts a failed publication and reads it through `relay ingest status --json` and `/understanding?publication=ID`.

**I-9-B1.8. Dashboard masking.**
- Every Understanding page masks the names of files any run of the project found matching the sensitive-file rules, wherever they are written, keys included.
- The component and the `keep` query are masked too.
- Every section refuses a component the version does not have, with a 404, and does not echo it.

Tests: a unit test of the masking, and 404s from three sections.

**I-9-B1.9. Refresh applies the replacement it asked for.** A claim the Product Owner rejected may be addressed although it is current and of no impact. The rejected-claim test now runs through `resolutions.record` and `end_stage` to publication. The successor is current, and the predecessor is stale, superseded and still rejected. Its trigger is a new file no author was given, so the claim is a target only because it was rejected.

**I-9-B1.10. An open challenge of a gate's interface holds `verified` up.** The dispute set is every claim the component's gates rest on: those under outcomes and failure modes, and the interface and dependency claims. The gate is renamed "no claim it rests on is in dispute", and its `rests_on` lists the claims. Test: `test_an_open_challenge_of_the_interface_a_component_rests_on_holds_it_up`, open and then dismissed, with nothing else changed.

**I-9-B1.11. Review history credits by revision.**
- New manifests record each item's response revision beside its digest. An attempt is credited with that revision.
- An older manifest's digest is credited where one revision has it. Where several do, it is listed under `perhaps_shown_to`, which the page says cannot be told.

Test: rebuttals A, B, then A again as a distinct document, each credited with its own attempt.

**I-9-B1.12. The dashboard shows what the publication holds.**
- Provenance reads the call through the proposal as well, as everywhere else.
- The behaviours page reads `text`.
- Verification shows each command's argument list, each execution's identity, state, outcome and exit code, and the baseline history worked out by `readiness.history_of`.

Tests: the claim page of a discovered claim names the model, the behaviours page shows the part's words, and a unit test covers the verification view.

**I-9-B1.13. A challenge is of the occurrence selected.**
- `relay challenge --version N` names a theory version. Its run must agree with `--run`, and it must show the claim. The version is recorded and shown in the receipt.
- The claim page's command gives `--run` and, for an accepted version, `--version`.
- Supersession is read from `impact.state`.

Tests: `test_a_challenge_is_of_the_occurrence_the_page_selected`, and the claim page's command.

**I-9-B1.14. Status is of the run asked about.**
- `discover --finish`, `verify recover` and `questions` name `--run`.
- `challenges_open` counts the challenges of this run's claims' lineages.
- Where status saw the trunk move, `applies_now` says no, with both commits.

Test: the status test.

**I-9-B1.15. A continued behaviour session is told how its behaviour stands.** When the host resumes the provider's session, what the person typed is preceded by the subject's standing, as data. Test: the behaviour-session test, through `host._with_subject` after a newer version is accepted. It is not driven through two launched turns, because the session fixture's project has no ingest theory.

## What I know is thin

- **The rename overlay's scope** has no test of its own.
- **B1.15 is tested at the function the host calls,** not through two launched turns.
- **`status` reports readiness as assessed.** Where it saw the trunk move it says that readiness no longer applies. Otherwise it points to `relay ingest readiness`.
- **Sensitive names are masked by exact path.** A rationale that names such a file by another spelling is not caught.
- **No real provider has run any of this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-9 as built), saying for each finding whether a real entry point can reach it.
