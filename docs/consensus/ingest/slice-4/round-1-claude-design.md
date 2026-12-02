# Relay Ingest, slice I-4: behaviour discovery (design)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this design (D-8). Slices I-1 to I-3 closed not accepted; their records are in `../slice-1`, `../slice-2` and `../slice-3`.

The brief (`docs/INGEST.md`, sections 4.4 and 15): "Add Behaviour Archaeologist and classifications with contradictory source/intent fixture." AC-02: static inference is not observation. AC-03: contradictory intent is retained, with both claims and their evidence, and marked for investigation.

## What I-4 is

**A behaviour: something the system does that can be seen from outside it, described by its stimulus, its preconditions, its outcomes and its failure modes, grouped under a capability and a component. And what Relay can honestly say about how it knows.**

A behaviour is not a new kind of evidence. It rests on claims, which I-2 judges and I-3 can supply. I-4 adds the entity, the rule for what may be said of how a behaviour is known, a second stage of ingestion call to propose behaviours, and a view.

No model is called in building this: stand-in provider throughout (D-20).

## How a behaviour is known: four dimensions, none asserted

The brief has four classifications, as dimensions that can hold together: observed, inferred, intended, desired. **In I-4 none of them is taken on anyone's word. Each is derived from the claims a behaviour rests on, by a rule, and two of the four cannot be reached yet.**

| Dimension | When Relay says it | In I-4 |
| --- | --- | --- |
| **Observed** | It was witnessed by running something at a pinned revision and environment | Never. Nothing is run until slice I-5. A behaviour proposed as observed is recorded without that dimension, and the receipt says it was asked for and not given |
| **Inferred** | It rests on at least one recorded claim whose basis is `implemented`, asserted `supported`, with a checked citation | Derived |
| **Intended** | It rests on at least one recorded claim whose basis is `documented_intent`, asserted `supported`, with a checked citation | Derived, and shown as **"intended, by a document"**. The brief's intended is the Product Owner's word, or an artefact the Product Owner holds authoritative. Neither exists before slice I-6. Until then a document says what a document says |
| **Desired** | Someone proposes it as future behaviour | Never from a model: the Behaviour Archaeologist describes what is, and a proposed future is refused. Not taken from an operator in I-4 either: it has no decision to rest on |

**A behaviour that rests on no recorded claim is refused.** One that rests only on claims asserted `inferred` or `unknown`, with no checked citation, is recorded with no dimension, and shown as "described, and not established": said plainly, not hidden.

**AC-02 falls out of the rule.** A test that suggests an API's behaviour gives a claim with a citation into the test: the behaviour is inferred. Nothing ran: it is not observed, and cannot be made so by saying it.

## Conflicts

**A behaviour is in conflict where what is implemented and what is intended, for that behaviour, contradict.** Precisely: among the claims it rests on, a recorded `implemented` claim and a recorded `documented_intent` claim related by `contradicts`, in either direction.

- Both claims are kept, each with its own citations. Neither is altered, hidden or preferred.
- The behaviour is shown with both dimensions and the conflict, naming the two claims.
- `relay ingest behaviours --conflicts` lists every one: this is "marked for investigation" until slice I-6 gives a question to open and a Product Owner to answer it.

**AC-03, as far as I-4 can go:** the intent in the fixture is a document's, not the Product Owner's confirmed rule. That is said in the view and here. The same rule serves when I-6 adds confirmed intent.

## A proposal may carry behaviours

`relay.ingest.proposal/1` gains an optional `behaviours`, beside `claims`:

```json
{"key": "b1", "capability": "Pricing", "component": "billing",
 "stimulus": "A net amount is priced.",
 "preconditions": ["A VAT rate is configured."],
 "outcomes": ["The gross amount is returned, net plus VAT."],
 "failure_modes": ["A negative amount is refused."],
 "rests_on": ["c1", "c2"]}
```

- **`rests_on` names claims by key, of the same proposal, or by identity, of the same run,** in the two forms relations already use.
- **Judged after the claims.** A reference to a claim that was refused, or is not there, is dropped and noted. A behaviour left resting on nothing is refused. The graph's rules for claims are unchanged.
- **Bounds:** 200 behaviours a proposal; 20 items in each list; each text within the bound for a statement; unstorable text refuses the behaviour and not its siblings.
- **`component` is a path of the checkout,** within the run's scope and, for a call's proposal, within what the call was asked: as a claim's scope is.
- A document with no `behaviours` is judged exactly as before, and an operator may hand in behaviours as they may claims.

## The Behaviour Archaeologist

**A second stage of the ingestion call of I-3, and nothing new around it.** `relay ingest discover --stage behaviour`. Everything of I-3 holds as it is: the approval, the allowance, the stated policy and the boundary pass, read again at admission; the package; one live call and one provider a run; ownership; recovery; one account.

- **Role `behaviour-archaeologist`,** read-only tools. Its definition is the existing `alf-atdd-developer`, which the brief names for behaviour expertise, loaded as every role's is.
- **Its briefing** asks for behaviour that can be seen from outside: what comes in, what must hold, what comes out, how it fails. It says that nothing was run and nothing may be reported as observed; that intent is reported only where a document states it, as a separate claim with its own citation; that where the code and a document disagree both are to be reported and related by `contradicts`; and that no intent is to be invented. As in I-3 it holds no source and names no path.
- **Its reply** is claims, as the Archaeologist's are, and behaviours that rest on them by key. The schema has nowhere to say observed, inferred, intended or desired: the dimensions are Relay's to derive.
- **The package is the same package.** Tests are in it where they are in scope: they are where much behaviour is written down.

## What is stored

- `ingest_behaviours`: identity, run, proposal, key, capability, component, stimulus, preconditions, outcomes, failure modes.
- `ingest_behaviour_claims`: which claims a behaviour rests on.
- The stage of an ingestion call may be `behaviour`.
- Nothing stores a dimension or a conflict. Both are derived when read, from the claims as they then stand, so that a claim disputed later changes what its behaviours show.

## What can be read

- **`relay ingest behaviours [--run RUN] [--capability C] [--conflicts] [--json]`:** by capability, then component. Each behaviour with its stimulus, preconditions, outcomes and failure modes; how it is known, in the words above; the claims it rests on, to be followed by identity; its conflict if it has one; and who proposed it.
- **`claims.md`** gains a section of behaviours where a run has any. A revision recorded before a run had behaviours renders as it did.
- The receipt of a proposal says, for each behaviour, whether it was recorded, which references were dropped, and whether it was proposed with a dimension that was not given.

## Tests, on a stand-in

- **AC-02:** a behaviour resting on a claim that cites a test: inferred, and not observed; and one proposed as observed, by an operator's document carrying that word in a field the schema does not have, is refused as not a proposal's to say.
- **AC-03:** code that computes one VAT rate and a document that states another; two claims, a contradiction, one behaviour resting on both: both dimensions, the conflict named, both claims intact with their citations.
- A behaviour resting on a refused claim alone; on one refused and one recorded; on nothing.
- A behaviour with no checked citation behind it: recorded, with no dimension.
- A claim disputed by a later proposal: the earlier behaviour's view changes.
- The Behaviour Archaeologist's request, exactly, as I-3's test has the Archaeologist's; a reply that tries to carry a dimension.
- A document with no behaviours, judged as before; the existing revisions' digests unchanged.
- The view, and its filters.

## What I know is thin

- **Nothing is observed in I-4,** and nothing can be until I-5.
- **"Intended" is a document's word,** not the Product Owner's.
- **A behaviour is a description a model or a person wrote.** Relay checks that the claims under it cite lines that exist. It does not check that the description follows from them.
- **Capabilities are names the proposer chose.** Two proposals may name one capability two ways.
- **A conflict is found only where someone related the two claims.** An unstated contradiction is not found.
- **No executable traces, UI flows or messages:** static files only.
- **No real provider has run I-3, and none will run this.**

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice I-4's design), saying for each finding what it concerns.
