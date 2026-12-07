"""Ingest, slice I-9 (C-5): `relay explain`, with a stand-in Interpreter that uses Relay's
own session server as a real one would. No real Claude call is made here (D-20)."""

# ruff: noqa: F811 - the fixtures of the call tests are used here, by their names
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

from relay.application import conversations
from relay.ingest import approvals, calls, explain, theory
from relay.runtime import assemble, configure
from relay.session.server import Refused, Server
from tests.integration.test_ingest_calls import a_run, claim, means, shop  # noqa: F401
from tests.integration.test_ingest_reviews import CODE, World

SECRET = "an-explained-secret-0123456789"


async def published(
    database: AsyncConnectionPool, shell: dict[str, str], shop: Path, means: calls.Means
) -> tuple[World, dict[str, str]]:
    world = World(database, await a_run(database, shell, shop), means)
    await world.allow("claude")
    made = await world.authored(
        claim("entry", CODE, [1, 1], kind="interface", statement="The VAT entry point."),
        claim("adds", CODE, [1, 2], statement="VAT is added at 20 per cent."),
        claim("app", "web/app.ts", [1, 1], scope="web", statement="The web app is one constant."),
    )
    # The billing claim cites a web file as well, as a person might have (I-9-B1.4).
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_support (claim_id, evidence_id, relationship, rationale, "
            "checked_at) SELECT %s, evidence_id, 'supports', 'cited', clock_timestamp() "
            "FROM ingest_evidence WHERE run_id = %s AND path = 'web/app.ts'",
            (uuid.UUID(made["adds"]), uuid.UUID(world.identity)),
        )
    first = await theory.publish(database, "shop", world.identity)
    assert first["state"] == "accepted", first
    return world, made


def reply(*sentences: tuple[str, list[str]], not_known: list[str] | None = None) -> str:
    return json.dumps({
        "schema": explain.SCHEMA,
        "answer": [{"text": text, "claims": named} for text, named in sentences],
        "not_known": not_known or [],
    })  # fmt: skip


async def test_an_explanation_reads_its_scope_uses_one_tool_and_is_checked(
    database: AsyncConnectionPool, broker: redis.Redis, shop: Path, shell: dict[str, str],
    means: calls.Means, runner_image: str, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    world, made = await published(database, shell, shop, means)
    await configure(database, workspaces=str(shop.parent / "w"), mirrors=str(shop.parent / "m"),
                    image=runner_image)  # fmt: skip
    relay = await assemble(database, broker)
    monkeypatch.setenv("SHOP_API_TOKEN", SECRET)
    seen: dict[str, Any] = {}

    async def interpreter(brief: str, conversation: Any) -> tuple[str | None, str, str | None]:
        seen["briefing"] = brief
        server = Server(relay, "shop", conversation)
        turn = await conversations.begin_turn(database, conversation, "q", "m")
        # Every tool but `understanding` is refused, whatever it is told.
        for tool, arguments in (("note_question", {"text": "x"}), ("status", {}),
                                ("prepare", {"action": "pause", "of": "F1", "why": "x"})):  # fmt: skip
            with pytest.raises(Refused, match="understanding"):
                await server.call(tool, arguments)
        listing = await server.call("understanding", {})
        seen["listing"] = listing
        with pytest.raises(Refused, match="outside what this explanation may read"):
            await server.call("understanding", {"component": "web"})
        page = await server.call("understanding", {"component": "billing", "section": "claims"})
        seen["page"] = page
        assert "web/app.ts" not in json.dumps(page), page
        [adds] = [each for each in page["records"] if each.get("claim") == made["adds"]]
        assert adds["citations_outside_the_scope"] == 1
        text = reply(
            ("VAT is added at 20 per cent.", [made["adds"]]),
            (f"The web app is a constant {SECRET}.", [made["app"]]),
            ("Nothing else is known.", []),
        )
        await conversations.settle_turn(database, turn.turn_id, "applied", reply="kept elsewhere")
        return text, "applied", None

    done = await explain.ask(database, "shop", "How is VAT added?", ["billing"], interpreter)
    # Scoped: the briefing names only billing; the listing and its counts hold nothing of web.
    assert '"billing"' in seen["briefing"] and "web" not in seen["briefing"]
    listing = json.dumps(seen["listing"])
    assert "web/app.ts" not in listing and made["app"] not in listing
    assert seen["listing"]["outside_the_scope"] == 1
    assert {each["component"] for each in seen["listing"]["records"]} == {"billing"}
    # Checked against what was included: the web claim was never included, and is struck.
    assert done["state"] == "checked"
    first, second, third = done["answer"]
    assert first["claims"] == [{"claim": made["adds"], "included": True, "label": explain.INCLUDED}]
    assert explain.NOT_CHECKED in first["label"]
    assert (
        second["claims"][0]["label"] == explain.NOT_INCLUDED and second["label"] == explain.NOT_FROM
    )
    assert third["label"] == explain.NOT_FROM
    assert SECRET not in json.dumps(done)
    assert sorted(done["tools_refused"]) == ["note_question", "prepare", "status"]
    assert made["adds"] in done["claims_included"] and made["app"] not in done["claims_included"]
    # It is kept as it was checked, and it changed nothing.
    [kept] = await explain.history(database, "shop")
    assert kept["explanation"] == done["explanation"] and kept["answer"] == done["answer"]
    assert SECRET not in json.dumps(kept)
    async with database.connection() as connection:
        accepted = await theory.accepted_of(connection, "shop")
    assert accepted is not None and accepted["version"] == 1
    # What it drew on is kept, and decides whether it may be shown again (I-9-B1.3): of
    # committed source only, it is shown under a committed-only approval; one that drew
    # on uncommitted source is not.
    assert kept["drew_on_uncommitted_source"] is False
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_explanations SET result = result || "
            "'{\"drew_on_uncommitted_source\": true}' WHERE explanation_id = %s",
            (uuid.UUID(done["explanation"]),),
        )
    [narrowed] = await explain.history(database, "shop", done["explanation"])
    assert narrowed["result"] == explain.WITHHELD and "answer" not in narrowed
    assert "question" not in narrowed and "components" not in narrowed
    # Withdrawn, nothing of it is shown but that it was made.
    async with database.connection() as connection, connection.transaction():
        await approvals.disallow(connection, "shop", "claude", "product-owner")
    [withheld] = await explain.history(database, "shop", done["explanation"])
    assert withheld["result"] == explain.WITHHELD and "answer" not in withheld
    assert "How is VAT added?" not in json.dumps(withheld)
    del world


async def test_an_explanation_not_in_the_form_asked_for_is_unchecked_masked_and_bounded(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    await published(database, shell, shop, means)
    monkeypatch.setenv("SHOP_API_TOKEN", SECRET)

    async def rambling(brief: str, conversation: Any) -> tuple[str | None, str, str | None]:
        return f"It is {SECRET[:10]}" + f"{SECRET[10:]} and " + "x" * (70 * 1024), "applied", None

    done = await explain.ask(database, "shop", "Why?", [], rambling)
    assert done["state"] == "unchecked" and "answer" not in done
    assert SECRET not in json.dumps(done)
    assert done["unchecked"]["bytes_not_shown"] > 0
    assert len(done["unchecked"]["text"].encode()) <= explain.LARGEST

    # A known value across the cut is masked whole: masked first, then cut (I-9-B1.2).
    across = "x" * (explain.LARGEST - 12) + SECRET + "y" * 100
    cut = explain.bounded(across, (SECRET,))
    assert SECRET[:10] not in cut["text"] and len(cut["text"].encode()) <= explain.LARGEST

    # In the form asked for: a name that is not an identity is kept as none; and an
    # answer that the labels would make larger than the bound is unchecked.
    named = explain.checked(reply((f"It is {SECRET}.", [SECRET, "web/app.ts"])), set(), (SECRET,))
    assert named[0] == "checked" and SECRET not in json.dumps(named)
    assert {each["claim"] for each in named[1]["answer"][0]["claims"]} == {"[not a claim identity]"}
    many = reply(*[("s", [str(uuid.uuid4()) for _ in range(40)]) for _ in range(40)])
    assert len(many.encode()) <= explain.LARGEST
    grown = explain.checked(many, set(), ())
    assert grown[0] == "unchecked" and "too large once checked" in grown[1]["note"]

    async def lost(brief: str, conversation: Any) -> tuple[str | None, str, str | None]:
        return None, "uncertain", "the call was ended"

    gone = await explain.ask(database, "shop", "Why?", [], lost)
    assert gone["state"] == "did not end" and gone["turn"]["state"] == "uncertain"


async def test_an_explanation_is_refused_before_any_call_without_a_theory_scope_or_approval(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    called: list[Any] = []

    async def never(brief: str, conversation: Any) -> tuple[str | None, str, str | None]:
        called.append(brief)
        return None, "applied", None

    with pytest.raises(explain.ExplainRefused, match="relay ingest publish"):
        await explain.ask(database, "shop", "Why?", [], never)
    await published(database, shell, shop, means)
    with pytest.raises(explain.ExplainRefused, match="no component nowhere"):
        await explain.ask(database, "shop", "Why?", ["nowhere"], never)
    # `deploy` holds only a file whose name is sensitive: it is not named to Claude, in a
    # briefing or anywhere else (I-9-B1.4).
    with pytest.raises(explain.ExplainRefused, match="may not be named to claude"):
        await explain.ask(database, "shop", "Why?", ["deploy"], never)
    async with database.connection() as connection, connection.transaction():
        await approvals.disallow(connection, "shop", "claude", "product-owner")
    with pytest.raises(explain.NeedsApproval):
        await explain.ask(database, "shop", "Why?", [], never)
    assert called == []


async def test_the_behaviour_a_session_was_opened_for_is_carried_to_the_feature(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str]
) -> None:
    """I-9, C-7: two behaviours of one component, a session for each; each analysis, and
    each feature started from it, names its own; a newer version between turns is said."""
    from relay.application.stories import Stories
    from relay.domain.story import HumanAction
    from relay.ingest import understanding
    from tests.integration.fixtures import PRODUCT_OWNER
    from tests.integration.person import with_no_terminal
    from tests.integration.test_ingest_behaviours import Handing, behaviour, part
    from tests.integration.test_ingest_theory import ran

    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)
    from relay.ingest import runs

    found = await runs.read(database, made["run"])
    assert found is not None
    handing = Handing(database, made["run"], found["commit_hash"],
                      {each["path"]: each["content"] for each in found["rows"]})  # fmt: skip
    from tests.integration.test_ingest_behaviours import CODE as SOURCE

    await handing.hand_in(
        [handing.claim("entry", SOURCE, [1, 1], kind="interface", scope="billing"),
         handing.claim("adds", SOURCE, [1, 2], scope="billing")],
        [behaviour("vat", [part("VAT is added.", "adds")]),
         behaviour("rounds", [part("It rounds to the penny.", "adds")])],
    )  # fmt: skip
    first = await theory.publish(database, "shop", handing.identity)
    assert first["state"] == "accepted", first
    async with database.connection() as connection:
        content = (await theory.accepted_of(connection, "shop"))["content"]  # type: ignore[index]
    ids = [each["behaviour"] for each in content["behaviours"]]
    assert len(ids) == 2

    sessions = []
    for each in ids:
        talk = await conversations.open_conversation(database, "shop")
        await understanding.bind_behaviour(database, talk, {
            "project": "shop", "version": 1, "behaviour": each, "theory_id": first["theory"],
        })  # fmt: skip
        sessions.append(talk)
    talk = sessions[0]
    async with database.connection() as connection:
        said = await understanding.subject_now(connection, talk)
    assert said["started_from_behaviour"]["behaviour"] == ids[0]
    assert said["started_from_behaviour"]["now"] == "the version selected is the one accepted now"

    # A newer version is accepted before a later turn: the session says how the
    # behaviour stands in it.
    await ran(handing)  # what it is built from changes; its behaviours do not
    second = await theory.publish(database, "shop", handing.identity)
    assert second["state"] == "accepted" and second["version"] == 2
    async with database.connection() as connection:
        now = await understanding.subject_now(connection, talk)
    assert now["started_from_behaviour"]["now"] == "unchanged in version 2, accepted now"
    # A continued provider session is told so too, before what the person typed: it
    # has no fresh briefing to read it in (I-9-B1.15).
    from relay.session import host

    told = await host._with_subject(database, talk, "And now?")
    assert told.endswith("\n\nAnd now?") and "unchanged in version 2, accepted now" in told
    unbound = await conversations.open_conversation(database, "shop")
    assert await host._with_subject(database, unbound, "And now?") == "And now?"

    versions = []
    for talk, each in zip(sessions, ids, strict=True):
        turn = await conversations.begin_turn(database, talk, "q", "m")
        recorded = await conversations.record_analysis(database, talk, f"About {each}.")
        await conversations.settle_turn(database, turn.turn_id, "applied", reply="ok")
        versions.append(recorded)
    services = Stories(database)
    receipts = []
    for number in versions:
        receipts.append(await services.start_feature(
            "shop", HumanAction(PRODUCT_OWNER, f"start-{number}", "", "start",
                                {"problem": "Fix it.", "analysis": str(number)}),
        ))  # fmt: skip
    origins = []
    async with database.connection() as connection:
        for row in await (
            await connection.execute(
                "SELECT origin FROM features WHERE project_id = 'shop' ORDER BY feature_id"
            )
        ).fetchall():
            origins.append(row["origin"])
    assert [each["selected"]["behaviour"] for each in origins] == ids
    assert all(each["selected"]["version"] == 1 for each in origins)
    assert all(f"from behaviour {b}" in r.outcome for b, r in zip(ids, receipts, strict=True))
