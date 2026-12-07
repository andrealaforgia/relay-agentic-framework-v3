"""Ingest, slice I-4: behaviours, handed in as an operator hands them in. How each part of
one is known is derived from the claims under it, and is never taken on anyone's word."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import behaviours, claims, runs
from relay.persistence.ledger import read_events
from tests.ingest_repository import make_repository, run
from tests.integration.person import with_no_terminal
from tests.integration.test_ingest import count, register

BY = "operator:test"


@pytest.fixture
async def shop(database: AsyncConnectionPool, tmp_path: Path) -> Path:
    root = make_repository(tmp_path).resolve()
    (root / "docs").mkdir()
    (root / "docs" / "pricing.md").write_text("# Pricing\n\nVAT is charged at 25 per cent.\n")
    (root / "settings.yaml").write_text("vat_rate: 0.2\n")
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "a document and a setting")
    await register(database, "shop", root)
    return root


class Handing:
    """Hands proposals in for one run, and reads back what Relay then shows."""

    def __init__(
        self, database: AsyncConnectionPool, identity: str, commit: str, content: dict[str, str]
    ) -> None:
        self.database, self.identity, self.commit, self.content = (
            database,
            identity,
            commit,
            content,
        )

    def claim(
        self, key: str, path: str | None = None, lines: list[int] | None = None, **more: Any
    ) -> dict[str, Any]:
        said = {
            "key": key, "kind": "behaviour", "statement": f"Statement of {key}.", "scope": ".",
            "status": "supported" if path else "inferred", "confidence": "low",
            "confidence_rationale": "a test", **more,
        }  # fmt: skip
        if path:
            said["evidence"] = [{"path": path, "lines": lines or [1, 1], "content": self.content[path],
                                 "relationship": "supports", "rationale": "cited"}]  # fmt: skip
        return said

    def document(
        self,
        given_claims: list[dict[str, Any]],
        given: list[dict[str, Any]],
        schema: str = behaviours.SCHEMA,
    ) -> bytes:
        return json.dumps({"schema": schema, "run": self.identity, "commit": self.commit,
                           "claims": given_claims, "behaviours": given}).encode()  # fmt: skip

    async def hand_in(
        self, given_claims: list[dict[str, Any]], given: list[dict[str, Any]], **more: Any
    ) -> dict[str, Any]:
        return await claims.propose(
            self.database, self.document(given_claims, given, **more), project="shop", by=BY
        )

    async def shown(self) -> dict[str, dict[str, Any]]:
        found = await claims.read(self.database, self.identity)
        return {each["key"]: each for each in behaviours.shown(found, claims.shown(found))}


def part(text: str, *keys: str, **more: Any) -> dict[str, Any]:
    return {"text": text, "rests_on": [{"key": each} for each in keys], **more}


def behaviour(key: str, outcomes: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {"key": key, "capability": "Pricing", "component": "billing",
            "stimulus": part("A net amount is priced."), "outcomes": outcomes, **more}  # fmt: skip


@pytest.fixture
async def handing(database: AsyncConnectionPool, shop: Path, shell: dict[str, str]) -> Handing:
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)
    found = await runs.read(database, made["run"])
    assert found is not None
    return Handing(
        database,
        made["run"],
        found["commit_hash"],
        {each["path"]: each["content"] for each in found["rows"]},
    )


TEST, CODE, DOC, SETTING = (
    "billing/tests/test_vat.py",
    "billing/vat.py",
    "docs/pricing.md",
    "settings.yaml",
)


async def test_static_inference_is_not_observation(handing: Handing) -> None:
    """AC-02, I-4.2: a test that suggests behaviour makes it inferred, whatever its
    proposer asserted; nothing ran, and nothing can be said to have been observed."""
    one = await handing.hand_in(
        [handing.claim("says", TEST)], [behaviour("b-supported", [part("VAT is added.", "says")])]
    )
    two = await handing.hand_in(
        [handing.claim("thinks", TEST, status="inferred")],
        [behaviour("b-inferred", [part("VAT is added.", "thinks")]),
         {**behaviour("b-observed", [part("VAT is added.", "thinks")]), "observed": True}],
    )  # fmt: skip

    assert [each["key"] for each in one["behaviours"]["recorded"]] == ["b-supported"]
    assert [each["key"] for each in two["behaviours"]["recorded"]] == ["b-inferred"]
    [refused] = two["behaviours"]["refused"]
    assert (refused["key"], refused["check"]) == (
        "b-observed",
        "fields",
    ) and "Relay's to derive" in refused["reason"]
    shown = await handing.shown()
    for key, asserted in (("b-supported", "supported"), ("b-inferred", "inferred")):
        outcome = next(each for each in shown[key]["parts"] if each["kind"] == "outcome")
        assert outcome["state"] == behaviours.INFERRED
        # What earned it is named: the claim, and the citation into the test.
        assert outcome["earned_by"][0]["citations"][0].startswith(f'"{TEST}":1-1 @ commit')
        assert outcome["claims"][0]["asserted_status"] == asserted
        assert (shown[key]["observed"], shown[key]["intended"], shown[key]["desired"]) == (
            False,
            None,
            None,
        )
        assert shown[key]["nothing_was_run"] is True and shown[key]["inferred"] == "in part"
        stimulus = shown[key]["parts"][0]
        assert (stimulus["kind"], stimulus["state"]) == ("stimulus", behaviours.NOTHING)


async def test_a_document_that_says_otherwise_is_kept_beside_what_the_code_does(
    handing: Handing,
) -> None:
    """I-4.1, I-4-R3.3: source against a document. Both claims are kept; nothing is
    intended; and the document is never shown as agreeing. AC-03 is not met by this."""
    await handing.hand_in(
        [
            handing.claim("code", CODE, [2, 2], statement="VAT is 20 per cent.", basis="implemented"),
            handing.claim("doc", DOC, [3, 3], statement="VAT is 25 per cent.", basis="documented_intent",
                          relations=[{"type": "contradicts", "key": "code"}]),
            handing.claim("agrees", DOC, [1, 1], statement="There is pricing."),
        ],
        [behaviour("vat", [part("VAT is added at the rate.", "code", "doc")],
                   preconditions=[part("Pricing exists.", "agrees")])],
    )  # fmt: skip

    vat = (await handing.shown())["vat"]
    outcome = next(each for each in vat["parts"] if each["kind"] == "outcome")
    assert (outcome["state"], outcome["conflict"], vat["conflict"], vat["disputed"]) == (
        behaviours.INFERRED,
        True,
        True,
        True,
    )
    [otherwise] = outcome["a_document_says_otherwise"]
    assert otherwise["inferred"]["statement"] == "VAT is 20 per cent."
    assert otherwise["document"]["statement"] == "VAT is 25 per cent."
    assert otherwise["document"]["citations"][0].startswith(f'"{DOC}":3-3')
    assert outcome["a_document_says"] == [] and vat["intended"] is None
    [contradiction] = outcome["contradictions"]
    assert (
        "as its proposer reported it" in contradiction["form"] and contradiction["within_this_part"]
    )
    assert [each["statement"] for each in contradiction["claims"]] == [
        "VAT is 25 per cent.",
        "VAT is 20 per cent.",
    ]
    # A document that nothing disputes is shown as saying what it says.
    precondition = next(each for each in vat["parts"] if each["kind"] == "precondition")
    assert precondition["state"] == behaviours.DOCUMENTED
    assert precondition["a_document_says"][0]["statement"] == "There is pricing."
    found = await claims.read(handing.database, handing.identity)
    markdown = claims.render(found).decode()
    assert "**a document says otherwise.**" in markdown and behaviours.NOTHING_RAN in markdown
    assert "What is intended is not said here" in markdown
    assert len(found["claims"]) == 3  # both sides kept, as they were handed in


async def test_what_stands_under_a_part_is_one_of_four_things(handing: Handing) -> None:
    """I-4-R2.2, I-4.4: the citation earns the state, each part is counted once, and a
    part whose only claim was refused is shown with nothing under it, everywhere."""
    receipt = await handing.hand_in(
        [
            handing.claim("in-code", CODE),
            handing.claim("in-code-too", TEST),
            handing.claim("in-a-setting", SETTING),
            handing.claim("no-citation", status="unknown"),
            handing.claim("unknown-with-a-test", TEST, status="unknown"),
            handing.claim("readme-called-implemented", DOC, basis="implemented"),
            handing.claim("refused", CODE, [9, 9]),
        ],
        [behaviour(
            "states",
            [part("Returns the gross amount.", "in-code", "in-code-too"), part("Same text."), part("Same text.", "in-code")],
            failure_modes=[
                part("A setting decides the rate.", "in-a-setting"), part("Unknown.", "no-citation"),
                part("Unknown, with a test.", "unknown-with-a-test"), part("Refuses a negative amount.", "refused"),
                part("A README says so.", "readme-called-implemented"),
            ],
        )],
    )  # fmt: skip

    [recorded] = receipt["behaviours"]["recorded"]
    assert recorded["dropped_references"] == ["failure_mode 4 lost refused: that claim was refused"]
    states = (await handing.shown())["states"]
    by_part = {(each["kind"], each["position"]): each for each in states["parts"]}
    assert (
        by_part[("outcome", 1)]["state"] == behaviours.INFERRED
        and len(by_part[("outcome", 1)]["earned_by"]) == 2
    )
    assert by_part[("outcome", 2)]["state"] == behaviours.NOTHING
    assert by_part[("outcome", 3)]["state"] == behaviours.INFERRED  # worded alike, and another part
    assert by_part[("failure_mode", 1)]["state"] == behaviours.UNQUALIFIED
    assert by_part[("failure_mode", 1)]["claims"][0]["citations"][0].startswith(f'"{SETTING}"')
    assert by_part[("failure_mode", 2)]["state"] == behaviours.UNQUALIFIED
    third = by_part[("failure_mode", 3)]
    assert (
        third["state"] == behaviours.INFERRED and third["claims"][0]["asserted_status"] == "unknown"
    )
    assert (
        by_part[("failure_mode", 4)]["state"] == behaviours.NOTHING
        and by_part[("failure_mode", 4)]["claims"] == []
    )
    readme = by_part[("failure_mode", 5)]
    assert (
        readme["state"] == behaviours.DOCUMENTED and readme["claims"][0]["basis"] == "implemented"
    )
    assert states["parts_by_state"] == {
        behaviours.INFERRED: 3, behaviours.DOCUMENTED: 1, behaviours.UNQUALIFIED: 2, behaviours.NOTHING: 3,
    }  # fmt: skip
    assert sum(states["parts_by_state"].values()) == len(states["parts"]) == 9
    found = await claims.read(handing.database, handing.identity)
    markdown = claims.render(found).decode()
    assert "failure mode 4: Refuses a negative amount. **nothing recorded under it**" in markdown
    assert (
        "3 inferred; 1 a document says; 2 recorded, with no qualifying source or test citation; 3 nothing recorded under it"
        in markdown
    )
    # The parts, their order and what each rests on are the store's: made again the same.
    assert claims.render(await claims.read(handing.database, handing.identity)).decode() == markdown
    assert (
        found["revisions"][-1]["digest"]
        == __import__("hashlib").sha256(markdown.encode()).hexdigest()
    )


async def test_every_contradiction_that_touches_a_behaviour_is_shown_as_reported(
    handing: Handing,
) -> None:
    """I-4-R2.1, I-4.3, I-4.8: two tests that contradict; a contradicting citation; a
    claim of a later proposal; and a document with no claims of its own."""
    first = await handing.hand_in(
        [
            handing.claim("a", TEST),
            handing.claim("b", CODE, relations=[{"type": "contradicts", "key": "a"}]),
            handing.claim("alone", CODE),
            {**handing.claim("cited-against", CODE),
             "evidence": [{"path": TEST, "lines": [1, 1], "content": handing.content[TEST],
                           "relationship": "contradicts", "rationale": "the test says otherwise"},
                          {"path": CODE, "lines": [1, 1], "content": handing.content[CODE],
                           "relationship": "supports", "rationale": "the code"}]},
            handing.claim("u1", status="unknown"),
            handing.claim("u2", status="unknown", relations=[{"type": "contradicts", "key": "u1"}]),
        ],
        [
            behaviour("two-tests", [part("One thing.", "a", "b")]),
            behaviour("quiet", [part("Another.", "alone")]),
            behaviour("citation", [part("A third.", "cited-against")]),
            behaviour("uncited", [part("A fourth.", "alone")], failure_modes=[part("Disagreed.", "u1", "u2")]),
        ],
    )  # fmt: skip
    shown = await handing.shown()
    assert (shown["two-tests"]["disputed"], shown["two-tests"]["conflict"]) == (True, False)
    assert (shown["quiet"]["disputed"], shown["quiet"]["conflict"]) == (False, False)
    [by_citation] = shown["citation"]["parts"][1]["contradictions"]
    assert "a citation that contradicts a claim" in by_citation["form"] and by_citation[
        "citation"
    ].startswith(f'"{TEST}"')
    # Two claims that earned nothing and disagree: reported, and earning nothing by it.
    disagreed = shown["uncited"]["parts"][-1]
    assert (
        disagreed["state"] == behaviours.UNQUALIFIED
        and disagreed["contradictions"]
        and not disagreed["conflict"]
    )

    # A later proposal disputes a claim an earlier behaviour rests on.
    alone = next(each["claim"] for each in first["recorded"] if each["key"] == "alone")
    later = await handing.hand_in(
        [handing.claim("later", TEST, relations=[{"type": "contradicts", "claim": alone}])],
        [{"key": "by-identity", "capability": "Pricing", "component": "billing",
          "stimulus": {"text": "Priced."}, "outcomes": [{"text": "Rests on an earlier claim.", "rests_on": [{"claim": alone.upper()}]}]}],
    )  # fmt: skip
    assert [each["key"] for each in later["behaviours"]["recorded"]] == ["by-identity"]
    shown = await handing.shown()
    assert (
        shown["quiet"]["disputed"]
        and shown["by-identity"]["disputed"]
        and not shown["quiet"]["conflict"]
    )
    # A document with no claims, and a behaviour resting on a recorded claim of the run.
    only = await handing.hand_in(
        [], [{"key": "no-claims", "capability": "Pricing", "component": "billing", "stimulus": {"text": "Priced."},
              "outcomes": [{"text": "Rests on one.", "rests_on": [{"claim": alone}, {"claim": "00000000-0000-7000-8000-000000000000"}]}]}],
    )  # fmt: skip
    assert only["recorded"] == [] and only["behaviours"]["recorded"][0]["dropped_references"] == [
        "outcome 1 lost 00000000-0000-7000-8000-000000000000: no such claim in this run"
    ]
    replayed = await handing.hand_in(
        [], [{"key": "no-claims", "capability": "Pricing", "component": "billing", "stimulus": {"text": "Priced."},
              "outcomes": [{"text": "Rests on one.", "rests_on": [{"claim": alone}, {"claim": "00000000-0000-7000-8000-000000000000"}]}]}],
    )  # fmt: skip
    assert replayed == {**only, "replayed": True}
    found = await claims.read(handing.database, handing.identity)
    assert found["claims_revision"] == 3 and claims.render(found) == claims.render(
        await claims.read(handing.database, handing.identity)
    )
    assert [each.event_type for each in await read_events(handing.database, "shop")].count(
        "ingest.behaviours_judged"
    ) == 3


async def test_what_a_receipt_says_failed_and_what_refuses_a_whole_document(
    handing: Handing,
) -> None:
    """I-4-R2.6, I-4-R3.5, I-4.6: two fixtures, split where the transaction is."""
    good = handing.claim("good", CODE)
    twice = behaviour("same", [part("One.", "good")])
    before = len(await read_events(handing.database, "shop"))
    with pytest.raises(runs.Refused, match="a behaviour's key is used once"):
        await handing.hand_in([good], [twice, twice])
    with pytest.raises(runs.Refused, match="at most 200 behaviours"):
        await handing.hand_in([good], [behaviour(f"b{n}", [part("x", "good")]) for n in range(201)])
    for table in (
        "ingest_proposals",
        "ingest_behaviours",
        "ingest_behaviour_refusals",
        "ingest_claims",
    ):
        assert await count(handing.database, table) == 0
    assert len(await read_events(handing.database, "shop")) == before

    given = [
        behaviour("valid", [part("Stands.", "good")]),
        {**behaviour("a-field", [part("x", "good")]), "inferred": True},
        behaviour("a-part-field", [{**part("x", "good"), "state": "inferred"}]),
        behaviour("not-text", [{"text": 7, "rests_on": [{"key": "good"}]}]),
        behaviour("a-reference", [{"text": "x", "rests_on": ["good"]}]),
        behaviour("both-forms", [{"text": "x", "rests_on": [{"key": "good", "claim": "also"}]}]),
        behaviour("lost-everything", [part("x", "bad", "nowhere")]),
        behaviour("lost-one", [part("x", "good", "bad")]),
        {**behaviour("outside", [part("x", "good")]), "component": "../elsewhere"},
        {**behaviour("no-capability", [part("x", "good")]), "capability": " "},
        {
            "key": "no-stimulus",
            "capability": "Pricing",
            "component": "billing",
            "outcomes": [part("x", "good")],
        },
        {**behaviour("unstorable", [part("x", "good")]), "capability": "nul\x00"},
        behaviour("only-a-precondition", [part("x")], preconditions=[part("y", "good")]),
    ]
    document = [good, handing.claim("bad", kind="vibes")]
    receipt = await handing.hand_in(document, given)

    assert [each["key"] for each in receipt["behaviours"]["recorded"]] == ["lost-one", "valid"]
    why = {each["key"]: each["check"] for each in receipt["behaviours"]["refused"]}
    assert why == {
        "a-field": "fields", "a-part-field": "parts", "not-text": "parts", "a-reference": "rests_on",
        "both-forms": "rests_on", "lost-everything": "rests_on", "outside": "component",
        "no-capability": "capability", "no-stimulus": "parts", "unstorable": "text",
        "only-a-precondition": "rests_on",
    }  # fmt: skip
    lost = next(
        each for each in receipt["behaviours"]["refused"] if each["key"] == "lost-everything"
    )
    assert "outcome 1 lost bad: that claim was refused" in lost["reason"]
    assert "outcome 1 lost nowhere: not in this proposal" in lost["reason"]
    one = next(each for each in receipt["behaviours"]["recorded"] if each["key"] == "lost-one")
    assert one["dropped_references"] == ["outcome 1 lost bad: that claim was refused"]
    # The stored receipt and its replay agree with the command on what survived.
    assert await handing.hand_in(document, given) == {**receipt, "replayed": True}
    assert await count(handing.database, "ingest_behaviours") == 2
    assert await count(handing.database, "ingest_behaviour_refusals") == 11

    # A `/1` document with behaviours is judged as it always was, and says so.
    old = await handing.hand_in(
        [handing.claim("older", CODE)],
        [behaviour("ignored", [part("x", "older")])],
        schema=claims.SCHEMA,
    )
    assert "behaviours" not in old and "relay.ingest.proposal/2" in old["behaviours_not_read"]
    assert await count(handing.database, "ingest_behaviours") == 2
    again = await handing.hand_in(
        [handing.claim("older", CODE)],
        [behaviour("ignored", [part("x", "older")])],
        schema=claims.SCHEMA,
    )
    assert again == {**old, "replayed": True}
    fresh = await handing.hand_in(
        [handing.claim("older", CODE)], [behaviour("ignored", [part("x", "older")])]
    )
    assert [each["key"] for each in fresh["behaviours"]["recorded"]] == ["ignored"]
    assert await count(handing.database, "ingest_behaviours") == 3


# The stage: a call to a model about behaviour, on a stand-in provider (D-20).

from dataclasses import replace

from relay.ingest import approvals, calls
from relay.providers.claude import Outcome, ProviderResult
from relay.providers.definitions import AgentDefinition
from relay.providers.stream import Terminal
from tests.integration import test_ingest_calls as standing


def answering(
    given_claims: list[dict[str, Any]], given: list[dict[str, Any]] | None
) -> ProviderResult:
    said: dict[str, Any] = {"claims": given_claims}
    if given is not None:
        said["behaviours"] = given
    return ProviderResult(
        Outcome.RETURNED,
        Terminal({
            "type": "result", "subtype": "success", "is_error": False, "structured_output": said,
            "total_cost_usd": 0.0125, "usage": {"input_tokens": 100, "output_tokens": 20},
            "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 100, "outputTokens": 20, "costUSD": 0.0125}},
        }),
    )  # fmt: skip


def cited(key: str, path: str, **more: Any) -> dict[str, Any]:
    return standing.claim(key, path, [1, 1], kind="behaviour", **more)


@pytest.fixture
def means(database: AsyncConnectionPool, tmp_path: Path) -> calls.Means:
    async def stated(connection: Any) -> str | None:
        return standing.POLICY

    definition = AgentDefinition(
        "alf-atdd-developer", tmp_path / "agent.md", "0" * 64, None, False, "tests", "You test."
    )
    return calls.Means(
        packages=tmp_path / "packages", definition=definition, model="claude-sonnet-5-5",
        timeout=30.0, runtime=standing.RUNTIME, boundaries=standing.Passes(), stated=stated,  # type: ignore[arg-type]
        digest_of=standing.boundary_digest, watch=0.2, stage=calls.BEHAVIOUR,
    )  # fmt: skip


async def view_of(handing: Handing) -> dict[str, Any]:
    view: dict[str, Any] = (await calls.behaviours_of(handing.database, handing.identity))["view"]
    return view


class Killed(BaseException):
    pass


async def dies_once_returned(point: str) -> None:
    if point == "returned":
        raise Killed


async def test_a_behaviour_call_asks_for_behaviour_and_its_reply_is_judged_in_parts(
    handing: Handing, means: calls.Means
) -> None:
    """I-4.5, I-4.7: the stage's role, briefing and schema; and the reply applied by the
    schema its call recorded."""
    await standing.allowed(handing.database, handing.identity)
    provider = standing.StandIn(answering(
        [cited("adds", TEST), cited("says", DOC, basis="documented_intent")],
        [behaviour("vat", [part("VAT is added.", "adds", "says")])],
    ))  # fmt: skip
    done = await calls.discover(
        handing.database, provider, means, project="shop", run=handing.identity, again=True
    )

    assert (done["state"], done["stage"]) == ("applied", "behaviour")
    [request] = provider.requests
    assert "NOTHING WAS RUN" in request.briefing and "DO NOT INVENT INTENT" in request.briefing
    assert request.schema is calls.BEHAVIOUR_SCHEMA
    # One task, and not the architecture's beside it (I-4-B1.10).
    assert "what it then returns, writes, sends or changes" in request.briefing
    assert "boundaries" not in request.briefing and "architecture" not in request.briefing
    properties = calls.BEHAVIOUR_SCHEMA["properties"]["behaviours"]["items"]
    assert properties["additionalProperties"] is False and not {
        "observed",
        "inferred",
        "intended",
        "state",
    } & set(properties["properties"])
    [row] = await standing.call_rows(handing.database)
    assert (row["stage"], row["role"], row["reply_schema"]) == (
        "behaviour",
        "behaviour-archaeologist",
        "behaviour/1",
    )
    assert [each["key"] for each in done["receipt"]["behaviours"]["recorded"]] == ["vat"]
    vat = (await handing.shown())["vat"]
    assert vat["call"] == done["call"] and "behaviour-archaeologist" in vat["from"]
    outcome = vat["parts"][1]
    assert outcome["state"] == behaviours.INFERRED and outcome["a_document_says"][0]["claim"]
    # No part of what was looked at for the architecture.
    found = await claims.read(handing.database, handing.identity)
    assert (
        claims.architecture(found, await calls.of_run(handing.database, handing.identity))["calls"]
        == []
    )

    # A reply that says how a behaviour is known is not the reply that was asked for:
    # paid for, and nothing usable (I-4.5, I-4-R3.5).
    asserting = standing.StandIn(answering(
        [cited("again", TEST)], [{**behaviour("b", [part("x", "again")]), "observed": True}]
    ))  # fmt: skip
    refused = await calls.discover(
        handing.database, asserting, means, project="shop", run=handing.identity, again=True
    )
    assert refused["state"] == "gave_nothing" and refused.get("receipt") is None
    # And one with no behaviours at all, under this stage's schema, likewise.
    without = standing.StandIn(answering([cited("alone", TEST)], None))
    done = await calls.discover(
        handing.database, without, means, project="shop", run=handing.identity, again=True
    )
    assert done["state"] == "gave_nothing"
    assert await count(handing.database, "ingest_behaviours") == 1
    rows = await standing.call_rows(handing.database)
    assert [each["state"] for each in rows] == ["applied", "gave_nothing", "gave_nothing"]
    assert all(each["provider_cost_usd"] is not None for each in rows)


async def test_a_paid_reply_refused_whole_when_applied_keeps_its_charge(
    handing: Handing, means: calls.Means
) -> None:
    """I-4-R3.5: a reply that passes the provider's schema and is no proposal: two
    behaviours of one key."""
    await standing.allowed(handing.database, handing.identity)
    twice = behaviour("same", [part("x", "c")])
    done = await calls.discover(
        handing.database, standing.StandIn(answering([cited("c", TEST)], [twice, twice])), means,
        project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert done["state"] == "unusable" and "a behaviour's key is used once" in done["reason"]
    assert await count(handing.database, "ingest_proposals") == 0
    [row] = await standing.call_rows(handing.database)
    assert row["state"] == "unusable" and row["provider_cost_usd"] is not None
    assert len(await standing.call_rows(handing.database)) == 1


async def test_a_reply_is_applied_as_its_call_recorded_it_whatever_is_asked_next(
    handing: Handing, means: calls.Means
) -> None:
    """I-4.7, I-4-R3.4: an architecture reply waiting when a behaviour command comes,
    and a behaviour reply waiting when an architecture command comes; and a dry run
    recovers neither."""
    await standing.allowed(handing.database, handing.identity)
    architecture = replace(means, stage=calls.STAGE)
    with pytest.raises(Killed):
        await calls.discover(
            handing.database, standing.StandIn(standing.replying(standing.claim("structure"))), architecture,
            project="shop", run=handing.identity, hold=dies_once_returned, again=True,
        )  # fmt: skip
    before = (
        await standing.call_rows(handing.database),
        await count(handing.database, "ingest_proposals"),
    )

    async def spent() -> Any:
        async with handing.database.connection() as connection:
            return await calls.spent_by(connection, uuid.UUID(handing.identity))

    limit = await spent()
    nobody = standing.StandIn()
    dry = await calls.discover(
        handing.database, nobody, means, project="shop", run=handing.identity, dry_run=True
    )
    assert "call" not in dry or dry.get("call") is None
    assert (
        await standing.call_rows(handing.database),
        await count(handing.database, "ingest_proposals"),
    ) == before
    assert await spent() == limit
    found = await claims.read(handing.database, handing.identity)
    assert found["claims_revision"] == 0 and before[0][0]["state"] == "returned"

    # The ordinary behaviour command applies it once, as architecture, and calls nobody.
    done = await calls.discover(
        handing.database, nobody, means, project="shop", run=handing.identity, again=True
    )
    assert (done["state"], done["stage"], done["resumed"]) == ("applied", "architecture", True)
    assert "behaviours" not in done["receipt"] and nobody.requests == []
    assert [each["key"] for each in done["receipt"]["recorded"]] == ["structure"]
    # With nothing of the behaviour stage: recovery is asked with the run and no means.
    with pytest.raises(Killed):
        await calls.discover(
            handing.database, standing.StandIn(answering([cited("c", TEST)], [behaviour("late", [part("x", "c")])])),
            means, project="shop", run=handing.identity, hold=dies_once_returned, again=True,
        )  # fmt: skip
    resumed, _ = await calls.resume(
        handing.database, "shop", means.packages, uuid.UUID(handing.identity)
    )
    assert resumed is not None and (resumed["stage"], resumed["state"]) == ("behaviour", "applied")
    assert [each["key"] for each in resumed["receipt"]["behaviours"]["recorded"]] == ["late"]
    again, _ = await calls.resume(
        handing.database, "shop", means.packages, uuid.UUID(handing.identity)
    )
    assert again is None and await count(handing.database, "ingest_behaviours") == 1
    assert len(await standing.call_rows(handing.database)) == 2


async def test_the_catalogue_counts_what_a_call_received_apart_from_what_it_proposed(
    handing: Handing, means: calls.Means
) -> None:
    """I-4-R3.1, I-4-R3.2: supply that is not known stays not known; a call under way
    and a reply waiting are each that; files and behaviours are attributed apart."""
    await standing.allowed(handing.database, handing.identity, calls_allowed=9)
    database, identity = handing.database, handing.identity

    async def ask(provider: standing.StandIn, *scopes: str, **more: Any) -> dict[str, Any]:
        return await calls.discover(
            database,
            provider,
            means,
            project="shop",
            run=identity,
            scopes=scopes,
            **more,
            again=True,
        )

    # Given only a document, it proposes a behaviour for billing; a sibling is refused,
    # one for a nested component is recorded, and one has no usable component.
    documents = await ask(standing.StandIn(answering(
        [cited("doc", DOC, scope="docs")],
        [{**behaviour("for-billing", [part("x", "doc")]), "component": "billing"}],
    )), "docs")  # fmt: skip
    assert documents["state"] == "applied"
    assert [each["key"] for each in documents["receipt"]["recorded"]] == ["doc"]
    [outside] = documents["receipt"]["behaviours"]["refused"]
    assert (
        outside["check"] == "component" and "outside what this call was asked" in outside["reason"]
    )
    # Its component is outside what the call was asked: refused, for that component.
    view = await view_of(handing)
    by_name = {each["component"]: each for each in view["components"]}
    [of_docs] = by_name["docs"]["calls"]
    assert (
        of_docs["files_admitted_of_it"],
        of_docs["supplied"],
        of_docs["behaviours_recorded_for_it"],
    ) == (1, "yes", 0)
    [of_billing] = by_name["billing"]["calls"]
    assert (of_billing["files_admitted_of_it"], of_billing["behaviours_refused_for_it"]) == (0, 1)
    # It was launched, with a document: of billing it was supplied nothing (I-4-B1.2).
    assert of_billing["supplied"] == "no"
    assert by_name["billing"]["no_call_was_admitted_with_any_file_of_it"] is True
    assert by_name["docs"]["no_call_was_admitted_with_any_file_of_it"] is False

    whole = await ask(standing.StandIn(answering(
        [cited("code", CODE)],
        [behaviour("recorded", [part("x", "code")]),
         {**behaviour("nested", [part("x", "code")]), "component": "billing/vat"},
         {**behaviour("nowhere", [part("x", "code")]), "component": "../out"},
         behaviour("refused", [part("x", "missing")])],
    )))  # fmt: skip
    assert whole["state"] == "applied"
    nothing = await ask(standing.StandIn(answering([], [])), "billing")
    assert nothing["state"] == "applied"
    # A reply waiting; then a call whose launch is not known; then one under way.
    with pytest.raises(Killed):
        await ask(standing.StandIn(answering([cited("w", CODE)], [behaviour("waiting", [part("x", "w")])])),
                  "billing", hold=dies_once_returned)  # fmt: skip
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET state = 'uncertain', launched_at = NULL WHERE call_id = %s",
            (nothing["call"],),
        )
        rows = await standing.call_rows(database)
        waiting = next(each for each in rows if each["state"] == "returned")
        under_way = uuid.uuid7()
        await connection.execute(
            "INSERT INTO ingest_calls SELECT (r).* FROM (SELECT jsonb_populate_record(c, jsonb_build_object("
            "'call_id', %s::text, 'state', 'intended', 'reply', NULL, 'proposal_id', NULL, 'ended_at', NULL)) AS r "
            "FROM ingest_calls c WHERE call_id = %s) s",
            (str(under_way), waiting["call_id"]),
        )
        await connection.execute(
            "INSERT INTO ingest_call_files SELECT %s, path, given, identity, digest, redacted, reason "
            "FROM ingest_call_files WHERE call_id = %s",
            (under_way, waiting["call_id"]),
        )

    view = await view_of(handing)
    by_name = {each["component"]: each for each in view["components"]}
    billing = {each["call"]: each for each in by_name["billing"]["calls"]}
    assert billing[nothing["call"]]["supplied"] == "not known"
    assert billing[nothing["call"]]["stands"] == "how it ended is not known"
    assert billing[str(waiting["call_id"])]["stands"] == "a reply is recorded and not yet applied"
    assert (
        billing[str(under_way)]["stands"] == "under way"
        and billing[str(under_way)]["supplied"] == "yes"
    )
    assert billing[whole["call"]]["stands"] == "its reply was applied"
    assert (
        billing[whole["call"]]["behaviours_recorded_for_it"],
        billing[whole["call"]]["behaviours_refused_for_it"],
    ) == (1, 1)
    assert by_name["billing"]["no_call_was_admitted_with_any_file_of_it"] is False
    # The nested component is its own entry, under billing; the behaviour is counted once.
    assert by_name["billing/vat"]["under"] == "billing"
    [nested] = by_name["billing/vat"]["calls"]
    assert (
        nested["call"],
        nested["behaviours_recorded_for_it"],
        nested["files_admitted_of_it"],
    ) == (whole["call"], 1, 0)
    totals = {each["call"]: each for each in view["calls"]}
    assert (
        totals[whole["call"]]["behaviours_recorded"] == 2
        and totals[whole["call"]]["behaviours_refused"] == 2
    )
    assert totals[whole["call"]][behaviours.NO_COMPONENT] == 1
    # Each call's totals reconcile with what is said of it by component.
    for call, total in totals.items():
        assert total["behaviours_recorded"] == sum(
            each["behaviours_recorded_for_it"]
            for of in view["components"]
            for each in of["calls"]
            if each["call"] == call
        )
        assert total["behaviours_refused"] - total[behaviours.NO_COMPONENT] == sum(
            each["behaviours_refused_for_it"]
            for of in view["components"]
            for each in of["calls"]
            if each["call"] == call
        )
        assert total["files_admitted"] == sum(
            each["files_admitted_of_it"]
            for of in view["components"]
            if of["partitions_the_checkout"]
            for each in of["calls"]
            if each["call"] == call
        )
    text = behaviours.catalogue_text(view, view["behaviours"])
    assert "supplied: not known" in text and "(a reply is recorded and not yet applied)" in text
    assert f"1 {behaviours.NO_COMPONENT}" in text and "billing/vat (under billing)" in text
    assert behaviours.NOTHING_RAN in text


async def test_the_commands_as_an_operator_runs_them_with_a_stand_in_for_the_client(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, means: calls.Means
) -> None:
    """Step 4: `discover --stage behaviour` and `behaviours` through the command, with an
    executable standing in for the provider's client (D-20); and I-4-R3.4 through it."""
    import shutil

    from relay.application.boundaries import Boundaries
    from relay.providers.boundary_suite import Observation, SuiteResult, runtime_now
    from relay.providers.confinement import boundary_digest, confinement_for
    from relay.runtime import configure, stated_policy
    from tests.integration.person import at_a_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE
    from tests.integration.test_processes import ACTING

    agents = tmp_path / "home" / ".claude" / "agents"
    agents.mkdir(parents=True)
    for name in ("alf-system-explorer", "alf-atdd-developer"):
        (agents / f"{name}.md").write_text(
            f"---\nname: {name}\ndescription: Reads.\n---\nYou read.\n"
        )
    shell = {**shell, "HOME": str(tmp_path / "home")}
    root = make_repository(tmp_path).resolve()
    run(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    run(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    identity = await standing.a_run(database, shell, root)
    assert at_a_terminal(["ingest", "allow", "claude"], [PASSPHRASE], shell, root).code == 0
    stating = ["policy", "state", "no managed policy applies to this host"]
    assert at_a_terminal(stating, [PASSPHRASE], shell, root).code == 0
    async with database.connection() as connection, connection.transaction():
        await approvals.set_limit(connection, "shop", identity, "5", "keep", "product-owner")
        policy = await stated_policy(connection)
    cli = tmp_path / "cli" / "claude"
    cli.parent.mkdir()
    shutil.copy(ACTING, cli)
    reply = {
        "claims": [cited("adds", TEST), cited("code", CODE)],
        "behaviours": [behaviour("vat", [part("VAT is added.", "adds", "code")])],
    }
    (cli.parent / "script.json").write_text(json.dumps({"You are asked for BEHAVIOUR": [reply]}))
    await configure(database, cli=str(cli))
    runtime = runtime_now(policy, str(cli))
    digest = boundary_digest(
        confinement_for("behaviour-archaeologist", tmp_path / "anywhere"), runtime
    )
    await Boundaries(database).record(
        SuiteResult(
            "behaviour-archaeologist", digest, dict(runtime), (Observation("held", True, ""),), None
        )
    )

    dry = with_no_terminal(
        ["ingest", "discover", "--stage", "behaviour", "--dry-run", "--json"], shell, root
    )
    assert dry.code == 0 and json.loads(dry.out)["state"] == "planned", dry.printed
    assert await count(database, "ingest_calls") == 0
    made = with_no_terminal(["ingest", "discover", "--stage", "behaviour"], shell, root)
    assert made.code == 0, made.printed
    assert (
        "1 behaviour(s) recorded, 0 refused" in made.printed and "Nothing was run" in made.printed
    )
    [row] = await standing.call_rows(database)
    assert (row["stage"], row["state"], row["role"]) == (
        "behaviour",
        "applied",
        "behaviour-archaeologist",
    )
    launched = [
        json.loads(each) for each in (cli.parent / "launched.jsonl").read_text().splitlines()
    ]
    assert len(launched) == 1 and "alf-atdd-developer" in json.dumps(launched[0])

    listed = with_no_terminal(["ingest", "behaviours", "--json"], shell, root)
    view = json.loads(listed.out)
    assert listed.code == 0 and view["nothing_was_run"] is True
    [vat] = view["behaviours"]
    assert (vat["observed"], vat["intended"], vat["inferred"]) == (False, None, "in part")
    billing = next(each for each in view["components"] if each["component"] == "billing")
    [of_it] = billing["calls"]
    assert (of_it["supplied"], of_it["behaviours_recorded_for_it"], of_it["stands"]) == (
        "yes",
        1,
        "its reply was applied",
    )
    text = with_no_terminal(["ingest", "behaviours"], shell, root).printed
    assert "outcome 1: VAT is added. (inferred)" in text and behaviours.NOTHING_RAN in text
    # What earned the state is printed, with the claim and its citation (I-4-B1.5).
    assert "inferred by claim " in text and f'"{TEST}":1-1 @ commit' in text
    assert "(asserted supported, basis implemented)" in text
    of_one = with_no_terminal(
        ["ingest", "behaviours", "--capability", "Pricing", "--json"], shell, root
    )
    assert len(json.loads(of_one.out)["behaviours"]) == 1
    of_none = with_no_terminal(
        ["ingest", "behaviours", "--capability", "Shipping", "--json"], shell, root
    )
    assert json.loads(of_none.out)["behaviours"] == []
    assert with_no_terminal(["ingest", "claims", "--capability", "Pricing"], shell, root).code == 2
    none = with_no_terminal(["ingest", "behaviours", "--conflicts", "--json"], shell, root)
    assert json.loads(none.out)["behaviours"] == []
    assert (
        "No behaviour is listed."
        in with_no_terminal(["ingest", "behaviours", "--disputed"], shell, root).printed
    )
    assert with_no_terminal(["ingest", "behaviours", "--stage", "behaviour"], shell, root).code == 2
    published = root / ".relay" / "ingest" / "runs" / identity / "claims.md"
    assert "## Behaviours" in published.read_text()
    assert "outcome 1: VAT is added. **inferred**" in published.read_text()

    # An architecture reply paid for and waiting; the behaviour stage asked for next.
    with pytest.raises(Killed):
        await calls.discover(
            database, standing.StandIn(standing.replying(standing.claim("structure"))),
            replace(means, stage=calls.STAGE), project="shop", run=identity, hold=dies_once_returned, again=True,
        )  # fmt: skip
    found = await claims.read(database, identity)
    before = (found["claims_revision"], await count(database, "ingest_proposals"))
    again = with_no_terminal(
        ["ingest", "discover", "--stage", "behaviour", "--dry-run", "--json"], shell, root
    )
    assert again.code == 0 and json.loads(again.out)["state"] == "planned"
    found = await claims.read(database, identity)
    assert (found["claims_revision"], await count(database, "ingest_proposals")) == before
    assert [each["state"] for each in await standing.call_rows(database)] == ["applied", "returned"]
    # Applied once by the ordinary command, with the Behaviour Archaeologist's
    # definition absent: recovery needs nothing of the stage asked for.
    (agents / "alf-atdd-developer.md").unlink()
    applied = with_no_terminal(["ingest", "discover", "--stage", "behaviour"], shell, root)
    assert applied.code == 0, applied.printed
    # The text says which stage the call it reports was of (I-4-B1.10).
    assert "a call made earlier, about architecture" in applied.printed
    assert "No call was made now." in applied.printed
    rows = await standing.call_rows(database)
    assert [(each["stage"], each["state"]) for each in rows] == [
        ("behaviour", "applied"), ("architecture", "applied"),
    ]  # fmt: skip
    found = await claims.read(database, identity)
    assert [each["key"] for each in found["proposals"][-1]["receipt"]["recorded"]] == ["structure"]
    assert len(launched) == len((cli.parent / "launched.jsonl").read_text().splitlines())
    absent = with_no_terminal(["ingest", "discover", "--stage", "behaviour", "--json"], shell, root)
    assert absent.code == 2
    assert (
        "the Behaviour Archaeologist's agent definition was not found"
        in json.loads(absent.out)["message"]
    )
    assert await count(database, "ingest_calls") == 2
    # I-10, C-2: a request sent again is what it came to, by the command, even where
    # this host could not launch the stage now; `--finish` takes no request.
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_calls SET request_id = 'r-1' WHERE stage = 'behaviour'"
        )
        await connection.execute(
            "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, operation_id, made) "
            "SELECT project_id, 'r-1', 'discovery', run_id, operation_id, "
            "jsonb_build_object('call', call_id::text) FROM ingest_calls WHERE stage = 'behaviour'"
        )
    replayed = with_no_terminal(
        ["ingest", "discover", "--stage", "behaviour", "--request-id", "r-1"], shell, root
    )
    assert replayed.code == 0, replayed.printed
    assert "Request r-1 was made before" in replayed.printed
    assert await count(database, "ingest_calls") == 2
    assert len(launched) == len((cli.parent / "launched.jsonl").read_text().splitlines())
    finishing = ["ingest", "discover", "--finish", "--request-id", "r-1"]
    assert with_no_terminal(finishing, shell, root).code == 2
    (agents / "alf-atdd-developer.md").write_text(
        "---\nname: alf-atdd-developer\ndescription: Reads.\n---\nYou read.\n"
    )
    retried = ["ingest", "discover", "--stage", "behaviour", "--retry", str(rows[0]["call_id"])]
    refused = with_no_terminal([*retried, "--json"], shell, root)
    assert refused.code == 2 and "is not the kept attempt" in json.loads(refused.out)["message"]


async def test_what_the_first_review_of_the_built_slice_found(
    handing: Handing, means: calls.Means, shop: Path, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-4-B1.1 to I-4-B1.9, each by the entry point it was found through."""
    database = handing.database
    # B1.1: a document claim that also cites a test still says otherwise.
    doc = handing.claim("doc", DOC, [3, 3], statement="VAT is 25 per cent.",
                        relations=[{"type": "contradicts", "key": "code"}])  # fmt: skip
    doc["evidence"].append({"path": TEST, "lines": [1, 1], "content": handing.content[TEST],
                            "relationship": "supports", "rationale": "also"})  # fmt: skip
    first = await handing.hand_in(
        [handing.claim("code", CODE, [2, 2], statement="VAT is 20 per cent."), doc],
        [behaviour("vat", [part("VAT is added.", "code", "doc")]),
         # B1.4: one of the whole checkout, which is not the files at its top.
         {**behaviour("everywhere", [part("It prices.", "code")]), "component": "."},
         # B1.7: two members in a reference; and a component that can be none, behind
         # another refusal.
         behaviour("two-members", [{"text": "x", "rests_on": [{"key": "code", "claim": None}]}]),
         {**behaviour("no-place", [part("x", "code")]), "capability": " ", "component": "/outside"}],
    )  # fmt: skip
    shown = await handing.shown()
    outcome = shown["vat"]["parts"][1]
    assert (outcome["state"], outcome["conflict"], shown["vat"]["conflict"]) == (
        behaviours.INFERRED,
        True,
        True,
    )
    [otherwise] = outcome["a_document_says_otherwise"]
    assert otherwise["document"]["citations"][0].startswith(f'"{DOC}":3-3')
    assert len(outcome["earned_by"]) == 2 and outcome["a_document_says"] == []
    why = {each["key"]: each["check"] for each in first["behaviours"]["refused"]}
    assert why == {"two-members": "rests_on", "no-place": "capability"}
    view = await view_of(handing)
    assert {each["key"]: each["component"] for each in view["refused"]} == {
        "two-members": "billing",
        "no-place": None,
    }
    assert "/outside" not in [each["component"] for each in view["components"]]
    whats = [(each["component"], each["what"]) for each in view["components"]]
    assert whats[:2] == [(".", behaviours.WHOLE), (".", behaviours.TOP)]
    whole, top = view["components"][:2]
    assert len(whole["behaviours"]) == 1 and top["behaviours"] == []
    text = behaviours.catalogue_text(view, view["behaviours"])
    assert "  the whole checkout: 1 behaviour(s) recorded" in text
    assert "  the files at the top of the checkout: 0 behaviour(s) recorded" in text
    assert "The run covers: the whole checkout" in text

    # B1.5: a later dispute, and a contradicting citation, are in both views.
    code = next(each["claim"] for each in first["recorded"] if each["key"] == "code")
    against = handing.claim("later", TEST, relations=[{"type": "contradicts", "claim": code}])
    against["evidence"].append({"path": CODE, "lines": [1, 1], "content": handing.content[CODE],
                                "relationship": "contradicts", "rationale": "against"})  # fmt: skip
    await handing.hand_in([against], [behaviour("cited-against", [part("y", "later")])])
    found = await claims.read(database, handing.identity)
    markdown = claims.render(found).decode()
    text = behaviours.catalogue_text(await view_of(handing), (await view_of(handing))["behaviours"])
    for view_text in (markdown, text):
        assert "reported as contradicting: Statement of later." in view_text
        assert "is reported as contradicted at" in view_text and "inferred by claim" in view_text
        assert "(asserted supported): VAT is 20 per cent." in view_text

    # B1.6: what the operator is told of each behaviour, at the terminal.
    file = tmp_path / "proposal.json"
    file.write_bytes(handing.document(
        [], [{"key": "kept", "capability": "Pricing", "component": "billing", "stimulus": {"text": "s"},
              "outcomes": [{"text": "o", "rests_on": [{"claim": code}, {"claim": "nope"}]}]},
             behaviour("lost", [part("x", "missing")])],
    ))  # fmt: skip
    for replayed in (False, True):
        told = with_no_terminal(["ingest", "claims", "propose", str(file)], shell, shop).printed
        assert "1 behaviour(s) recorded, 1 refused" in told and "recorded behaviour kept: " in told
        assert "reference dropped: outcome 1 lost nope" in told
        assert "refused behaviour lost (rests_on)" in told
        assert ("handed in before" in told) is replayed
    older = tmp_path / "older.json"
    older.write_bytes(
        handing.document(
            [handing.claim("o", CODE)], [behaviour("b", [part("x", "o")])], schema=claims.SCHEMA
        )
    )
    assert (
        "its behaviours were not read"
        in with_no_terminal(["ingest", "claims", "propose", str(older)], shell, shop).printed
    )
    listing = with_no_terminal(["ingest", "proposals"], shell, shop).printed
    assert (
        "refused behaviour lost (rests_on)" in listing and "its behaviours were not read" in listing
    )

    # B1.3: one snapshot. A reply applied between the reads is not half shown.
    await standing.allowed(database, handing.identity)
    with pytest.raises(Killed):
        await calls.discover(
            database, standing.StandIn(answering([cited("w", CODE)], [behaviour("waiting", [part("x", "w")])])),
            means, project="shop", run=handing.identity, hold=dies_once_returned, again=True,
        )  # fmt: skip
    before = (await view_of(handing))["claims_revision"]

    async def applies() -> None:
        resumed, _ = await calls.resume(
            database, "shop", means.packages, uuid.UUID(handing.identity)
        )
        assert resumed is not None and resumed["state"] == "applied"

    held = (await calls.behaviours_of(database, handing.identity, hold=applies))["view"]
    [call] = held["calls"]
    assert (held["claims_revision"], call["stands"], call["behaviours_recorded"]) == (
        before, "a reply is recorded and not yet applied", 0,
    )  # fmt: skip
    now = await view_of(handing)
    assert (now["claims_revision"], now["calls"][0]["behaviours_recorded"]) == (before + 1, 1)

    # B1.8: a behaviour that cannot be stored is refused for that, where it declared,
    # and its sibling stands.
    done = await calls.discover(
        database, standing.StandIn(answering(
            [cited("c", CODE)],
            [behaviour("unkept", [part("nul\x00 in it", "c")]), behaviour("sibling", [part("fine", "c")])],
        )), means, project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert [each["key"] for each in done["receipt"]["behaviours"]["recorded"]] == ["sibling"]
    [unkept] = done["receipt"]["behaviours"]["refused"]
    assert (unkept["key"], unkept["check"]) == ("unkept", "text")
    refused = {each["key"]: each["component"] for each in (await view_of(handing))["refused"]}
    assert refused["unkept"] == "billing"

    # B1.4: what the run did not list is kept; and a run with nothing at the top has no
    # entry for it.
    capped = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--max-files", "1"], shell, shop).out
    )["run"]
    of_capped = (await calls.behaviours_of(database, capped))["view"]
    assert of_capped["not_covered_by_the_run"]["not_listed"]
    text = behaviours.catalogue_text(of_capped, [])
    assert all(
        f"not listed by the run: {each}" in text
        for each in of_capped["not_covered_by_the_run"]["not_listed"]
    )
    scoped = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--scope", "billing"], shell, shop).out
    )["run"]
    of_scoped = (await calls.behaviours_of(database, scoped))["view"]
    assert [(each["component"], each["what"]) for each in of_scoped["components"]] == [
        ("billing", behaviours.DIRECTORY)
    ]
    assert of_scoped["not_covered_by_the_run"]["scopes"] == ["billing"]


def test_a_label_in_the_catalogue_is_one_line_whatever_a_path_holds() -> None:
    """I-4-B1.9: the parent's name is cleaned with the child's."""
    entry = {"what": behaviours.DIRECTORY, "behaviours": [], "calls": [], "partitions_the_checkout": True,
             "no_call_was_admitted_with_any_file_of_it": True}  # fmt: skip
    view = {
        "run": "r", "claims_revision": 0, "note": "n", "calls": [],
        "components": [{**entry, "component": "a\nb", "under": None},
                       {**entry, "component": "a\nb/c\x1b[2J", "under": "a\nb"}],
        "not_covered_by_the_run": {"scopes": ["a\nb"], "not_listed": ["x\ny: z"]},
    }  # fmt: skip
    text = behaviours.catalogue_text(view, [])
    assert "  a b/c [2J (under a b): 0 behaviour(s) recorded" in text
    assert "The run covers: a b" in text and "not listed by the run: x y: z" in text
    assert "\x1b" not in text and len(text.splitlines()) == 13


async def test_what_the_second_review_of_the_built_slice_found(
    handing: Handing, means: calls.Means, shop: Path, shell: dict[str, str]
) -> None:
    """I-4-B2.2 to I-4-B2.6."""
    database = handing.database
    # B2.2: a word these commands do not take is refused before anything is done.
    await standing.allowed(database, handing.identity)
    stray = with_no_terminal(["ingest", "discover", "behaviour", "--json"], shell, shop)
    assert stray.code == 2 and "--stage behaviour" in json.loads(stray.out)["message"]
    assert await count(database, "ingest_calls") == 0
    show = with_no_terminal(["ingest", "behaviours", "show", "x", "--json"], shell, shop)
    assert (
        show.code == 2 and "one behaviour is read from the list" in json.loads(show.out)["message"]
    )
    assert with_no_terminal(["ingest", "architecture", "now"], shell, shop).code == 2

    # B2.3: two paths that differ by a space are two, in both views.
    for name in ("test a.py", "test  a.py"):
        (shop / "billing" / name).write_text("def test_it(): pass\n")
    run(shop, "add", "-A")
    run(shop, "commit", "-q", "-m", "two files named nearly alike")
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    found = await runs.read(database, made)
    assert found is not None
    spaced = Handing(
        database,
        made,
        found["commit_hash"],
        {each["path"]: each["content"] for each in found["rows"]},
    )
    await spaced.hand_in(
        [spaced.claim("one", "billing/test a.py"), spaced.claim("two", "billing/test  a.py"),
         spaced.claim("readme", "settings.yaml")],
        [behaviour("spaced", [part("x", "one", "two")]),
         # B2.4: a file at the top, declared as a component.
         {**behaviour("of-a-file", [part("y", "readme")]), "component": "settings.yaml"}],
    )  # fmt: skip
    read = await claims.read(database, made)
    markdown = claims.render(read).decode()
    view = (await calls.behaviours_of(database, made))["view"]
    text = behaviours.catalogue_text(view, view["behaviours"])
    for view_text in (markdown, text):
        assert '"billing/test a.py":1-1' in view_text and '"billing/test  a.py":1-1' in view_text

    # B2.4: its files are counted once among the entries that partition the checkout.
    await standing.allowed(database, made)
    done = await calls.discover(
        database,
        standing.StandIn(answering([], [])),
        means,
        project="shop",
        run=made,
        scopes=("settings.yaml",),
        again=True,
    )
    view = (await calls.behaviours_of(database, made))["view"]
    by_name = {(each["component"], each["what"]): each for each in view["components"]}
    of_file = by_name[("settings.yaml", behaviours.DIRECTORY)]
    assert (of_file["under"], of_file["partitions_the_checkout"]) == (".", False)
    assert of_file["calls"][0]["files_admitted_of_it"] == 1
    [total] = [each for each in view["calls"] if each["call"] == done["call"]]
    assert (
        total["files_admitted"]
        == 1
        == sum(
            each["files_admitted_of_it"]
            for of in view["components"]
            if of["partitions_the_checkout"]
            for each in of["calls"]
        )
    )
    assert (
        "settings.yaml (under the files at the top of the checkout)"
        in behaviours.catalogue_text(view, [])
    )

    # B2.6: the architecture view does not deny the behaviour call.
    said = with_no_terminal(["ingest", "architecture", "--run", made], shell, shop).printed
    assert "No architecture call has been made for this run." in said
    assert "no call to a model" not in said

    # B2.5: a capped run takes a behaviour of what it listed, and none of the whole.
    capped = json.loads(
        with_no_terminal(["ingest", ".", "--json", "--max-files", "3"], shell, shop).out
    )["run"]
    found = await runs.read(database, capped)
    assert found is not None and found["gaps"]
    listed = {each["path"]: each["content"] for each in found["rows"] if each["content"]}
    path = next(each for each in sorted(listed) if "/" in each)
    partial = Handing(database, capped, found["commit_hash"], listed)
    receipt = await partial.hand_in(
        [partial.claim("c", path, scope=path.split("/")[0])],
        [{**behaviour("of-part", [part("x", "c")]), "component": path.split("/")[0]},
         {**behaviour("of-all", [part("x", "c")]), "component": "."}],
    )  # fmt: skip
    assert [each["key"] for each in receipt["recorded"]] == ["c"]
    assert [each["key"] for each in receipt["behaviours"]["recorded"]] == ["of-part"]
    [whole] = receipt["behaviours"]["refused"]
    assert (whole["key"], whole["check"]) == ("of-all", "component")
    assert "does not cover the whole checkout" in whole["reason"]


def test_what_the_last_review_of_the_built_slice_found_in_the_views() -> None:
    """I-4-B3.2, I-4-B3.3."""
    # A file at the top replaced by a directory and not committed: the inventory has the
    # bare path, absent, and paths below it. It is a directory, and its files count.
    call = uuid.uuid7()
    found = {"run_id": "r", "commit_hash": "c", "claims_revision": 1, "behaviour_refusals": []}
    declared = {"behaviour": "b", "component": "run", "call": None, "capability": "Running"}
    view = behaviours.catalogue(
        found, [declared],
        [{"call_id": call, "stage": "behaviour", "state": "applied", "launched_at": 1, "scopes": []}],
        {str(call): ["run/main.py"]}, ["run", "run/main.py", "notes.txt"], [], [],
    )  # fmt: skip
    by_name = {(each["component"], each["what"]): each for each in view["components"]}
    of_run = by_name[("run", behaviours.DIRECTORY)]
    assert (of_run["under"], of_run["partitions_the_checkout"]) == (None, True)
    assert view["calls"][0]["files_admitted"] == 1 == sum(
        each["files_admitted_of_it"] for of in view["components"] if of["partitions_the_checkout"]
        for each in of["calls"]
    )  # fmt: skip
    assert by_name[(".", behaviours.TOP)]["calls"] == []

    # Emphasis is on the label, and a citation holding its words is not rewritten.
    cited_at = '"run/a document says otherwise.py":1-1 @ commit c'
    claim = {"claim": "1", "statement": "It runs.", "citations": [cited_at]}
    part = {
        "claims": [{**claim, "asserted_status": "supported", "basis": None}],
        "earned_by": [{"claim": "1", "citations": [cited_at]}], "a_document_says": [],
        "a_document_says_otherwise": [{"inferred": claim, "document": {**claim, "claim": "2"}}],
        "contradictions": [],
    }  # fmt: skip
    strong = behaviours._under(part, strong=True)
    assert all("run/a document says otherwise.py" in each for each in strong)
    assert sum("**a document says otherwise.**" in each for each in strong) == 1
    assert not any("**" in each for each in behaviours._under(part))


async def test_a_word_a_command_does_not_take_is_refused_before_the_database_is_opened(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-4-B3.4: `claims publish RUN` publishes no other run; and the refusal is a usage
    refusal, with PostgreSQL there or not."""
    other = "00000000-0000-7000-8000-000000000000"
    await handing.hand_in([handing.claim("a", CODE)], [])
    refused = with_no_terminal(["ingest", "claims", "publish", other, "--json"], shell, shop)
    assert refused.code == 2 and "--run" in json.loads(refused.out)["message"]
    assert not (shop / f".relay/ingest/runs/{handing.identity}/claims.md").exists()
    nowhere = {**shell, "RELAY_DATABASE_URL": "postgresql://nobody@127.0.0.1:1/none"}
    for words in (
        ["discover", "behaviour"],
        ["claims", "publish", other],
        ["status", other],
        ["proposals", "x"],
    ):
        ran = with_no_terminal(["ingest", *words, "--json"], nowhere, shop)
        assert ran.code == 2, (words, ran.printed)
    assert with_no_terminal(["ingest", "status", "--json"], nowhere, shop).code == 4


async def an_acting_cli(
    database: AsyncConnectionPool,
    shell: dict[str, str],
    tmp_path: Path,
    script: dict[str, Any],
    *,
    calls: str = "5",
    budget: str = "none",
) -> tuple[Path, str, dict[str, str], Path]:
    """A project initialised and run, Claude allowed, the policy stated, and the acting
    stand-in installed as the Claude CLI with this script and a boundary pass of its own:
    what `relay ingest discover` needs to make calls through the commands. The checkout,
    the run, the environment, and the stand-in's directory."""
    import shutil

    from relay.application.boundaries import Boundaries
    from relay.providers.boundary_suite import Observation, SuiteResult, runtime_now
    from relay.providers.confinement import boundary_digest, confinement_for
    from relay.runtime import configure, stated_policy
    from tests.integration.person import at_a_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE
    from tests.integration.test_processes import ACTING

    agents = tmp_path / "home" / ".claude" / "agents"
    agents.mkdir(parents=True)
    (agents / "alf-atdd-developer.md").write_text(
        "---\nname: alf-atdd-developer\ndescription: Reads.\n---\nYou read.\n"
    )
    shell = {**shell, "HOME": str(tmp_path / "home")}
    root = make_repository(tmp_path).resolve()
    run(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    run(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    identity = await standing.a_run(database, shell, root)
    assert at_a_terminal(["ingest", "allow", "claude"], [PASSPHRASE], shell, root).code == 0
    stating = ["policy", "state", "no managed policy applies to this host"]
    assert at_a_terminal(stating, [PASSPHRASE], shell, root).code == 0
    async with database.connection() as connection, connection.transaction():
        await approvals.set_limit(connection, "shop", identity, calls, budget, "product-owner")
        policy = await stated_policy(connection)
    cli = tmp_path / "cli" / "claude"
    cli.parent.mkdir()
    shutil.copy(ACTING, cli)
    (cli.parent / "script.json").write_text(json.dumps(script))
    await configure(database, cli=str(cli))
    runtime = runtime_now(policy, str(cli))
    digest = boundary_digest(
        confinement_for("behaviour-archaeologist", tmp_path / "anywhere"), runtime
    )
    await Boundaries(database).record(
        SuiteResult(
            "behaviour-archaeologist", digest, dict(runtime), (Observation("held", True, ""),), None
        )
    )
    return root, identity, shell, cli.parent


async def test_discovery_refused_at_the_cost_cap_is_continued_by_resume(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-10, C-8 (AC-12), through the commands: a discovery applied reaches the run's
    cost cap by its known usage; the next is refused, and is on record as requested;
    `resume RUN` continues it, one call, only once the Product Owner has raised the
    limit; and then has nothing to continue."""
    from tests.integration.person import at_a_terminal
    from tests.integration.test_enrolment import PASSPHRASE

    reply = {
        "claims": [cited("adds", TEST), cited("code", CODE)],
        "behaviours": [behaviour("vat", [part("VAT is added.", "adds", "code")])],
    }
    # Five calls, and at most what one call of the stand-in says it cost.
    root, identity, shell, cli = await an_acting_cli(
        database, shell, tmp_path, {"You are asked for BEHAVIOUR": [reply, reply]}, budget="0.001"
    )

    def launches() -> int:
        made = cli / "launched.jsonl"
        return len(made.read_text().splitlines()) if made.exists() else 0

    first = ["ingest", "discover", "--stage", "behaviour", "--scope", "billing"]
    assert with_no_terminal(first, shell, root).code == 0
    assert launches() == 1
    capped = with_no_terminal(["ingest", "discover", "--stage", "behaviour", "--json"], shell, root)
    assert capped.code == 6, capped.printed
    assert launches() == 1
    async with database.connection() as connection:
        owed = await (
            await connection.execute("SELECT key, state FROM ingest_operations ORDER BY made_at")
        ).fetchall()
    assert [(each["key"], each["state"]) for each in owed] == [
        ("behaviour:billing", "done"), ("behaviour:.", "requested"),
    ]  # fmt: skip

    # Resumed before the limit is raised: refused again, and nothing launched.
    still = with_no_terminal(["ingest", "resume", identity], shell, root)
    assert still.code == 6 and "continuing discovery behaviour:., requested" in still.printed, (
        still.printed
    )
    assert launches() == 1
    raised = at_a_terminal(
        ["ingest", "limit", identity, "--budget", "1"], [PASSPHRASE], shell, root
    )
    assert raised.code == 0, raised.printed
    resumed = with_no_terminal(["ingest", "resume", identity], shell, root)
    assert resumed.code == 0, resumed.printed
    assert "continuing discovery behaviour:." in resumed.printed and launches() == 2
    # The first discovery's receipt and charge are left as they were.
    rows = await standing.call_rows(database)
    assert [each["state"] for each in rows] == ["applied", "applied"]
    done = with_no_terminal(["ingest", "resume", identity], shell, root)
    assert done.code == 0 and "continuing" not in done.printed and launches() == 2
