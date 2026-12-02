"""Ingest, slice I-4: behaviours, handed in as an operator hands them in. How each part of
one is known is derived from the claims under it, and is never taken on anyone's word."""

from __future__ import annotations

import json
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
