"""Slice 7, step 2: conversations. A review's outcome, what a person decided about it,
and what arrived too late are three things, each shown (S7-2.6, S7-3.4, S7-3.5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import conversations
from relay.application.exchanges import _retained
from relay.dashboard import reads
from tests.integration.decision_world import DecisionWorld
from tests.integration.story_world import STANDARD_RATE
from tests.integration.test_dashboard import local
from tests.integration.test_exchanges import Review, challenge
from tests.integration.trunk_world import PROJECT


@pytest.fixture
async def review(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> Review:
    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return Review(world)


async def page(review: Review, path: str, project: str = PROJECT) -> httpx.Response:
    async with local(review.db, project) as browser:
        return await browser.get(path)


async def the_exchange(review: Review) -> str:
    [found] = await review.rows("SELECT exchange_id::text FROM exchanges")
    return str(found["exchange_id"])


def test_the_replies_a_round_retains_are_shown_as_its_record_has_them() -> None:
    """S7-3.5: an effective challenge and a late acceptance are two replies; one stale
    acceptance stored as both is one, and took no effect."""
    challenged, accepted = {"disposition": "CHALLENGE"}, {"disposition": "ACCEPT"}
    two = _retained({"reply": challenged, "late_reply": accepted, "disposition": "CHALLENGE"})
    assert [(each["disposition"], each["took_effect"]) for each in two] == [
        ("CHALLENGE", True),
        ("ACCEPT", False),
    ]
    one = _retained({"reply": accepted, "late_reply": accepted, "disposition": None})
    assert [(each["disposition"], each["took_effect"]) for each in one] == [("ACCEPT", False)]
    only_late = _retained({"reply": None, "late_reply": accepted, "disposition": None})
    assert [(each["disposition"], each["took_effect"]) for each in only_late] == [("ACCEPT", False)]
    assert {each["arrived"] for each in two + one + only_late} == {"time not recorded"}
    assert _retained({"reply": None, "late_reply": None, "disposition": None}) == []


async def test_a_review_not_agreed_and_then_approved_shows_both_and_what_is_outstanding(
    review: Review,
) -> None:
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), **challenge("exports are <b>zero-rated</b>"))
    gate = await review.gate()
    identity = await the_exchange(review)

    before = await page(review, f"/review/{identity}")
    await review.world.decide(gate["gate_id"])
    after = await page(review, f"/review/{identity}")

    assert before.status_code == 200 and "not agreed: a counterpart reviewed it" in before.text
    assert "exports are &lt;b&gt;zero-rated&lt;/b&gt;" in before.text  # shown, not run
    assert "Raised by the counterpart in round 1" in before.text and "blocking" in before.text
    assert "CHALLENGE (took effect; 1 finding(s) raised; time not recorded)" in before.text
    # The outcome stays what the gate showed; the approval is a person's decision beside it.
    assert "not agreed: a counterpart reviewed it" in after.text
    assert "gate.approved, by product-owner" in after.text
    assert f'href="/gate/{gate["gate_id"]}"' in after.text
    async with review.db.connection() as connection:
        facts = await reads.review(connection, PROJECT, identity)
        listed = await reads.conversations(connection, PROJECT)
        # What the review said of its limit is the feature's, though its event names the
        # review (S7-S1-1.2).
        capped = await reads.ledger_window(
            connection, PROJECT, reads.Filters(event="exchange.cap_reached", feature="F1")
        )
    assert facts is not None and facts["late_replies"] == []
    assert [each["what"] for each in facts["decisions"]] == ["gate.approved"]
    assert [each["exchange"] for each in listed["reviews"]] == [identity]
    assert len(capped["events"]) == 1
    # Of this project only (S7-1.2).
    assert (await page(review, f"/review/{identity}", "another")).status_code == 404
    assert (await page(review, "/review/not-one")).status_code == 404


async def test_a_late_acceptance_is_kept_shown_and_changes_nothing_of_the_review(
    review: Review,
) -> None:
    """The basis moves while round one is out; its acceptance arrives after."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")
    assert await review.reconfirm() == 1
    await review.reply(first, disposition="ACCEPT")
    identity = await the_exchange(review)

    shown = await page(review, f"/review/{identity}")
    async with review.db.connection() as connection:
        facts = await reads.review(connection, PROJECT, identity)

    assert facts is not None
    [late] = facts["late_replies"]
    assert (late["round"], late["disposition"], late["took_effect"]) == (1, "ACCEPT", False)
    assert (
        facts["outcome"].startswith("none yet")
        and "Round 1: ACCEPT, time not recorded" in shown.text
    )
    assert "applied to nothing" in shown.text


async def test_questions_decisions_and_a_session_are_shown_with_who_said_what(
    review: Review,
) -> None:
    world = review.world
    await world.decide(await world.roadmap(STANDARD_RATE))
    question = await world.ask("S1")
    await world.answer(question, "zero-rated <i>always</i>")
    talk = await conversations.open_conversation(world.database, PROJECT)
    turn = await conversations.begin_turn(
        world.database, talk, "what is <waiting>?", "claude-haiku-5-5"
    )

    said = await page(review, "/conversations")
    session = await page(review, f"/session/{talk}")

    assert said.status_code == 200 and "Which VAT rate applies to books?" in said.text
    assert "Asked by" in said.text and "zero-rated &lt;i&gt;always&lt;/i&gt;" in said.text
    assert "F1/D1" in said.text and f'href="/session/{talk}"' in said.text
    assert "what is &lt;waiting&gt;?" in session.text and "<waiting>" not in session.text
    async with world.database.connection() as connection:
        facts: Any = await reads.session(connection, PROJECT, str(talk))
    assert facts["turns"][0]["you_said"] == "what is <waiting>?" and turn is not None
    assert "provider_session" not in str(facts) and "envelope" not in str(facts)
    assert (await page(review, f"/session/{talk}", "another")).status_code == 404
