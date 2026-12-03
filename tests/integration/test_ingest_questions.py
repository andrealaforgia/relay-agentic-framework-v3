"""Ingest, slice I-6, step 1: questions for the Product Owner, their decisions, and what
is intended of a part of a behaviour. A decision is not evidence of what the code does."""

# ruff: noqa: F811 - the fixtures of the behaviour tests are used here, by their names
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import behaviours, claims, questions, runs
from relay.persistence.ledger import read_events
from tests.ingest_repository import make_repository, run
from tests.integration.person import with_no_terminal
from tests.integration.test_ingest_behaviours import (  # noqa: F401 - fixtures
    CODE,
    DOC,
    TEST,
    Handing,
    behaviour,
    handing,
    part,
    shop,
)

PO = "product-owner"


async def read(handing: Handing) -> dict[str, Any]:
    return await claims.read(handing.database, handing.identity)


async def derived(handing: Handing) -> list[tuple[dict[str, Any], bool]]:
    async with handing.database.connection() as connection, connection.transaction():
        found = await claims._read(connection, uuid.UUID(handing.identity))
        return await questions.derive(
            connection, found, behaviours.shown(found, claims.shown(found))
        )


async def answered(
    handing: Handing, question: str, held_to: str, **more: Any
) -> dict[str, Any] | None:
    async with handing.database.connection() as connection, connection.transaction():
        found = await claims._read(connection, uuid.UUID(handing.identity))
        given = {"kind": "answered", "text": None, "intended": None, **more}
        return await questions.answer(connection, found, question, held_to=held_to, by=PO, **given)


async def vat(handing: Handing, *more: dict[str, Any]) -> dict[str, str]:
    receipt = await handing.hand_in(
        [
            handing.claim("code", CODE, [2, 2], statement="VAT is 20 per cent."),
            handing.claim("doc", DOC, [3, 3], statement="VAT is 25 per cent.",
                          relations=[{"type": "contradicts", "key": "code"}]),
            *more,
        ],
        [behaviour("vat", [part("VAT is added at the rate.", "code", "doc", *(each["key"] for each in more))])],
    )  # fmt: skip
    return {each["key"]: each["claim"] for each in receipt["recorded"]}


async def test_the_product_owner_says_which_rule_is_intended_and_both_claims_are_kept(
    handing: Handing,
) -> None:
    """AC-06, and AC-03 as far as the live views: the confirmed rule, the contrary
    implementation and the marker. That they survive publication is not asserted here."""
    by_key = await vat(handing)
    before = await read(handing)
    [(question, new)] = await derived(handing)
    assert new and question["subject"]["claims"] == [by_key["code"], by_key["doc"]]
    assert [new for _, new in await derived(handing)] == [False]
    [asked] = questions.shown(await read(handing))
    assert (asked["state"], asked["decision"], asked["held_to"]) == ("open", None, "no decision")
    assert (
        asked["holds_up"] == ["billing"]
        and "nothing recorded says which is meant" in asked["why_it_cannot_be_established"]
    )

    made = await answered(
        handing,
        asked["question"],
        "no decision",
        text="The document is right.",
        intended=by_key["doc"],
    )
    assert made is not None and (made["revision"], made["kind"], made["decided_by"]) == (
        1,
        "answered",
        PO,
    )
    found = await read(handing)
    [shown] = behaviours.shown(found, claims.shown(found))
    outcome = shown["parts"][1]
    assert (
        outcome["intent"]["claim"] == by_key["doc"]
        and outcome["intent"]["statement"] == "VAT is 25 per cent."
    )
    assert outcome["differs_from_a_confirmed_rule"] is True and shown["for_investigation"] is True
    assert shown["intended"] == "decided for 1 of 2 part(s)" and shown["observed"] is False
    # It is not evidence: nothing of the claims or their evidence has changed.
    assert [(each["claim_id"], each["asserted_status"]) for each in found["claims"]] == [
        (each["claim_id"], each["asserted_status"]) for each in before["claims"]
    ]
    assert (
        len(found["support"]) == len(before["support"]) and outcome["state"] == behaviours.INFERRED
    )
    markdown = claims.render(found).decode()
    assert (
        "**for investigation.** The implementation differs from a rule the Product Owner confirmed"
        in markdown
    )
    assert (
        "intended, by decision 1 of the Product Owner" in markdown
        and "## Questions for the Product Owner" in markdown
    )
    # What readers see is versioned by the decision, and made again the same (I-6.8).
    assert [each["cause"] for each in found["revisions"]] == ["proposal", "decision"]
    assert found["revisions"][-1]["digest"] == hashlib.sha256(markdown.encode()).hexdigest()
    assert claims.render(await read(handing)).decode() == markdown

    # Two corrections prepared from one view: the second changes nothing (I-6.7).
    assert (
        await answered(handing, asked["question"], "decision revision 1", kind="unknown")
        is not None
    )
    assert (
        await answered(handing, asked["question"], "decision revision 1", intended=by_key["code"])
        is None
    )
    found = await read(handing)
    [shown] = behaviours.shown(found, claims.shown(found))
    outcome = shown["parts"][1]
    assert (outcome["intent"]["kind"], outcome["intent"]["claim"]) == ("unknown", None)
    assert outcome["intent"]["earlier"] == [
        {"revision": 1, "kind": "answered", "claim": by_key["doc"]}
    ]
    assert shown["intended"] is None and outcome["differs_from_a_confirmed_rule"] is False
    [again] = questions.shown(found)
    assert (again["state"], len(again["earlier_decisions"])) == ("unknown", 1)
    markdown = claims.render(found).decode()
    assert "intended is unknown, by decision 2 of the Product Owner" in markdown
    assert (
        f"an earlier decision, revision 1, was answered and named claim {by_key['doc']}" in markdown
    )
    assert len(found["revisions"]) == 3 and len(found["claims"]) == 2
    events = [each.event_type for each in await read_events(handing.database, "shop")]
    assert (events.count("ingest.question.asked"), events.count("ingest.question.decided")) == (
        1,
        2,
    )


async def test_intent_is_decided_of_a_part_once_whatever_claims_conflict_under_it(
    handing: Handing,
) -> None:
    """I-6-R2.7: one implementation claim and two documents that say otherwise."""
    other = handing.claim("other", DOC, [1, 1], statement="VAT is 15 per cent.",
                          relations=[{"type": "contradicts", "key": "code"}])  # fmt: skip
    by_key = await vat(handing, other)
    [(question, _)] = await derived(handing)
    assert set(question["subject"]["claims"]) == set(by_key.values())
    identity = str(question["question_id"])
    # The rule that is meant is one of the claims in the conflict, and no other claim.
    elsewhere = await handing.hand_in([handing.claim("elsewhere", TEST)], [])
    with pytest.raises(runs.Refused, match="not one of the claims this question is between"):
        await answered(handing, identity, "no decision", intended=elsewhere["recorded"][0]["claim"])
    # Both confirmations were prepared from the same view: one takes.
    first = await answered(handing, identity, "no decision", intended=by_key["doc"])
    second = await answered(handing, identity, "no decision", intended=by_key["other"])
    assert first is not None and second is None
    found = await read(handing)
    [shown] = behaviours.shown(found, claims.shown(found))
    assert shown["parts"][1]["intent"]["claim"] == by_key["doc"]
    # And the other way, from the view as it now is.
    assert (
        await answered(handing, identity, "decision revision 1", intended=by_key["other"])
        is not None
    )
    found = await read(handing)
    [shown] = behaviours.shown(found, claims.shown(found))
    assert shown["parts"][1]["intent"]["claim"] == by_key["other"]
    assert shown["parts"][1]["intent"]["earlier"][0]["claim"] == by_key["doc"]
    assert len(shown["parts"][1]["a_document_says_otherwise"]) == 2 and len(found["questions"]) == 1
    # I-6-B1.11: the document's claim that is meant also cites a test, and the code's
    # claim contradicts it: still for investigation.
    assert shown["parts"][1]["differs_from_a_confirmed_rule"] is True
    both = handing.claim("both", DOC, [3, 3], statement="VAT is 25 per cent, and tested.",
                         relations=[{"type": "contradicts", "key": "code2"}])  # fmt: skip
    both["evidence"].append({"path": TEST, "lines": [1, 1], "content": handing.content[TEST],
                             "relationship": "supports", "rationale": "a test"})  # fmt: skip
    second = await handing.hand_in(
        [handing.claim("code2", CODE, [2, 2], statement="VAT is 20 per cent."), both],
        [{**behaviour("tested", [part("VAT is added.", "code2", "both")]), "component": "billing"}],
    )
    of_both = next(each["claim"] for each in second["recorded"] if each["key"] == "both")
    made = [row for row, new in await derived(handing) if new]
    assert len(made) == 1
    assert (
        await answered(handing, str(made[0]["question_id"]), "no decision", intended=of_both)
        is not None
    )
    found = await read(handing)
    tested = next(
        each for each in behaviours.shown(found, claims.shown(found)) if each["key"] == "tested"
    )
    assert (
        tested["parts"][1]["state"] == behaviours.INFERRED and tested["for_investigation"] is True
    )
    # The code's own claim may be the rule that is meant: then nothing is for investigation.
    assert (
        await answered(handing, identity, "decision revision 2", intended=by_key["code"])
        is not None
    )
    found = await read(handing)
    shown = next(
        each for each in behaviours.shown(found, claims.shown(found)) if each["key"] == "vat"
    )
    assert shown["parts"][1]["differs_from_a_confirmed_rule"] is False and shown["intended"]


async def test_what_can_be_asked_and_what_an_answer_can_be(handing: Handing) -> None:
    """I-6 section 4: a question is of something recorded that is unresolved."""
    receipt = await handing.hand_in(
        [
            handing.claim("plain", CODE),
            handing.claim("not-known", status="unknown"),
            handing.claim("a", TEST),
            handing.claim("b", CODE, relations=[{"type": "contradicts", "key": "a"}]),
        ],
        [],
    )
    by_key = {each["key"]: each["claim"] for each in receipt["recorded"]}
    assert await derived(handing) == []

    async def ask(claim: str, text: str) -> tuple[dict[str, Any], bool]:
        async with handing.database.connection() as connection, connection.transaction():
            found = await claims._read(connection, uuid.UUID(handing.identity))
            return await questions.ask(
                connection, found, claims.shown(found), claim, text, "operator"
            )

    with pytest.raises(runs.Refused, match="neither disputed nor asserted unknown"):
        await ask(by_key["plain"], "Is this right?")
    for claim, text in (
        ("not-a-claim", "x"),
        (by_key["a"], "  "),
        ("00000000-0000-7000-8000-000000000000", "x"),
    ):
        with pytest.raises(runs.Refused):
            await ask(claim, text)
    unknown, new = await ask(by_key["not-known"], "What is the   rule here?")
    assert new and (unknown["prompt"], unknown["priority"]) == (
        "What is the rule here?",
        questions.UNKNOWN,
    )
    # The same subject is the same question, whatever the prompt says.
    assert (await ask(by_key["not-known"], "Another wording"))[1] is False
    disputed, _ = await ask(by_key["a"], "Which test is right?")
    assert disputed["priority"] == questions.DISPUTED
    listed = questions.shown(await read(handing))
    assert [each["priority"] for each in listed] == [questions.DISPUTED, questions.UNKNOWN]
    # I-6-B2.9: two questions asked at once, of two claims: both stay, under revisions
    # of their own.
    import asyncio

    from tests.integration.person import with_no_terminal as command

    del command
    before = len((await read(handing))["revisions"])
    more = await handing.hand_in(
        [handing.claim("u1", status="unknown"), handing.claim("u2", status="unknown")], []
    )
    ids = [each["claim"] for each in more["recorded"]]

    async def asking(claim: str) -> None:
        async with handing.database.connection() as connection, connection.transaction():
            await runs._lock(connection, "shop")
            found = await claims._read(connection, uuid.UUID(handing.identity))
            await questions.ask(
                connection, found, claims.shown(found), claim, "What is it?", "operator"
            )
            at = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
            assert at is not None
            await claims._revise(
                connection,
                found["run_id"],
                found["claims_revision"] + 1,
                "decision",
                None,
                at["at"],
            )

    await asyncio.gather(asking(ids[0]), asking(ids[1]))
    after = await read(handing)
    assert len(after["questions"]) == 4 and len(after["revisions"]) == before + 3

    identity = str(unknown["question_id"])
    for refused in ({"intended": by_key["plain"]}, {"kind": "answered"}, {"kind": "guessed"},
                    {"text": "x" * 4001}, {"text": "nul\x00"}):  # fmt: skip
        with pytest.raises(runs.Refused):
            await answered(handing, identity, "no decision", **refused)
    with pytest.raises(runs.Refused):
        await answered(handing, "not-a-question", "no decision", text="x")
    for revision, kind in enumerate(("deferred", "not_applicable", "unknown"), 1):
        held = "no decision" if revision == 1 else f"decision revision {revision - 1}"
        made = await answered(handing, identity, held, kind=kind)
        assert made is not None and (made["revision"], made["kind"]) == (revision, kind)
    final = await answered(handing, identity, "decision revision 3", text="It is  20 per cent.")
    assert final is not None and final["text"] == "It is  20 per cent."  # as it was written
    found = await read(handing)
    assert [each["kind"] for each in found["decisions"]] == [
        "deferred",
        "not_applicable",
        "unknown",
        "answered",
    ]
    assert len(found["claims"]) == 6  # an answer made no claim, and changed none


async def test_the_questions_through_the_commands_after_each_restart(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """Failure condition 9: each command is another process, and a question is answered
    by its identity. The answer is the Product Owner's, with their passphrase."""
    from tests.integration.person import at_a_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE

    root = make_repository(tmp_path).resolve()
    (root / "docs").mkdir()
    (root / "docs" / "pricing.md").write_text("# Pricing\n\nVAT is charged at 25 per cent.\n")
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "a document")
    run(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    run(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, root).out)
    found = await runs.read(database, made["run"])
    assert found is not None
    mine = Handing(
        database,
        made["run"],
        found["commit_hash"],
        {each["path"]: each["content"] for each in found["rows"]},
    )
    by_key = await vat(mine)

    assert "No question is asked" in with_no_terminal(["ingest", "questions"], shell, root).printed
    derived_now = json.loads(
        with_no_terminal(["ingest", "questions", "derive", "--json"], shell, root).out
    )
    [question] = derived_now["questions"]
    assert derived_now["new"] == [question["question"]]
    assert (
        json.loads(with_no_terminal(["ingest", "questions", "derive", "--json"], shell, root).out)[
            "new"
        ]
        == []
    )
    listed = with_no_terminal(["ingest", "questions"], shell, root).printed
    assert (
        "[open]" in listed
        and f"between: claim {by_key['doc']}" in listed
        and "is the Product Owner's" in listed
    )

    # Not theirs to give without a terminal; and one answer at a time.
    words = ["ingest", "answer", question["question"]]
    assert with_no_terminal([*words, "--unknown"], shell, root).code != 0
    assert with_no_terminal([*words, "--unknown", "--defer"], shell, root).code == 2
    assert with_no_terminal([*words], shell, root).code == 2
    assert (
        at_a_terminal(
            [*words, "--text", "x", "--intended", "not-one-of-them"], [PASSPHRASE], shell, root
        ).code
        != 0
    )
    said = at_a_terminal(
        [*words, "--text", "The | document is right.", "--intended", by_key["doc"]],
        [PASSPHRASE],
        shell,
        root,
    )
    assert said.code == 0, said.printed
    preview = " ".join(said.shown.split())
    for expected in ("you are about to answer this question", "VAT is 25 per cent.", "VAT is 20 per cent.",
                     "This is not evidence of what the code does", "No decision has been made of it yet",
                     f"You name claim {by_key['doc']} as the rule that is intended"):  # fmt: skip
        assert expected in preview, expected
    assert "effective: question" in said.printed and "decision revision 1" in said.printed
    after = json.loads(with_no_terminal(["ingest", "questions", "--json"], shell, root).out)[
        "questions"
    ][0]
    assert (after["state"], after["decision"]["text"]) == ("answered", "The | document is right.")
    assert after["decision"]["intended_claim"] == by_key["doc"]
    view = json.loads(with_no_terminal(["ingest", "behaviours", "--json"], shell, root).out)
    assert view["behaviours"][0]["for_investigation"] is True
    assert "for investigation." in with_no_terminal(["ingest", "behaviours"], shell, root).printed
    corrected = at_a_terminal([*words, "--defer"], [PASSPHRASE], shell, root)
    assert corrected.code == 0 and "The decision in force now is revision 1" in " ".join(
        corrected.shown.split()
    )
    assert (await claims.read(database, made["run"]))["decisions"][-1]["kind"] == "deferred"
    # An operator's question, of a claim that is disputed.
    # The words first, then the options, as every ingest command takes them.
    asked = with_no_terminal(
        ["ingest", "ask", "Which", "rate", "is", "charged?", "--about", by_key["code"], "--json"],
        shell, root,
    )  # fmt: skip
    assert asked.code == 0 and len(json.loads(asked.out)["questions"]) == 2
    assert with_no_terminal(["ingest", "ask", "Which?"], shell, root).code == 2
