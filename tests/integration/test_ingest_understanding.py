"""Ingest, slice I-7, step 4: what the Problem Interpreter is given of the accepted
theory, held to the approval as it is; a turn that reads one version; and what was
written from it, through an analysis, a note, a feature and a rebuilt briefing.
Stand-ins only: no model is called."""

# ruff: noqa: F811 - fixtures are used by their names
from __future__ import annotations

import json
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
    assert by_claim[plain["entry"]]["citations"] == [
        {"path": CODE, "lines": [1, 1], "version": "commit", "relationship": "supports", "file_kind": "source"}
    ]  # fmt: skip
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
        and context["analysis"]["version"] == 1
    )
    assert (
        context["notes"][0]["question"] == understanding.WITHHELD
        and context["notes"][0]["note"] == note["note"]
    )
    assert context["features"][0]["problem"] == understanding.WITHHELD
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
        row = await (await connection.execute("SELECT problem, drew_on FROM features")).fetchone()
        assert row is not None and MARKER in row["problem"] and row["drew_on"]["versions"] == [1]
    # A session of another conversation, afresh.
    other = await conversations.open_conversation(database, "shop")
    await conversations.begin_turn(database, other, "Hello.", "m")
    assert MARKER not in json.dumps(
        await conversations.context(database, "shop", other), default=str
    )

    # In pages: a continuation is of the version, and a record too large is said to be.
    fits_one = 2 * len(json.dumps(by_claim[plain["entry"]]).encode()) + 10
    one = await understanding.supply(
        database, "shop", other, component="billing", section="claims", limit=fits_one
    )
    assert len(one["records"]) == 1 and one["more"] == 2 and one["next"]["after"] == 1
    read, following = list(one["records"]), one["next"]
    while following is not None:
        assert following["version"] == 2 and following["component"] == "billing"
        rest = await understanding.supply(database, "shop", other, **following, limit=fits_one)
        read, following = read + rest["records"], rest["next"]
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
    assert nothing["withheld"].startswith("everything: no approval") and "records" not in nothing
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
