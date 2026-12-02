# Relay Ingest, slice I-4: behaviour discovery (design, version 2)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-1-astra-design-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this design (D-8).

All eight findings are taken. The behaviour entity, the one validator and the one ingestion-call mechanism stay, as you would keep them. Version 1 stands except where these change it.

## What a document says is not what is intended (I-4.1)

**`intended` is not given in I-4, by any route.** A claim with a checked citation into a document shows that a document says something. It does not show that the document has authority.

- A separate fact, in text, JSON and Markdown: **"a document says"**, with the claim and the citation.
- `intended` stays unset until Relay can name the Product Owner's decision, or the authority of the artefact, behind it. That is slice I-6.
- **AC-03 stays open.** I-4's fixture is a disagreement between source and a document, and is called that. AC-03 is closed when a rule the Product Owner confirmed takes part in that history.

So of the brief's four dimensions I-4 can give one, `inferred`. It says so wherever it shows them.

## What earns `inferred`, and what earns "a document says" (I-4.2)

**The citation earns it, not the word the proposer chose.**

- **`inferred`:** a recorded claim with at least one checked citation whose relationship is `supports`, into a file the inventory classified as **source or test**. Whether the claim was asserted `supported` or `inferred` changes nothing: both are shown as asserted, and the dimension is the same.
- **"A document says":** a recorded claim with at least one checked `supports` citation into a file the inventory classified as **documentation**.
- **Anything else earns nothing:** a claim with no citation; a claim called `implemented` whose only citation is into a README, which earns "a document says" and not `inferred`; a citation into configuration, a manifest, a build file or CI, which is shown as cited and earns neither in I-4.
- **`basis` is shown as said, and is not what decides.** A claim that says `implemented` and cites only a document is shown as that mismatch.
- **Every dimension names what earned it:** the claim, and the citation.
- **Wherever a dimension is shown, so is "nothing was run".**

AC-02's test: two proposers cite the same unexecuted test, one asserting `supported` and one `inferred`. Both behaviours are `inferred`, by that citation; neither is observed.

## Disagreement, established or only reported (I-4.3)

A dimension is never earned through a `contradicts` edge. Three things are told apart:

- **An established conflict:** among the claims one part of a behaviour rests on, one that earned `inferred` and one that earned "a document says", related by `contradicts` in either direction. Both are kept as they are.
- **A reported disagreement:** two claims under a behaviour related by `contradicts` where either has earned nothing. Shown as reported and not established.
- **A disputed footing:** a claim the behaviour rests on is disputed by something outside the behaviour, such as a claim of a later proposal. The behaviour is shown as resting on a disputed claim, naming what disputes it.

`--conflicts` returns the first. `--disputed` returns any of the three. Both directions of the edge are tested for each.

## A claim supports a part, not a behaviour (I-4.4)

**Each outcome, failure mode and precondition names the claims it rests on.** A behaviour has no `rests_on` of its own.

```json
{"key": "b1", "capability": "Pricing", "component": "billing",
 "stimulus": "A net amount is priced.",
 "preconditions": [{"text": "A VAT rate is configured.", "rests_on": [{"key": "c3"}]}],
 "outcomes": [{"text": "The gross amount is returned, net plus VAT.", "rests_on": [{"key": "c1"}]}],
 "failure_modes": [{"text": "A negative amount is refused.", "rests_on": [{"key": "c2"}]}]}
```

- Each part is shown with what it earned and by which claim and citation, or as **"nothing recorded under it"**, in every view.
- A behaviour is recorded if at least one of its outcomes or failure modes rests on a recorded claim. Its other parts are recorded as they were written, each with what stands under it.
- The behaviour's own line is a count: "2 of 3 parts inferred; 1 with nothing recorded under it". It is never just "inferred".

The acceptance test is yours: `c1` under the outcome, `c2` under the failure mode, `c2` refused. The behaviour is recorded; the failure mode is shown with nothing under it, in the list, in `show`, in JSON and in `claims.md`.

## What is refused, and where (I-4.5)

- **A model's reply** is held to a schema with no field for any dimension and no other fields. A reply that carries one is not the reply that was asked for: the call gives nothing, as any reply of the wrong shape does. Nothing of it is judged.
- **An operator's document** is judged part by part. A behaviour with a field Relay does not know, `observed` among them, is refused alone, with check `fields`; its siblings are judged.
- Version 1's table said such a behaviour was recorded with a warning. It is refused.
- **`rests_on` is a list of `{"key": …}` or `{"claim": …}`,** as relations are. A model's schema has `key` only: a model cannot name a claim of another proposal. An operator's `claim` must be of the same run.

Tests: an invalid behaviour beside a valid one through both entry points; an operator's reference to a claim of another run.

## A new schema for a document with behaviours (I-4.6)

**`relay.ingest.proposal/2` is the schema that may carry `behaviours`.**

- A `/1` document is judged exactly as it is today. If it has a `behaviours` member, that member is not read, as it is not read now, and from this slice the receipt of a new submission says so and names `/2`.
- A receipt already held for `/1` bytes is returned unchanged on replay.
- The same behaviours handed in as `/2` are another document, with another digest, and are recorded once.

Test: a receipt made by the shipped parser for a `/1` document with `behaviours`; its replay after the change; then the `/2` submission.

## Stage, through recovery and accounting (I-4.7)

- **A call's stage is part of its record,** with the schema its reply was asked under. A reply is applied by the stage and schema it was recorded with, whatever stage the command that finds it was asked for.
- **A command that finds a reply of another stage** applies it, returns that call's receipt naming its stage, and makes no call of its own: no slot is consumed. This is I-3's rule for a recovered reply, said for two stages.
- Tests: an architecture reply waiting when `--stage behaviour` is run, and the reverse; `--finish`; both stages competing for the last slot.
- **Coverage is by stage.** The architecture view counts architecture calls; the behaviours view, behaviour calls.
- **The command's success path is tested through the command,** with a stand-in executable in place of the client, a boundary pass recorded for it, and the installation told to use it: its tool list, role, stored stage and receipt. This is the gap I-3 closed with, and I-4 closes it for both stages.

## Publication and the catalogue (I-4.8)

- **A `/2` document with no claims and a behaviour resting on a recorded claim of the run** is a proposal like any other: a receipt, the links, a claims revision with its digest, and `claims.md`, which agree after replay and after the file is deleted and made again.
- **The catalogue says what was looked for.** Under each component: no behaviour call has covered it; or which calls did, what each was asked, how each ended, and how many behaviours it proposed, nought included.
- **`knowledge/behaviours.yaml` is deferred,** and recorded as that, as `architecture.md` was.

## What I know is thin

As version 1, and:

- **Of four dimensions, I-4 gives one.**
- **"Source or test" is the inventory's classification,** by a file's name, place and first bytes.
- **A citation into source shows the lines exist.** That they bear out the part they are put under is not checked.
- **AC-03 is not met by this slice.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-4's design), saying for each finding what it concerns.
