"""Ingest, slice I-7, step 4: what the Problem Interpreter is given of the accepted
theory, held to the approval as it is; a turn that reads one version; and what was
written from it, through an analysis, a note, a feature and a rebuilt briefing.
Stand-ins only: no model is called."""

# ruff: noqa: F811 - fixtures are used by their names
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

from relay.application import conversations
from relay.domain.story import HumanAction
from relay.ingest import approvals, calls, claims, runs, theory, understanding
from relay.runtime import assemble, configure
from relay.session import host
from relay.session.server import Refused, Server
from tests.integration.fixtures import PRODUCT_OWNER
from tests.integration.test_ingest_calls import a_run, claim, means, shop  # noqa: F401
from tests.integration.test_ingest_reviews import CODE, World
from tests.integration.test_ingest_theory import ran, said

MARKER = "zq-working-words-77"


@pytest.fixture(autouse=True)
def attempts_named_as_before() -> Any:
    """`assemble` names this process's attempt refs under the installation; put that back,
    or every later test in the process looks for its refs under another name."""
    from relay.git.checkout import name_attempts_under

    yield
    name_attempts_under("")


async def test_the_interpreter_is_given_sourced_knowledge_held_to_the_approval_as_it_is(
    database: AsyncConnectionPool, broker: redis.Redis, shop: Path, shell: dict[str, str],
    means: calls.Means, runner_image: str,
) -> None:  # fmt: skip
    """AC-09, I-7.7, I-7.8, I-7-R2.6 to I-7-R2.8, I-7-R3.7."""
    (shop / "billing" / "notes.py").write_text(f"# {MARKER}\nRATE = 1.2\n")
    world = World(database, await a_run(database, shell, shop, "--include-dirty"), means)
    # One call is given committed source only; the next, uncommitted source too.
    await world.allow("claude")
    plain = await world.authored(
        claim("entry", CODE, [1, 1], kind="interface", statement="The VAT entry point.")
    )
    await world.allow("claude", uncommitted=True)
    quoting = await world.authored(
        claim("quoting", CODE, [1, 1], kind="dependency", statement=f"The notes say {MARKER}.")
    )
    # And one a person handed in: theirs, and not a model's.
    found = await runs.read(database, world.identity)
    assert found is not None
    content = next(each["content"] for each in found["rows"] if each["path"] == CODE)
    mine = claim("mine", CODE, [2, 2], statement="A person wrote this.")
    mine["evidence"][0]["content"] = content
    handed = await claims.propose(
        database,
        json.dumps({"schema": claims.SCHEMA, "run": world.identity, "commit": found["commit_hash"],
                    "claims": [mine]}).encode(),
        project="shop", by="operator:test",
    )  # fmt: skip
    person = handed["recorded"][0]["claim"]
    first = await theory.publish(database, "shop", world.identity)
    assert (first["state"], first["version"]) == ("accepted", 1), first

    await configure(
        database,
        workspaces=str(shop.parent / "w"),
        mirrors=str(shop.parent / "m"),
        image=runner_image,
    )
    relay = await assemble(database, broker)
    talk = await conversations.open_conversation(database, "shop")
    server = Server(relay, "shop", talk)
    turn = await conversations.begin_turn(database, talk, "What do we know of billing?", "m")
    context = await conversations.context(database, "shop", talk)
    briefing = host.from_the_record(context, [], "What do we know of billing?")
    assert '"theory_version": 1' in briefing and '"component": "billing"' in briefing
    assert len(json.dumps(context["understanding"]).encode()) <= understanding.BRIEFING
    assert context["understanding"]["counts"]["claims"] == 3

    # Sourced knowledge: each claim with its citations, as recorded.
    page = await server.call("understanding", {"component": "billing", "section": "claims"})
    by_claim = {each["claim"]: each for each in page["records"]}
    assert by_claim[plain["entry"]]["statement"] == "The VAT entry point."
    assert by_claim[quoting["quoting"]]["statement"] == f"The notes say {MARKER}."
    assert by_claim[person] == {
        "claim": person,
        "kind": "structure",
        "withheld": understanding.A_PERSONS,
    }
    [cited] = by_claim[plain["entry"]]["citations"]
    # The exact source: path, lines, version and the content's identity (I-7-B1.14).
    assert cited == {"path": CODE, "lines": [1, 1], "version": "commit", "content": content,
                     "relationship": "supports", "file_kind": "source"}  # fmt: skip
    assert by_claim[plain["entry"]]["review_standing"] == []
    assert context["understanding"]["does_that_still_apply"]["applies"] in ("no", "not known")
    assert context["understanding"]["records"][0]["as"].startswith("assessed")
    whole = await server.call("understanding", {"component": "billing"})
    assert whole["records"][0]["discovered"] is False and whole["records"][0]["claims"] == 3
    assert whole["records"][0]["blockers"]["gate"] >= 1
    assert whole["records"][0]["withheld"] == {understanding.A_PERSONS: 1}
    blockers = await server.call("understanding", {"component": "billing", "section": "blockers"})
    assert {each["blocker"] for each in blockers["records"]} == {"gate"}

    # A newer theory is accepted while the turn is under way: the turn reads the one it began with.
    await ran(world, report=said(2))  # type: ignore[arg-type]
    assert (await theory.publish(database, "shop", world.identity))["version"] == 2
    assert (await server.call("understanding", {}))["theory_version"] == 1
    with pytest.raises(Refused, match="this turn reads version 1"):
        await server.call(
            "understanding", {"component": "billing", "section": "claims", "after": 1, "version": 2}
        )
    with pytest.raises(Refused, match="no component 'nowhere'"):
        await server.call("understanding", {"component": "nowhere"})
    analysis = await server.call(
        "record_analysis", {"text": f"Billing rests on {MARKER}.", "components": "billing"}
    )
    note = await server.call("note_question", {"text": f"Is {MARKER} still the rate?"})
    await conversations.settle_turn(database, turn.turn_id, "applied", reply=f"It says {MARKER}.")
    recorded = await conversations.analysis_of(database, "shop", analysis["analysis"])
    assert recorded is not None
    assert recorded["drew_on"]["this_turn_read"]["version"] == 1
    assert (
        recorded["drew_on"]["components"] == ["billing"]
        and len(recorded["drew_on"]["supplies"]) >= 4
    )

    # The feature keeps the version its problem was written from; a replay makes one feature.
    start = HumanAction(
        PRODUCT_OWNER, "start-1", "", "start", {"problem": recorded["text"], "analysis": "1"}
    )
    assert (await relay.stories.start_feature("shop", start)).outcome == "started F1"
    await relay.stories.start_feature("shop", start)
    second = await conversations.begin_turn(database, talk, "And now?", "m")
    assert (await server.call("understanding", {}))[
        "theory_version"
    ] == 2  # a new turn, the newer version
    await conversations.settle_turn(database, second.turn_id, "applied", reply="Nothing new.")
    [feature] = (await conversations.context(database, "shop"))["features"]
    assert feature["started_from_theory_versions"] == [1] and feature["components"] == ["billing"]
    assert feature["a_newer_theory_is_accepted"] is True and MARKER in feature["problem"]
    assert await conversations.withheld_from(database, talk) is None

    # What the Interpreter prepares is its words too (I-7-B2.1); and a note whose words
    # are a component's name withholds the note, and nothing else (I-7-B2.2).
    third_turn_before = await conversations.begin_turn(database, talk, "Pause it.", "m")
    made = await server.call(
        "prepare",
        {"action": "pause", "of": "F1", "why": f"Because of {MARKER}.", "reason": f"See {MARKER}."},
    )
    await server.call("note_question", {"text": "billing"})
    await conversations.settle_turn(
        database, third_turn_before.turn_id, "applied", reply="Prepared."
    )

    # Another conversation is given the first one's analysis while that may be given, and
    # writes from it. What it was given goes with what it writes (I-7-B1.2).
    other_talk = await conversations.open_conversation(database, "shop")
    other_server = Server(relay, "shop", other_talk)
    elsewhere = await conversations.begin_turn(database, other_talk, "What was found?", "m")
    told_there = await other_server.call("context", {})
    assert MARKER in told_there["analysis"]["text"]
    quoted = await other_server.call("record_analysis", {"text": f"As found: {MARKER}."})
    await conversations.settle_turn(database, elsewhere.turn_id, "applied", reply="As found.")
    assert quoted["analysis"] == 2

    # The approval is narrowed: uncommitted source may no longer be given.
    await world.allow("claude")
    assert await conversations.withheld_from(database, talk) == 1  # the session is not resumed
    async with database.connection() as connection:
        # A supply that is not on record establishes nothing.
        unknown = "01a23a33-1196-74d4-90b5-14bcc3603db1"
        assert await understanding.may_be_given(connection, [unknown]) is False
    third = await conversations.begin_turn(database, talk, "Where were we?", "m")
    context = await conversations.context(database, "shop", talk)
    before = await conversations.turns_before(database, talk, third.number)
    told = host.from_the_record(context, before, "Where were we?")
    assert MARKER not in told, told
    assert (
        context["analysis"]["text"] == understanding.WITHHELD
        and context["analysis"]["version"] == 2
    )
    assert "drew_on_theory" not in context["analysis"]
    assert await conversations.withheld_from(database, other_talk) is not None
    assert (
        context["notes"][0]["question"] == understanding.WITHHELD
        and context["notes"][0]["note"] == note["note"]
    )
    assert context["features"][0]["problem"] == understanding.WITHHELD
    assert "components" not in context["features"][0]  # names are held as words are
    [waiting] = [
        each for each in context["prepared_and_not_confirmed"] if each["code"] == made["prepared"]
    ]
    assert (
        waiting["why"] == waiting["reason"] == understanding.WITHHELD
        and waiting["action"] == "pause"
    )
    assert understanding.WITHHELD in [each["question"] for each in context["notes"]]
    named = await server.call("understanding", {})
    assert "billing" in [each["component"] for each in named["records"]]

    # B3.1: the Product Owner confirms the action the Interpreter prepared; what the
    # confirmation carried is held to that action's record wherever it is read.
    from relay.application import prepared
    from relay.application.stories import close_feature

    confirming = HumanAction(
        PRODUCT_OWNER, "confirm-pause", "F1", "pause", {"reason": f"See {MARKER}."}
    )
    await close_feature(database, "shop", confirming)
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE prepared_actions SET consumed_by = 'confirm-pause' WHERE code = %s",
            (made["prepared"],),
        )
    [paused] = [
        each for each in await server.call("ledger", {}) if each["event"] == "feature.paused"
    ]
    assert paused["payload"]["said"] == understanding.WITHHELD
    assert paused["payload"]["request_id"] == "confirm-pause"

    # B3.2: one the Interpreter prepared before what it drew on was recorded is withheld.
    from relay.session.server import THE_INTERPRETER

    old = await prepared.prepare(
        database, "shop", "resume", "F1", None, None, "An older why.", "shown", "basis",
        by=THE_INTERPRETER,
    )  # fmt: skip
    told_now = await conversations.context(database, "shop", talk)
    [older] = [each for each in told_now["prepared_and_not_confirmed"] if each["code"] == old.code]
    assert older["why"] == understanding.WITHHELD

    # Every tool, not only those that read theory (I-7-B1.1).
    for tool in ("ledger", "status", "roadmap", "context"):
        given = await server.call(tool, {})
        assert MARKER not in json.dumps(given, default=str), tool
    ledger = await server.call("ledger", {})
    assert all(
        each["payload"] == {"withheld": "an ingest event: `understanding` gives what Relay holds of the project"}
        for each in ledger if each["event"].startswith("ingest.")
    ) and any(each["event"] == "feature.opened" for each in ledger)  # fmt: skip
    # B3.4, after the rest: another feature with the same words, stated by the Product Owner, is theirs.
    same_words = HumanAction(PRODUCT_OWNER, "start-2", "", "start", {"problem": recorded["text"]})
    assert (await relay.stories.start_feature("shop", same_words)).outcome == "started F2"
    shown_status = await server.call("status", {})
    problems = {each["feature"]: each["problem"] for each in shown_status["features"]}
    assert problems == {"F1": understanding.WITHHELD, "F2": recorded["text"]}
    assert before[0]["the_product_owner_said"] == "What do we know of billing?"
    assert before[0]["the_interpreters_reply_is"] == understanding.WITHHELD
    assert (
        before[1]["the_interpreters_reply_is"] == understanding.WITHHELD
    )  # it inherited the first
    page = await server.call("understanding", {"component": "billing", "section": "claims"})
    by_claim = {each["claim"]: each for each in page["records"]}
    assert by_claim[plain["entry"]]["statement"] == "The VAT entry point."
    assert by_claim[quoting["quoting"]] == {
        "claim": quoting["quoting"], "kind": "dependency", "withheld": understanding.NOT_NOW,
    }  # fmt: skip
    whole = await server.call("understanding", {"component": "billing"})
    assert whole["records"][0]["withheld"] == {understanding.NOT_NOW: 1, understanding.A_PERSONS: 1}
    assert MARKER not in json.dumps([page, whole])
    await conversations.settle_turn(database, third.turn_id, "applied", reply="Here.")
    # The feature's own work is not touched: its problem is as it was approved.
    async with database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT problem, drew_on FROM features WHERE feature_id = 'F1'"
            )
        ).fetchone()
        assert row is not None and MARKER in row["problem"] and row["drew_on"]["versions"] == [1]
    # A session of another conversation, afresh.
    other = await conversations.open_conversation(database, "shop")
    await conversations.begin_turn(database, other, "Hello.", "m")
    afresh = await conversations.context(database, "shop", other)
    # F2's problem is the Product Owner's own words, stated with no theory: it is theirs.
    afresh["features"] = [each for each in afresh["features"] if each["feature"] != "F2"]
    assert MARKER not in json.dumps(afresh, default=str)

    # In pages: a continuation is of the version, and a record too large is said to be.
    whole_page = await understanding.supply(
        database, "shop", other, component="billing", section="claims"
    )
    fits_one = understanding._size(whole_page) - 1  # it cannot all be on one page
    one = await understanding.supply(
        database, "shop", other, component="billing", section="claims", limit=fits_one
    )
    assert one["more"] >= 1 and one["next"]["after"] == len(one["records"])
    read, following = list(one["records"]), one["next"]
    assert understanding._size(one) <= fits_one and following is not None
    while following is not None:
        assert following["version"] == 2 and following["component"] == "billing"
        rest = await understanding.supply(database, "shop", other, **following, limit=fits_one)
        read, following = read + rest["records"], rest["next"]
        assert understanding._size(rest) <= fits_one
    assert [each["claim"] for each in read] == [each["claim"] for each in page["records"]]
    tiny = await understanding.supply(
        database, "shop", other, component="billing", section="claims", limit=300
    )
    assert tiny["records"][0]["too_large"] and "statement" not in tiny["records"][0]

    # With no approval in force, nothing of it is given; and nothing is recorded as supplied.
    async with database.connection() as connection, connection.transaction():
        await approvals.disallow(connection, "shop", "claude", "product-owner")
        supplied = await connection.execute(
            "SELECT count(*) AS n FROM conversation_theory_supplies"
        )
        counted = (await supplied.fetchone())["n"]  # type: ignore[index]
    nothing = await understanding.supply(database, "shop", other)
    # The version, and nothing of what it is of (I-7-B2.3).
    assert set(nothing) == {"theory_version", "withheld"}
    assert nothing["withheld"].startswith("everything: no approval")
    async with database.connection() as connection:
        supplied = await connection.execute(
            "SELECT count(*) AS n FROM conversation_theory_supplies"
        )
        assert (await supplied.fetchone())["n"] == counted  # type: ignore[index]


async def test_a_project_that_was_never_ingested_has_no_understanding_and_nothing_is_withheld(
    database: AsyncConnectionPool, shop: Path
) -> None:
    talk = await conversations.open_conversation(database, "shop")
    await conversations.begin_turn(database, talk, "Hello.", "m")
    context: dict[str, Any] = await conversations.context(database, "shop", talk)
    assert context["understanding"]["theory"] is None
    assert await conversations.record_analysis(database, talk, "Nothing is known yet.") == 1
    assert (await conversations.analysis_of(database, "shop", 1))["drew_on"] is None  # type: ignore[index]
    assert await conversations.withheld_from(database, talk) is None


def test_a_part_is_its_kind_and_its_position_and_the_root_is_a_component() -> None:
    """I-7-B1.7, I-7-B1.8: no database needed, only the rule."""
    from relay.ingest import inventory

    call = uuid.uuid7()
    rule = understanding.Rule(
        {"in_force": True, "with_uncommitted": False, "revision": 1},
        [{"path": "app.py", "version": "commit", "state": inventory.CLASSIFIED, "reason": None,
          "kind": "source"}],
        {}, {call: ["app.py"]}, (),
    )  # fmt: skip
    assert rule.component(".") and not rule.component("web")

    def part(kind: str, text: str) -> dict[str, Any]:
        return {"kind": kind, "position": 1, "state": "inferred", "text": text, "claims": [],
                "differs_from_a_confirmed_rule": False, "intent": None}  # fmt: skip

    said, _ = understanding._behaviour(
        rule,
        {"behaviour": "b", "component": ".", "call": str(call),
         "parts": [part("stimulus", "An amount is sent."), part("outcome", "It is accepted."),
                   part("failure_mode", "A negative amount is refused.")]},
        {},
    )  # fmt: skip
    assert [(each["kind"], each["text"]) for each in said["parts"]] == [
        ("stimulus", "An amount is sent."),
        ("outcome", "It is accepted."),
        ("failure_mode", "A negative amount is refused."),
    ]


def test_the_root_holds_its_files_and_not_its_directories() -> None:
    """I-7-B2.8: readiness and the Interpreter agree about what is in `.`."""
    from relay.ingest import inventory

    def row(path: str) -> dict[str, Any]:
        return {"path": path, "version": "commit", "state": inventory.CLASSIFIED, "reason": None,
                "kind": "source"}  # fmt: skip

    rule = understanding.Rule(
        {"in_force": True, "with_uncommitted": False, "revision": 1},
        [row("README.md"), row("billing/vat.py")], {}, {}, (),
    )  # fmt: skip
    assert rule.inside("README.md", ".") and rule.inside(".", ".")
    assert not rule.inside("billing", ".") and not rule.inside("billing/vat.py", ".")
    # The whole checkout can be named wherever any file may be given.
    below = understanding.Rule(
        {"in_force": True, "with_uncommitted": False, "revision": 1},
        [row("billing/vat.py")],
        {},
        {},
        (),
    )
    assert below.component(".") and below.nameable(".") and not below.nameable("web")


def test_a_withheld_behaviour_does_not_name_its_component() -> None:
    """I-7-B3.3: a component whose files may not be given is not named, even as the
    component a withheld behaviour belongs to."""
    from relay.ingest import inventory

    rows = [
        {"path": "billing/vat.py", "version": "commit", "state": inventory.CLASSIFIED,
         "reason": None, "kind": "source"},
        {"path": "billing/secret/notes.py", "version": "working", "state": inventory.CLASSIFIED,
         "reason": None, "kind": "source"},
    ]  # fmt: skip
    rule = understanding.Rule(
        {"in_force": True, "with_uncommitted": False, "revision": 1}, rows, {}, {}, ()
    )
    assert rule.component("billing") and not rule.component("billing/secret")
    said, _ = understanding._behaviour(
        rule,
        {"behaviour": "b", "component": "billing/secret", "call": str(uuid.uuid7()),
         "parts": [{"kind": "outcome", "position": 1, "state": "inferred", "text": "words",
                    "claims": [], "differs_from_a_confirmed_rule": False, "intent": None}]},
        {},
    )  # fmt: skip
    assert said["component"] is None and said["words_withheld"] == understanding.NOT_NOW
    assert "billing/secret" not in json.dumps(said)


async def test_a_record_that_fits_on_a_page_of_its_own_is_given(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-7-B3.9: too large only where it cannot be given alone."""
    world = World(database, await a_run(database, shell, shop), means)
    await world.allow("claude")
    long = "VAT is added. " * 140  # about 2,000 characters: as long as a statement may be
    by_key = await world.authored(
        claim("long", CODE, [1, 1], kind="interface", statement=long.strip())
    )
    assert (await theory.publish(database, "shop", world.identity))["state"] == "accepted"
    talk = await conversations.open_conversation(database, "shop")
    await conversations.begin_turn(database, talk, "Tell me.", "m")
    whole = await understanding.supply(
        database, "shop", talk, component="billing", section="claims"
    )
    [record] = whole["records"]
    # The page, with room for the continuation a page reserves.
    alone = understanding._size(whole) + 300
    assert understanding._size(record) > alone // 2  # it would not have fitted half a page
    again = await understanding.supply(
        database, "shop", talk, component="billing", section="claims", limit=alone
    )
    assert again["records"] == [record] and record["claim"] == by_key["long"]
    assert "too_large" not in record


def test_a_claim_whose_scope_may_not_be_named_is_withheld() -> None:
    """I-7-B2.3: its citations may be given; its scope names what may not."""
    from relay.ingest import inventory

    rows = [
        {"path": "billing/vat.py", "version": "commit", "state": inventory.CLASSIFIED,
         "reason": None, "kind": "source"},
        {"path": "billing/notes.py", "version": "working", "state": inventory.CLASSIFIED,
         "reason": None, "kind": "source"},
    ]  # fmt: skip
    call = uuid.uuid7()
    rule = understanding.Rule(
        {"in_force": True, "with_uncommitted": False, "revision": 1}, rows,
        {"c": call}, {call: ["billing/vat.py"]}, (),
    )  # fmt: skip
    cited = [{"path": "billing/vat.py", "lines": [1, 1], "version": "commit", "content": "git:x",
              "relationship": "supports", "file_kind": "source"}]  # fmt: skip
    base = {"claim": "c", "kind": "interface", "statement": "It adds VAT.", "asserted_status": "supported",
            "disputed": False, "citations": cited}  # fmt: skip
    given, _ = rule.claim({**base, "scope": "billing/vat.py"})
    assert given["statement"] == "It adds VAT."
    withheld, _ = rule.claim({**base, "scope": "billing/notes.py"})
    assert withheld == {"claim": "c", "kind": "interface", "withheld": understanding.NOT_NOW}
