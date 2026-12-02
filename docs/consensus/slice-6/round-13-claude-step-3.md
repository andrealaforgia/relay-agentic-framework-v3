# Slice 6, step 3: the rest (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**Costs frozen at the story gate (S6-1.9).** Where a story's gate is made, for a person or for a policy, its manifest gains `costs`: the story's account as it stands then, from `usage.story_account`. That is the calls admitted for work of that story, with calls, tokens, the provider's charge, Relay's estimates and what is unknown, by role, as `relay costs` gives them. Apart, under `of_the_feature_and_no_story`, is the account of the feature's work that belongs to no story: the roadmap's proposal and its review. The manifest is hashed as before, so the digest covers the costs.

**`relay costs --story S1`.** The same account as it stands now, with the feature's own work printed apart. Refused with a feature name or `--summary`, and for a story that is not the project's.

**Pause and cancel written down.** `USAGE.md` has a section saying what each stops, what a running call does, what resume takes up, and that a cancelled feature's calls are counted once and never applied. No code of pause or cancel changed in this step.

**The cancellation histories, in both orders** (`test_cancellation_costs.py`), through an admitted call:

- cancelled, then the reply recorded; and the reply recorded, then cancelled before it is applied;
- in both: the call ends `overtaken`, neither effect runs, the feature's account has the call once with its tokens, recording it again adds nothing, and after `feature.cancelled` the ledger has no gate, approval, release or autonomy event, and no work is owed.

**Scenarios 8 and 9, by name** (`test_scenario_9.py`), a feature of three stories.

- **Scenario 8:** with no policy S1 waits for the person and S2 is not started; approved, S2 is released. With a policy for one story, S2 is approved by it and S3 is released.
- **Scenario 9**, with a policy for two:
  - S1 is approved by the policy;
  - on S2 an open question refuses the assessment, and nothing is approved until it is answered and its work reconfirmed;
  - a feature budget used up refuses it again, until raised;
  - S2 is then approved, the policy ends for stories, and S3 is released;
  - S3's gate waits for the person and says the limit that ended the policy;
  - S1's gate is read by its identity: its verdict, its costs, the policy revision and its digest, equal to the event's.

D-22 was recorded with the design.

## Where this departs from the contract

- **Scenario 9 is driven through the services, not through workers,** and has no restart. The read by gate identity is from the database alone, so a restart would not change it, but none is performed.
- **A blocking Sentinel finding under autonomy is not driven here.** A policy approves only where a gate would open, and the existing review-gate tests show a blocking finding keeps a story from its gate.
- **The cancellation history has no second feature** whose project budget the late usage reaches. Step 1's test of late use after a cancel covers the budget side.

## What I know is thin

- **The frozen costs are not compared with a later, larger account** in a test: no late result is driven after a gate opens.
- **`relay costs --story` is tested through `story_usage`,** not through the command.
- **A story's account is by `assignments.story_id`.** Work of a behaviour is counted to its story only if its assignment carries the story.
- **Session turns are in no story's account,** and in no feature's.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 6 step 3 as built), saying for each finding whether a real entry point can reach it.
