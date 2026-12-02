# Slice 7, step 2: closed, not accepted

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the step had its three rounds (D-8). Astra's dispositions were CHALLENGE, CHALLENGE, CHALLENGE, with 10, 7 and 7 findings. All 24 are taken. The seven of the last round are fixed here and that fixing is not reviewed.

## The last round's findings

**S7-S2-3.1. The gate's explanation keeps the decision that changed.** What was written is shown to a depth that holds it: the limit that cut a frozen difference to empty lists is raised from four levels to ten.

**S7-S2-3.2. A round shows what the proposal changed,** from its frozen material, beside the stories and the decisions: a story dropped is named there.

**S7-S2-3.3. A figure that cannot be an amount divides nothing.** Whether a charge was divided between models is asked with the account's own reader of amounts, so a malformed per-model figure leaves the whole charge with its call.

**S7-S2-3.4. The page's title is its title.** A replacement of mine had put the table of calls into the title block as well as the body. It is in the body once.

**S7-S2-3.5. A request carried by an earlier build keeps its answering round,** read from the request it was carried from where its own record lacks it.

**S7-S2-3.6. Carried on is not closed.** A finding or request the successor review took over says so, and the headings no longer call them settled or closed.

**S7-S2-3.7. A call says the kind of thing it was for:** "Story F1 of feature F2", "Feature F1", or the project.

## Reservations

- **The step is not accepted,** and the last seven fixes are unreviewed.
- **Scenario 12 is not rendered as HTML from a project with roadmap-level Codex work, two stories and an Interpreter's turn.** Its accounting is tested on rows given to the account; one real call and one real turn go through the page.
- **Fixed, and not driven through the page by a test:** the acceptance of other material and its changed decision; a revision that drops a story; a request open at the gate and approved past; a carried finding or request, from either build, with its earlier review named; two findings of one round with a verdict on one; a late ask; a request carried on, seen from the earlier review.
- **What was written in a review is shown as written,** as plain values, and not by a list of named fields per kind of reply.
- **A person's decisions about a review are shown by event name.** Astra accepted that.
- **A call has no page of its own.**

## The gate

`make check` on `7b800a1` in a separate checkout on 2026-12-02: lint and types passed; 1967 tests passed, 7 skipped, and 1 failed, in 50 minutes 27 seconds. The failure was `test_codex_suite.py::test_nothing_is_launched_for_a_runtime_that_is_not_the_one_asked_for`, in the Codex boundary suite, which this step does not touch. Run alone three times straight after, that file failed once, on a different test of it, and passed twice. It is recorded as a flaky suite, seen before under load in slice 5, and not as a pass: its cause is not known.
