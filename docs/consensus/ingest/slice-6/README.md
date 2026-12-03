# Relay Ingest, slice I-6: how it closed

Provenance: written by Claude (Fable 5.2) on 2026-12-03. Not reviewed.

**Neither the design nor the slice as built was accepted.** Astra reviewed the design in three rounds and the slice as built in three (D-8), and challenged every time. Fifty-one findings in all: twenty-one of the design, thirty of the slice as built, each of those reachable through a shipped command. All were taken. The nine of the last round are fixed and tested, and **those fixes are not reviewed.**

**No real provider has been called.** Everything was built and tested on stand-ins: a stand-in provider object, and an executable standing in for the Codex client behind the real Codex adapter.

| Round | From Claude | From Astra | Disposition |
| --- | --- | --- | --- |
| Design 1 | `round-1-claude-design.md` | `round-1-astra-design-review.md` | CHALLENGE, 8 findings |
| Design 2 | `round-2-claude-design-v2.md` | `round-2-astra-design-review-2.md` | CHALLENGE, 7 findings |
| Design 3 | `round-3-claude-design-v3.md` | `round-3-astra-design-review-3.md` | CHALLENGE, 6 findings |
| Contract | `round-4-claude-build-contract.md` | not reviewed | |
| Built 1 | `round-5-claude-as-built.md` | `round-5-astra-review.md` | CHALLENGE, 12 findings |
| Built 2 | `round-6-claude-fixes.md` | `round-6-astra-review-2.md` | CHALLENGE, 9 findings |
| Built 3 | `round-7-claude-fixes-2.md` | `round-7-astra-review-3.md` | CHALLENGE, 9 findings |

## The last round's findings, and what was done

**I-6-B3.1. A response's recipients are those of the response that was shown.** A manifest records, with each item it showed, the digest of the response shown and whom that response was designated for. Whether an earlier reviewer's words may go to another provider is decided by that record. A manifest that does not have it establishes no permission, and the words are withheld. Test: a challenge raised on a response designated for Codex alone is not sent to Claude, whatever is designated since.

**I-6-B3.2. Restrictions are carried through every round.** A manifest records the earlier attempts whose words it was shown, and theirs. Every check of an earlier item is made of its attempt and of all it inherited. Test: Codex is shown a working file in round one, quotes it in a request, raises a challenge on that request in round two, and the approval narrows: round three sends Codex nothing of the challenge.

**I-6-B3.3. A reviewer's words and a response are kept as written.** A challenge's statement, what it asked to be looked into, what would resolve it, and a response's statement are stored as they came, stripped only at their ends, so that what is known to be secret in them is matched as it is when they are next sent. Test: a known value with two spaces in a request and in a response; neither of its words is in the next round.

**I-6-B3.4. A round that has been settled is not asked again.** Admission compares the round an attempt was prepared for with the review's next round, under its lock. Test: two commands prepare round two; one settles it; the other is refused and spends no call.

**I-6-B3.5. A refused verdict settles nothing.** A request is marked informed only after the challenge raised on its answer has been taken. `maintain` is refused where no challenge of the claim was shown. Tests: a challenge citing lines that were not given leaves the request as it was; a request maintained is refused.

**I-6-B3.6. An attempt that sends nothing takes the project's lock first,** and its claims revision under it.

**I-6-B3.7. A review is recorded with its first attempt.** The review's row, its event and its revision are written in the transaction that admits its first call, or that records that nothing could be sent. A caller lost before that leaves no review; a refusal before admission leaves none. Test: the caller lost before admission.

**I-6-B3.8. Recovery says which runs it changed.** `calls.recover` returns the runs of reviews it ended, and `discover --finish` publishes them with the runs whose replies it applied.

**I-6-B3.9. A response is judged whole or not at all.** More than 1 MiB is refused before anything is parsed or looked up.

Found on the way, in my own change of the round before: what is assembled for a round did not include the files that the authors of an earlier attempt's claims were given, so a round that should have gone was withheld. It does now.

## Breakage

Fifty guards broken one at a time across the slice. Forty-six were caught at once. Four survived, each closed by a test:

- that `--intended` names a claim in the conflict (the tests had tried it only where another check refused first);
- that a call sends no review request past its limit (an earlier step kept every request within it);
- that information cites lines (an empty citation had been tried only on a rebuttal);
- that a reviewer's words go only where the response it was shown was designated (in the test, another rule withheld them first). A test now has nothing else in the way.

## Where it departs from the build contract

- **`counterpart.ingest` has no command.** It is a setting of the installation.
- **Counterevidence is kept with its item,** as path, lines and version, and not as rows of the claims' evidence.
- **A successor is a recorded claim that proposes to supersede the conceded one,** named by the concession.
- **The Claude reviewer's path through the command** is not driven with a stand-in executable. Codex's is.

## Reservations

- **Neither the design nor the slice as built was accepted,** and the last nine fixes are not reviewed.
- **No real provider has run I-3, I-4 or this.** What a model does with the review briefing is untried.
- **AC-03 is not closed.** The live views show the confirmed rule, the contrary implementation and the marker for investigation. That they survive publication of the theory is the publishing slice's to assert.
- **Independence is by what a reviewer is given.** Nothing checks the model.
- **A reviewer sees the evidence cited for and against its claims,** in windows for a large file, and nothing else. It cannot look elsewhere for counterevidence.
- **Disclosure is all or nothing.** A claim from a call that was given anything the reviewer may not be given is not reviewed by it; an earlier reviewer's words go on only if everything its attempt, and those before it, were sent may be given now.
- **A person's text goes nowhere without a designation,** for one provider at a time. Relay cannot know what a person quoted.
- **Claim statements are normalised when a claim is recorded,** as I-2 does: a known value with a run of spaces in a statement is not matched as the secret it was. Decisions, reviewers' words and responses are kept as written.
- **Uncited claims, and claims citing the whole of a large file, are never reviewed.**
- **Two lock orders were made one by reading the code.** `review` against `forget` is not raced by a test.
- **Exhaustion, and cleanup of what a lost caller left, happen when a command next touches the run.**
- **`counterpart.ingest` is the installation's:** two projects cannot differ.
- **No model writes responses or questions. Ingest questions are not in `relay inbox`.**
- **Codex's calls have no price.** They count against a run's calls and are shown as of unknown cost.
