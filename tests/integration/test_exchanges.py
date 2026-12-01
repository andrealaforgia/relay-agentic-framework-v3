"""A counterpart's review of a roadmap (slice 4, step 2): one exchange for one proposal,
rounds bound to the material they are of, findings that outlive whoever raised them, and
a gate that says how it opened."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.application import exchanges
from relay.application.exchanges import ReplyRefused
from relay.application.stories import (
    Kept,
    analyst_responded,
    counterpart_replied,
    counterpart_unavailable,
)
from relay.domain.story import ActionRefused, Principal, PrincipalKind, Receipt
from relay.runtime import configure
from tests.integration.decision_world import RATE, DecisionWorld
from tests.integration.fixtures import ANALYST, PRODUCT_OWNER, VERIFIER
from tests.integration.story_world import GREETS, STANDARD_RATE
from tests.integration.trunk_world import PROJECT


class Review:
    """A project whose roadmaps a counterpart reviews, and the counterpart's side of it."""

    def __init__(self, world: DecisionWorld) -> None:
        self.world, self.db = world, world.database

    async def with_counterpart(self, policy: str = "best_effort", **more: Any) -> None:
        await configure(
            self.db,
            counterpart={
                "roadmap": {"policy": policy, "provider": "codex", "model": "gpt-6-luna",
                            "calls": 6, "rounds": 4, **more}
            },
        )  # fmt: skip

    async def commission(self, kind: str = "plan") -> uuid.UUID:
        [work] = await self.world.column(
            f"SELECT assignment_id FROM assignments WHERE kind = '{kind}' AND state = 'wanted' "
            "ORDER BY created_at DESC LIMIT 1"
        )
        assert isinstance(work, uuid.UUID)
        return work

    async def propose(self, *stories: Any) -> uuid.UUID:
        await self.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
        return await self.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", list(stories), basis=0, submitted_for=await self.commission()
        )

    async def owed(self) -> dict[str, Any]:
        """The round the counterpart owes a reply to."""
        rows = await self.rows(
            "SELECT * FROM exchange_rounds WHERE state = 'owed' ORDER BY issued_at"
        )
        [round_] = rows
        return round_

    async def rows(self, query: str) -> list[dict[str, Any]]:
        async with self.db.connection() as connection:
            return [dict(each) for each in await (await connection.execute(query)).fetchall()]

    async def reply(self, round_: dict[str, Any] | uuid.UUID, **said: Any) -> dict[str, Any]:
        if isinstance(round_, dict):
            said.setdefault("reviewed", round_["digest"])
            round_id = round_["round_id"]
        else:
            round_id = round_
        said.setdefault("verdicts", [])
        async with self.db.connection() as connection, connection.transaction():
            return await counterpart_replied(connection, round_id, said)

    async def respond(self, round_id: uuid.UUID, *, restate: bool, **said: Any) -> None:
        async with self.db.connection() as connection, connection.transaction():
            await analyst_responded(connection, round_id, said, restate=restate)

    async def unavailable(self, round_id: uuid.UUID | None = None) -> dict[str, Any]:
        """The counterpart could not be had for the work of a round: the one owed."""
        if round_id is None:
            round_id = (await self.owed())["round_id"]
        async with self.db.connection() as connection, connection.transaction():
            return await counterpart_unavailable(connection, round_id)

    async def reconfirm(self) -> int:
        """What the Analyst's worker does with the reconfirmation of the roadmap that an
        answer owed: through the real service, which checks its grant and moves the
        proposal onto the basis. Returns how many it did."""
        done = 0
        for owed in await self.world.owed():
            if owed["subject"] == "roadmap":
                await self.world.reconfirm(owed)
                done += 1
        return done

    async def another_commission(self) -> uuid.UUID:
        """A second piece of this feature's roadmap work: a revision, owed beside it."""
        work = uuid.uuid7()
        async with self.db.connection() as connection:
            await connection.execute(
                "INSERT INTO assignments (assignment_id, project_id, subject, feature_id, kind, "
                "role, issued_on) SELECT %s, project_id, subject, feature_id, 'revise', role, "
                "issued_on FROM assignments WHERE kind = 'plan' LIMIT 1",
                (work,),
            )
        return work

    async def gate(self) -> dict[str, Any]:
        [gate] = await self.rows("SELECT * FROM gates WHERE kind = 'roadmap' AND state = 'open'")
        return gate


def challenge(
    claim: str = "exports are zero-rated, and the story says every sale",
) -> dict[str, Any]:
    return {
        "disposition": "CHALLENGE",
        "findings": [
            {"claim": claim, "evidence": "VAT rules for exports", "resolution": "say so",
             "blocking": True}
        ],
    }  # fmt: skip


@pytest.fixture
async def review(database: AsyncConnectionPool, tmp_path: Path, runner_image: str) -> Review:
    world = DecisionWorld(database, tmp_path, runner_image)
    world.base = await world.open()
    return Review(world)


async def test_with_no_counterpart_a_roadmap_goes_to_its_gate_as_it_always_did(
    review: Review,
) -> None:
    gate = await review.world.roadmap(STANDARD_RATE)

    [opened] = await review.rows("SELECT * FROM gates WHERE kind = 'roadmap'")
    assert opened["gate_id"] == gate and "review" not in opened["manifest"]
    assert await review.rows("SELECT * FROM exchanges") == []


async def test_with_a_counterpart_a_roadmap_is_published_for_its_commission_and_held(
    review: Review,
) -> None:
    """S4-3.5, S4-2.4: refused without the work that asked for it, before anything is
    written; held for review with it, the round storing what the gate would show."""
    await review.with_counterpart()
    await review.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    with pytest.raises(ActionRefused, match="published for the work that asked for it"):
        await review.world.stories.publish_roadmap(ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0)
    assert await review.rows("SELECT * FROM roadmaps") == []

    held = await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0, submitted_for=await review.commission()
    )

    assert await review.rows("SELECT * FROM gates") == []  # no gate until the review ends
    owed = await review.owed()
    assert held == owed["round_id"] and owed["number"] == 1
    assert owed["material"]["stories"][0]["story_id"] == "S1"
    assert owed["digest"] == exchanges.digest_of(owed["material"])
    [exchange] = await review.rows("SELECT * FROM exchanges")
    assert (exchange["policy"], exchange["provider"], exchange["model"]) == (
        "best_effort", "codex", "gpt-6-luna",
    )  # fmt: skip
    assert (exchange["cap"], exchange["allowance"], exchange["state"]) == (4, 6, "open")
    # A proposal under review is pending, as one at its gate is: no more roadmap work.
    from relay.application.assignments import _has_a_proposal_waiting

    async with review.db.connection() as connection:
        assert await _has_a_proposal_waiting(connection, PROJECT, "F1")


async def test_an_acceptance_of_exactly_what_is_shown_opens_the_gate_as_agreed(
    review: Review,
) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()

    done = await review.reply(owed, disposition="ACCEPT")

    assert done["outcome"] == "agreed"
    gate = await review.gate()
    assert gate["gate_id"] == done["gate"]
    assert gate["manifest"]["review"]["outcome"] == "agreed"
    assert gate["manifest"]["review"]["requested"] == {
        "provider": "codex",
        "model_asked_for": "gpt-6-luna",
        "effort_asked_for": "xhigh",
    }
    [reviewed] = gate["manifest"]["review"]["reviewed_by"]
    assert (reviewed["provider"], reviewed["said"], reviewed["of_this_proposal"]) == (
        "codex", "ACCEPT", True,
    )  # fmt: skip
    # What the person sees is exactly what the counterpart was shown.
    shown = {key: value for key, value in gate["manifest"].items() if key != "review"}
    assert shown == owed["material"]
    assert await review.world.decide(gate["gate_id"]) == Receipt(
        "effective", "approved", owed["digest"]
    )
    [exchange] = await review.rows("SELECT state, outcome FROM exchanges")
    assert (exchange["state"], exchange["outcome"]) == ("closed", "agreed")


async def test_a_challenge_rebutted_and_then_resolved_is_agreed_in_the_same_exchange(
    review: Review,
) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    assert (await review.reply(first, **challenge()))["next"] == "analyst"
    [finding] = await review.rows("SELECT * FROM exchange_findings")

    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted",
                   "why": "the problem says domestic sales only"}],
    )  # fmt: skip

    second = await review.owed()
    assert second["number"] == 2 and second["digest"] == first["digest"]  # restated
    done = await review.reply(
        second,
        disposition="ACCEPT",
        verdicts=[{"finding": str(finding["finding_id"]), "verdict": "resolved"}],
    )
    assert done["outcome"] == "agreed"
    assert await review.world.column("SELECT count(*) FROM exchanges") == [1]  # one exchange


async def test_an_amendment_is_the_next_round_of_the_same_exchange_on_the_same_allowance(
    review: Review,
) -> None:
    """S4-2.1: a cap of two. The Analyst accepts the finding and publishes changed
    material; the counterpart is given the original finding to verify in the last round.
    It still stands, and the gate opens as not agreed, showing it and the answer."""
    await review.with_counterpart(rounds=2)
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    [commission] = await review.world.column("SELECT commission FROM exchanges")
    await review.respond(
        first["round_id"], restate=False,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "accepted",
                   "why": "exports are now their own story"}],
    )  # fmt: skip

    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE, GREETS], basis=0, replaces=1,
        submitted_for=commission,  # type: ignore[arg-type]
    )  # fmt: skip

    second = await review.owed()
    assert second["number"] == 2 and second["digest"] != first["digest"]
    assert await review.world.column("SELECT count(*) FROM exchanges") == [1]
    [exchange] = await review.rows("SELECT cap, allowance FROM exchanges")
    assert (exchange["cap"], exchange["allowance"]) == (2, 6)  # as it started
    done = await review.reply(
        second,
        disposition="CHALLENGE",
        verdicts=[{"finding": str(finding["finding_id"]), "verdict": "stands"}],
        findings=challenge("and the greeting is no outcome")["findings"],
    )
    assert done["outcome"] == "not_agreed"
    review_shown = (await review.gate())["manifest"]["review"]
    assert review_shown["rounds"] == 2
    claims = {each["claim"]: each for each in review_shown["outstanding"]}
    assert claims["exports are zero-rated, and the story says every sale"]["the_analyst_answered"] == {
        "verdict": "accepted", "why": "exports are now their own story",
    }  # fmt: skip
    assert claims["and the greeting is no outcome"]["the_analyst_answered"].startswith("nothing")
    assert "NOT agreed" in review_shown["said"]


async def test_agreement_on_the_last_round_allowed_is_not_the_cap_being_reached(
    review: Review,
) -> None:
    """S5-1.8: the rounds are spent, and they are not why the gate opens."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)

    done = await review.reply(await review.owed(), disposition="ACCEPT")

    assert done["outcome"] == "agreed"
    assert await review.rows("SELECT * FROM events WHERE event_type = 'exchange.cap_reached'") == []


async def test_a_cap_of_one_and_a_first_challenge_is_not_agreed_with_no_answer(
    review: Review,
) -> None:
    """S4-1.4: the smallest case."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)

    done = await review.reply(await review.owed(), **challenge())

    assert done["outcome"] == "not_agreed"
    [outstanding] = (await review.gate())["manifest"]["review"]["outstanding"]
    assert outstanding["the_analyst_answered"] == (
        "nothing: there was no round left in which to answer"
    )
    # Said once, on the ledger (S5-1.8).
    [cap] = await review.rows(
        "SELECT payload FROM events WHERE event_type = 'exchange.cap_reached'"
    )
    assert (cap["payload"]["rounds"], cap["payload"]["cap"]) == (1, 1)


async def test_a_request_answered_and_then_an_outage_is_not_agreed_and_says_who_saw_what(
    review: Review,
) -> None:
    """S4-2.3: reviewed, nobody accepted, nothing blocking, and a person decides."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, disposition="REQUEST_INFORMATION", asks=["Net or gross today?"])
    [asked] = await review.rows("SELECT * FROM exchange_requests")
    await review.respond(
        first["round_id"], restate=True,
        requests=[{"request": str(asked["request_id"]), "answer": "Net, shown as gross"}],
    )  # fmt: skip

    done = await review.unavailable()

    assert done["outcome"] == "not_agreed"
    [shown] = (await review.gate())["manifest"]["review"]["asked"]
    assert shown == {
        "request": str(asked["request_id"]),
        "asked": "Net or gross today?",
        "answer": "Net, shown as gross",
        "note": "the counterpart has not seen this answer",
    }


async def test_no_counterpart_to_be_had_is_not_reviewed_or_waits_by_policy(
    review: Review,
) -> None:
    """S4-1.1, S4-1.5: best effort opens the gate as not reviewed; required waits."""
    await review.with_counterpart("best_effort")
    await review.propose(STANDARD_RATE)

    done = await review.unavailable()

    assert done["outcome"] == "not_reviewed"
    assert "no review by one is on record" in (await review.gate())["manifest"]["review"]["said"]


async def test_a_required_counterpart_that_cannot_be_had_leaves_the_proposal_waiting(
    review: Review,
) -> None:
    await review.with_counterpart("required")
    await review.propose(STANDARD_RATE)

    done = await review.unavailable()

    assert done["next"] == "waiting"
    assert await review.rows("SELECT * FROM gates") == []
    assert await review.world.column("SELECT state FROM exchanges") == ["waiting"]


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ({"disposition": "ACCEPT", "reviewed": "0" * 64}, "other material"),
        ({"disposition": "MAYBE"}, "one of ACCEPT"),
        ({"disposition": "CHALLENGE", "findings": []}, "a blocking finding"),
        ({**challenge(), "disposition": "ACCEPT"}, "acceptance with reservations"),
        ({"disposition": "ACCEPT_WITH_RESERVATIONS", "findings": challenge()["findings"]},
         "none of them blocks"),
        ({"disposition": "REQUEST_INFORMATION", "asks": []}, "asks something"),
        ({"disposition": "CHALLENGE", "findings": [{"claim": "x", "blocking": True}]},
         "a claim, evidence"),
        ({"disposition": "ACCEPT", "asks": ["In pounds?"]}, "an acceptance asks nothing"),
        ({"disposition": "REQUEST_INFORMATION", "asks": "Net?"}, "asks is a list"),
        ({"disposition": "ACCEPT", "verdicts": [None]}, "each verdict names a finding"),
        ({"disposition": "ACCEPT", "findings": None}, "findings is a list"),
        ({"disposition": "REQUEST_INFORMATION", "repeats": ["not-a-request"]},
         "a request that was answered"),
    ],
)  # fmt: skip
async def test_a_reply_that_cannot_be_read_one_way_is_refused(
    review: Review, said: dict[str, Any], why: str
) -> None:
    """D-13: refused, at the cost of a call, and nothing of it is recorded."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()

    with pytest.raises(ReplyRefused, match=why):
        await review.reply(owed, **said)

    assert (await review.owed())["round_id"] == owed["round_id"]
    assert await review.rows("SELECT * FROM exchange_findings") == []


async def test_a_reply_must_give_one_verdict_on_each_outstanding_finding(review: Review) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted", "why": "no"}],
    )  # fmt: skip
    second = await review.owed()

    with pytest.raises(ReplyRefused, match="exactly one verdict"):
        await review.reply(second, disposition="CHALLENGE", findings=challenge()["findings"])
    with pytest.raises(ReplyRefused, match="leaves no blocking finding standing"):
        await review.reply(
            second, disposition="ACCEPT",
            verdicts=[{"finding": str(finding["finding_id"]), "verdict": "stands"}],
        )  # fmt: skip


async def test_a_response_answers_each_finding_and_each_request_and_only_when_owed(
    review: Review,
) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    with pytest.raises(ActionRefused, match="no response is owed"):
        await review.respond(first["round_id"], restate=True)
    await review.reply(first, **challenge())

    with pytest.raises(ReplyRefused, match="each outstanding finding once"):
        await review.respond(first["round_id"], restate=True, findings=[])
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    with pytest.raises(ReplyRefused, match="says why"):
        await review.respond(
            first["round_id"], restate=True,
            findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted", "why": " "}],
        )  # fmt: skip


async def test_a_reply_to_a_round_that_is_no_longer_owed_is_evidence_and_does_nothing(
    review: Review,
) -> None:
    """S4-3.3: the basis moves while round one is out, the roadmap is reconfirmed, and
    round two is owed. Round one's late acceptance opens nothing, and round one counts."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")
    assert await review.reconfirm() == 1
    second = await review.owed()
    assert second["number"] == 2 and second["digest"] != first["digest"]

    late = await review.reply(first, disposition="ACCEPT")
    late_challenge = await review.reply(first, **challenge())

    assert late["applied"] is False and late_challenge["applied"] is False
    assert await review.rows("SELECT * FROM gates") == []
    assert await review.rows("SELECT * FROM exchange_findings") == []
    [kept] = await review.rows(
        f"SELECT state, late_reply FROM exchange_rounds WHERE round_id = '{first['round_id']}'"
    )
    assert kept["state"] == "abandoned" and kept["late_reply"]["disposition"] == "ACCEPT"
    assert (await review.owed())["round_id"] == second["round_id"]


async def test_an_assumption_recorded_after_an_acceptance_makes_it_of_other_material(
    review: Review,
) -> None:
    """S4-2.4, S4-3.2: compared before the gate opens as agreed, and again when the
    person decides."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)
    owed = await review.owed()
    await review.world.decisions.assume(VERIFIER, PROJECT, "F1", text="prices are in pounds")

    done = await review.reply(owed, disposition="ACCEPT")

    assert done["outcome"] == "not_agreed"  # the one acceptance was of other material
    shown = (await review.gate())["manifest"]["review"]
    assert "accepted_other_material" in shown
    # And at the moment of decision.
    gate = await review.gate()
    await review.world.decisions.assume(VERIFIER, PROJECT, "F1", text="and rounded down")
    stale = await review.world.decide(gate["gate_id"])
    assert stale.disposition == "stale" and "has changed since it opened" in stale.outcome
    reopened = await review.gate()
    assert reopened["gate_id"] != gate["gate_id"]
    texts = [each["text"] for each in reopened["manifest"]["decisions"]]
    assert "and rounded down" in " ".join(str(each) for each in texts)


async def test_what_is_sent_back_is_carried_into_the_proposal_that_answers_it(
    review: Review,
) -> None:
    """S4-3.4, S4-1.1: a not-agreed gate sent back; the counterpart then switched off for
    new work; the next proposal's gate still names what was left open."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), **challenge())
    gate = await review.gate()
    await review.world.decide(gate["gate_id"], "request_changes", reason="fix exports")
    await configure(review.db, counterpart={"roadmap": {"policy": "disabled"}})
    successor = (
        await review.commission("revise")
        if await review.world.column(
            "SELECT count(*) FROM assignments WHERE kind = 'revise' AND state = 'wanted'"
        )
        == [1]
        else await review.commission("plan")
    )

    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0, submitted_for=successor
    )

    shown = (await review.gate())["manifest"]["review"]
    assert shown["outcome"] == "not_agreed"
    [carried] = shown["outstanding"]
    assert carried["claim"] == "exports are zero-rated, and the story says every sale"
    assert carried["carried_on"] is True
    assert await review.world.column("SELECT state FROM exchanges ORDER BY started_at") == [
        "superseded",
        "gated",
    ]
    # Approved: disposed of by the person, as shown.
    await review.world.decide((await review.gate())["gate_id"])
    assert await review.world.column("SELECT state FROM exchange_findings ORDER BY finding_id") == [
        "superseded",
        "disposed",
    ]


async def test_an_allowance_is_reserved_at_admission_and_given_back_once(review: Review) -> None:
    """S4-3.6."""
    await review.with_counterpart(calls=2)
    await review.propose(STANDARD_RATE)
    [exchange] = await review.world.column("SELECT exchange_id FROM exchanges")
    calls = [uuid.uuid7() for _ in range(3)]

    async with review.db.connection() as connection, connection.transaction():
        taken = [await exchanges.reserve_slot(connection, exchange, each) for each in calls]  # type: ignore[arg-type]
        assert taken == [True, True, False]
        assert await exchanges.release_slot(connection, calls[0])
        assert not await exchanges.release_slot(connection, calls[0])  # once
        assert await exchanges.reserve_slot(connection, exchange, calls[2])  # type: ignore[arg-type]
    assert await review.world.column("SELECT used FROM exchanges") == [2]


async def test_the_same_material_presented_again_is_the_round_already_owed(review: Review) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()

    async with review.db.connection() as connection, connection.transaction():
        from relay.application.stories import reopen_roadmap_gate

        await reopen_roadmap_gate(connection, PROJECT, "F1")  # nothing has changed

    assert (await review.owed())["round_id"] == owed["round_id"]
    assert await review.world.column("SELECT count(*) FROM exchange_rounds") == [1]


async def test_an_acceptance_with_reservations_is_agreed_and_shows_them(review: Review) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)

    done = await review.reply(
        await review.owed(),
        disposition="ACCEPT_WITH_RESERVATIONS",
        findings=[{"claim": "rounding is not said", "evidence": "AC1", "resolution": "say it",
                   "blocking": False}],
    )  # fmt: skip

    assert done["outcome"] == "agreed"
    shown = (await review.gate())["manifest"]["review"]
    assert shown["outstanding"] == []
    assert [each["claim"] for each in shown["reservations"]] == ["rounding is not said"]


async def test_an_acceptance_is_not_agreement_while_the_exchange_has_a_question_open(
    review: Review,
) -> None:
    """S4-1.4, S4-S2-2.8: two questions from the same Analyst; only the one asked for the
    exchange's own work holds an acceptance."""
    from relay.application.decisions import ask_in

    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    [_commission] = await review.world.column("SELECT commission FROM exchanges")
    an_analyst = Principal(PrincipalKind.WORKER, "analyst@01a2", role="analyst")
    async with review.db.connection() as connection, connection.transaction():
        await ask_in(connection, an_analyst, "not-the-exchanges", PROJECT, "F1", story_id=None,
                     **RATE)  # fmt: skip
    first = await review.owed()
    assert (await review.reply(first, disposition="ACCEPT"))["outcome"] == "agreed"


async def test_a_question_asked_for_the_exchanges_work_holds_an_acceptance(
    review: Review,
) -> None:
    from relay.application.decisions import ask_in

    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    [commission] = await review.world.column("SELECT commission FROM exchanges")
    an_analyst = Principal(PrincipalKind.WORKER, "analyst@01a2", role="analyst")
    async with review.db.connection() as connection, connection.transaction():
        await ask_in(connection, an_analyst, "the-exchanges", PROJECT, "F1", story_id=None,
                     asked_for=commission, **RATE)  # type: ignore[arg-type]  # fmt: skip

    held = await review.reply(await review.owed(), disposition="ACCEPT")

    assert held["next"] == "analyst" and await review.rows("SELECT * FROM gates") == []


async def test_a_question_that_is_not_the_exchanges_does_not_hold_an_acceptance(
    review: Review,
) -> None:
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    await review.world.ask(None)  # the Verifier's

    done = await review.reply(await review.owed(), disposition="ACCEPT")

    assert done["outcome"] == "agreed"


async def test_a_gate_closed_with_no_decision_leaves_the_exchange_the_proposals(
    review: Review,
) -> None:
    """S4-3.1: agreed, gate open; an answer moves the basis and closes it undecided; the
    reconfirmation is the next round of the same exchange, on the same limits."""
    await review.with_counterpart(rounds=3)
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), disposition="ACCEPT")
    first_gate = await review.gate()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")
    assert await review.world.column(
        f"SELECT state FROM gates WHERE gate_id = '{first_gate['gate_id']}'"
    ) == ["superseded"]

    assert await review.reconfirm() == 1

    second = await review.owed()
    assert second["number"] == 2
    assert await review.world.column("SELECT count(*) FROM exchanges") == [1]
    [exchange] = await review.rows("SELECT state, cap, used FROM exchanges")
    assert (exchange["state"], exchange["cap"]) == ("open", 3)


async def test_an_exchange_that_carries_on_still_has_its_own_rounds(review: Review) -> None:
    """Round nought, what is carried on hangs from, is not a round of the counterpart's:
    with a cap of one, the successor's proposal is still reviewed once."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), **challenge())
    await review.world.decide((await review.gate())["gate_id"], "request_changes", reason="fix")
    [successor] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )

    held = await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip

    owed = await review.owed()
    assert held == owed["round_id"] and owed["number"] == 1
    assert await review.rows("SELECT * FROM gates WHERE state = 'open'") == []


async def test_a_cancelled_feature_gets_no_gate_from_a_reply_that_comes_after(
    review: Review,
) -> None:
    """S4-S2-1.1."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()

    assert (
        await review.world.close("cancel", reason="no longer needed")
    ).disposition == "effective"
    late = await review.reply(owed, disposition="ACCEPT")

    assert late["applied"] is False
    assert await review.rows("SELECT * FROM gates") == []
    assert await review.rows("SELECT * FROM inbox_items WHERE state = 'open'") == []
    assert await review.world.column("SELECT state FROM exchanges") == ["retired"]


async def test_a_proposal_whose_basis_moved_waits_for_its_author_whatever_else_happens(
    review: Review,
) -> None:
    """S4-S2-1.2, S4-S2-2.2: an answer moves the basis while round two is out, after round
    one raised a blocker. Round two's acceptance, which says the blocker is resolved, is
    kept, of what it reviewed, and disposes of nothing. Reconfirmed through the service,
    the cap spent, the gate opens not agreed with the blocker still outstanding."""
    await review.with_counterpart(rounds=2)
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted", "why": "no"}],
    )  # fmt: skip
    second = await review.owed()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    done = await review.reply(
        second,
        disposition="ACCEPT",
        verdicts=[{"finding": str(finding["finding_id"]), "verdict": "resolved"}],
    )

    assert done["applied"] is False and "waits for its author" in done["next"]
    assert await review.rows("SELECT * FROM gates") == []
    assert await review.world.column("SELECT state FROM exchange_findings") == ["outstanding"]
    assert await review.reconfirm() == 1
    shown = (await review.gate())["manifest"]["review"]
    assert shown["outcome"] == "not_agreed"
    [outstanding] = shown["outstanding"]
    assert outstanding["finding"] == str(finding["finding_id"])
    differs = [each["part"] for each in shown["accepted_other_material"]["what_differs"]]
    assert "decisions" in differs


async def test_a_restatement_on_a_moved_basis_spends_no_round_until_reconfirmed(
    review: Review,
) -> None:
    """S4-S2-2.3."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted", "why": "no"}],
    )  # fmt: skip

    assert await review.world.column("SELECT count(*) FROM exchange_rounds") == [1]
    assert await review.reconfirm() == 1
    assert (await review.owed())["number"] == 2


async def test_a_required_review_reconfirmed_onto_a_spent_cap_waits_for_a_decision(
    review: Review,
) -> None:
    """S4-S2-2.4: no outage reported; the basis moves, and the reconfirmation finds the
    one round spent. With nothing ever replied, a required review waits."""
    await review.with_counterpart("required", rounds=1)
    await review.propose(STANDARD_RATE)
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    assert await review.reconfirm() == 1

    assert await review.rows("SELECT * FROM gates") == []
    assert await review.world.column("SELECT state FROM exchanges") == ["waiting"]
    # The spent round is why it waits: said once, and not again when it is reconfirmed
    # again (S5-1.8).
    assert await review.world.column(
        "SELECT count(*) FROM events WHERE event_type = 'exchange.cap_reached'"
    ) == [1]
    question = await review.world.ask(None)
    await review.world.answer(question, "and imports too")
    await review.reconfirm()
    assert await review.world.column(
        "SELECT count(*) FROM events WHERE event_type = 'exchange.cap_reached'"
    ) == [1]


async def test_a_best_effort_review_reconfirmed_onto_its_spent_cap_says_the_cap_was_why(
    review: Review,
) -> None:
    """The reservation of S5-S2B review 2: no reply came, the basis moved, and the one
    round there was is spent. The cap is why the gate opens not reviewed, and is said so,
    once."""
    await review.with_counterpart("best_effort", rounds=1)
    await review.propose(STANDARD_RATE)
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    assert await review.reconfirm() == 1

    assert (await review.gate())["manifest"]["review"]["outcome"] == "not_reviewed"
    assert await review.world.column(
        "SELECT count(*) FROM events WHERE event_type = 'exchange.cap_reached'"
    ) == [1]


async def test_an_outage_while_the_basis_has_moved_opens_nothing_either(review: Review) -> None:
    await review.with_counterpart("best_effort")
    await review.propose(STANDARD_RATE)
    owed = await review.owed()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    done = await review.unavailable(owed["round_id"])

    assert "waits for its author" in done["next"]
    assert await review.rows("SELECT * FROM gates") == []


async def test_a_replaced_proposals_round_is_retired_though_the_successor_needs_no_review(
    review: Review,
) -> None:
    """S4-S2-1.3: the counterpart switched off for new work, and the proposal replaced by
    another commission's before the old round said anything."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    old = await review.owed()
    await configure(review.db, counterpart={"roadmap": {"policy": "disabled"}})

    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE, GREETS], basis=0, replaces=1,
        submitted_for=await review.another_commission(),
    )  # fmt: skip

    late = await review.reply(old, **challenge())
    assert late["applied"] is False
    assert await review.rows("SELECT * FROM exchange_findings") == []
    assert await review.world.column(
        f"SELECT state FROM exchange_rounds WHERE round_id = '{old['round_id']}'"
    ) == ["abandoned"]


async def test_a_required_review_that_cannot_be_had_stays_waiting_when_presented_again(
    review: Review,
) -> None:
    """S4-S2-1.4: presenting it again, as a reconfirmation does, opens no gate."""
    await review.with_counterpart("required", rounds=1)
    await review.propose(STANDARD_RATE)
    await review.unavailable()

    async with review.db.connection() as connection, connection.transaction():
        from relay.application.stories import reopen_roadmap_gate

        await reopen_roadmap_gate(connection, PROJECT, "F1")

    assert await review.rows("SELECT * FROM gates") == []
    assert await review.world.column("SELECT state FROM exchanges") == ["waiting"]


async def test_an_outage_reported_after_the_counterpart_replied_changes_nothing(
    review: Review,
) -> None:
    """S4-S2-1.4: the Analyst owns the next step; an outage of that round says nothing."""
    await review.with_counterpart("best_effort")
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())

    done = await review.unavailable(first["round_id"])

    assert done["next"] == "nothing" and await review.rows("SELECT * FROM gates") == []


async def test_a_commission_is_this_features_own_roadmap_work(review: Review) -> None:
    """S4-S2-1.5: another feature's plan is not this feature's commission."""
    await review.with_counterpart()
    await review.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await review.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F2", "and a receipt")
    [f2_plan] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind = 'plan' AND feature_id = 'F2'"
    )

    with pytest.raises(ActionRefused, match="not work of F1"):
        await review.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
            submitted_for=f2_plan,  # type: ignore[arg-type]
        )  # fmt: skip

    assert await review.rows("SELECT * FROM roadmaps") == []


async def test_a_reviewed_proposal_sent_back_makes_its_successor_not_agreed_not_unreviewed(
    review: Review,
) -> None:
    """S4-S2-1.6: accepted, sent back for a reason of the person's own; the successor's
    counterpart cannot be had. It was reviewed, and its successor's material was not
    accepted: not agreed."""
    await review.with_counterpart("best_effort")
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), disposition="ACCEPT")
    await review.world.decide((await review.gate())["gate_id"], "request_changes", reason="mine")
    [successor] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip

    done = await review.unavailable()

    assert done["outcome"] == "not_agreed"


async def test_a_counterpart_can_keep_its_objection_and_nothing_more(review: Review) -> None:
    """S4-S2-1.7: a challenge with the one finding standing, and no new one."""
    await review.with_counterpart(rounds=2)
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted",
                   "why": "domestic sales only"}],
    )  # fmt: skip

    done = await review.reply(
        await review.owed(),
        disposition="CHALLENGE",
        verdicts=[{"finding": str(finding["finding_id"]), "verdict": "stands"}],
    )

    assert done["outcome"] == "not_agreed"
    [outstanding] = (await review.gate())["manifest"]["review"]["outstanding"]
    assert outstanding["the_analyst_answered"] == {
        "verdict": "rebutted", "why": "domestic sales only",
    }  # fmt: skip


async def test_a_request_asked_again_keeps_the_answer_the_counterpart_saw(review: Review) -> None:
    """S4-S2-1.8: at the cap, the person is shown the question, the answer it was given,
    and that the counterpart saw it and asked again."""
    await review.with_counterpart(rounds=2)
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, disposition="REQUEST_INFORMATION", asks=["Net or gross?"])
    [asked] = await review.rows("SELECT * FROM exchange_requests")
    await review.respond(
        first["round_id"], restate=True,
        requests=[{"request": str(asked["request_id"]), "answer": "net"}],
    )  # fmt: skip

    done = await review.reply(
        await review.owed(), disposition="REQUEST_INFORMATION",
        repeats=[str(asked["request_id"])],
    )  # fmt: skip

    assert done["outcome"] == "not_agreed"
    [shown] = (await review.gate())["manifest"]["review"]["asked"]
    assert shown["request"] == str(asked["request_id"]) and shown["note"] == "unanswered"
    [earlier] = shown["answered_before_and_asked_again"]
    # Seen in round 2 of the review it was asked in: round numbers start again in each.
    assert (earlier["answer"], earlier["seen_in_round"]) == ("net", 2)
    assert earlier["seen_in_review"]


async def test_an_approval_of_a_reviewed_roadmap_is_on_record_with_the_material_approved(
    review: Review,
) -> None:
    """S4-S2-1.11."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()
    await review.reply(owed, disposition="ACCEPT")

    await review.world.decide((await review.gate())["gate_id"])

    [event] = await review.rows("SELECT payload FROM events WHERE event_type = 'exchange.approved'")
    assert event["payload"]["material_digest"] == owed["digest"]
    assert event["payload"]["outcome"] == "agreed"


async def test_a_commission_whose_proposal_was_sent_back_is_spent(review: Review) -> None:
    """S4-S2-2.1: republishing under the original plan would shed the blocker. Refused;
    under the successor work, the blocker is carried exactly once."""
    await review.with_counterpart(rounds=1)
    await review.propose(STANDARD_RATE)
    [original] = await review.world.column("SELECT commission FROM exchanges")
    await review.reply(await review.owed(), **challenge())
    await review.world.decide((await review.gate())["gate_id"], "request_changes", reason="fix")

    with pytest.raises(ActionRefused, match="already approved or sent back"):
        await review.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
            submitted_for=original,  # type: ignore[arg-type]
        )  # fmt: skip
    [successor] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' AND assignment_id <> "
        f"'{original}' ORDER BY created_at DESC LIMIT 1"
    )
    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip

    carried = await review.rows(
        "SELECT f.* FROM exchange_findings f JOIN exchanges e USING (exchange_id) "
        "WHERE e.state IN ('open', 'gated') AND f.state = 'outstanding'"
    )
    assert len(carried) == 1


async def test_a_proposal_published_before_review_was_on_is_not_taken_into_one(
    review: Review,
) -> None:
    """S4-S2-2.6: published with no commission while review was off; review turned on;
    reconfirmed twice. Each time it goes to its gate unreviewed, and no exchange starts."""
    await review.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await review.world.stories.publish_roadmap(ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0)
    await review.with_counterpart()

    for answer in ("exports are zero-rated", "and books too"):
        question = await review.world.ask(None)
        await review.world.answer(question, answer)
        assert await review.reconfirm() == 1
        gate = await review.gate()
        assert "review" not in gate["manifest"]

    assert await review.rows("SELECT * FROM exchanges") == []


async def test_a_requests_history_is_carried_on_and_a_request_is_repeated_once_a_round(
    review: Review,
) -> None:
    """S4-S2-2.7."""
    await review.with_counterpart(rounds=2)
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, disposition="REQUEST_INFORMATION", asks=["Net or gross?"])
    [asked] = await review.rows("SELECT * FROM exchange_requests")
    await review.respond(
        first["round_id"], restate=True,
        requests=[{"request": str(asked["request_id"]), "answer": "net"}],
    )  # fmt: skip
    second = await review.owed()
    with pytest.raises(ReplyRefused, match="a request that was answered"):
        await review.reply(
            second, disposition="REQUEST_INFORMATION",
            repeats=[str(asked["request_id"]), str(asked["request_id"])],
        )  # fmt: skip
    await review.reply(
        second, disposition="REQUEST_INFORMATION", repeats=[str(asked["request_id"])]
    )
    await review.world.decide((await review.gate())["gate_id"], "request_changes", reason="fix")
    [successor] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await configure(review.db, counterpart={"roadmap": {"policy": "disabled"}})

    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip

    [shown] = (await review.gate())["manifest"]["review"]["asked"]
    [earlier] = shown["answered_before_and_asked_again"]
    # Seen in round 2 of the review it was asked in: round numbers start again in each.
    assert (earlier["answer"], earlier["seen_in_round"]) == ("net", 2)
    assert earlier["seen_in_review"]


async def test_an_approval_of_a_reviewed_roadmap_names_its_material_and_so_does_its_replay(
    review: Review,
) -> None:
    """S4-S2-2.9: the receipt keeps its disposition and outcome, and names the material;
    sent again after the feature has moved on, it is answered the same."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    owed = await review.owed()
    await review.reply(owed, disposition="ACCEPT")
    from relay.domain.story import HumanAction

    approval = HumanAction(
        PRODUCT_OWNER, "approve-the-reviewed", str((await review.gate())["gate_id"]),
        "approve", {},
    )  # fmt: skip

    first = await review.world.stories.decide(approval)
    question = await review.world.ask("S1")
    await review.world.answer(question, "moved on")
    again = await review.world.stories.decide(approval)

    assert (first.disposition, first.outcome, first.material) == (
        "effective", "approved", owed["digest"],
    )  # fmt: skip
    assert again == first


async def test_a_malformed_late_reply_is_not_a_required_review(review: Review) -> None:
    """S4-S2-3.1: an acceptance that asks something, after the basis moved, is kept and
    is no review: reconfirmed onto the spent cap, the required review waits."""
    await review.with_counterpart("required", rounds=1)
    await review.propose(STANDARD_RATE)
    owed = await review.owed()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    await review.reply(owed, disposition="ACCEPT", asks=["In pounds?"])
    assert await review.reconfirm() == 1

    assert await review.rows("SELECT * FROM gates") == []
    assert await review.world.column("SELECT state FROM exchanges") == ["waiting"]
    [kept] = await review.rows("SELECT disposition, late_reply FROM exchange_rounds")
    assert kept["disposition"] is None and kept["late_reply"]["disposition"] == "ACCEPT"


async def test_a_reply_after_its_proposal_is_gone_resolves_nothing(review: Review) -> None:
    """S4-S2-3.2: round two reviewing a blocker; the proposal ends (as a withdrawal at
    reconfirmation leaves it, put in place here); round two's acceptance with the
    blocker resolved arrives. The successor inherits the blocker."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    first = await review.owed()
    await review.reply(first, **challenge())
    [finding] = await review.rows("SELECT * FROM exchange_findings")
    await review.respond(
        first["round_id"], restate=True,
        findings=[{"finding": str(finding["finding_id"]), "verdict": "rebutted", "why": "no"}],
    )  # fmt: skip
    second = await review.owed()
    async with review.db.connection() as connection:
        await connection.execute("UPDATE roadmaps SET state = 'superseded' WHERE revision = 1")

    done = await review.reply(
        second, disposition="ACCEPT",
        verdicts=[{"finding": str(finding["finding_id"]), "verdict": "resolved"}],
    )  # fmt: skip

    assert done["applied"] is False
    assert await review.world.column("SELECT state FROM exchange_findings") == ["outstanding"]
    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=await review.another_commission(),
    )  # fmt: skip
    carried = await review.rows(
        "SELECT f.claim FROM exchange_findings f JOIN exchanges e USING (exchange_id) "
        "WHERE e.state = 'open' AND f.state = 'outstanding'"
    )
    assert [each["claim"] for each in carried] == [
        "exports are zero-rated, and the story says every sale"
    ]


async def test_an_amendment_comes_with_the_analysts_response_or_not_at_all(
    review: Review,
) -> None:
    """S4-S2-3.3."""
    await review.with_counterpart()
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), **challenge())
    [commission] = await review.world.column("SELECT commission FROM exchanges")

    with pytest.raises(ActionRefused, match="has not been answered"):
        await review.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [STANDARD_RATE, GREETS], basis=0, replaces=1,
            submitted_for=commission,  # type: ignore[arg-type]
        )  # fmt: skip

    assert await review.world.column("SELECT count(*) FROM exchange_rounds") == [1]


async def test_a_commission_stays_spent_after_its_roadmap_is_superseded(review: Review) -> None:
    """S4-S2-3.4: revision one approved under the plan, revision two approved under a
    revision's work; the plan cannot commission a third."""
    gate = await review.propose(STANDARD_RATE)
    [plan] = await review.world.column("SELECT submitted_for FROM roadmaps")
    await review.world.decide(gate)
    second = await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [Kept("S1"), GREETS], basis=0, revises=1,
        submitted_for=await review.another_commission(),
    )  # fmt: skip
    await review.world.decide(second)
    assert await review.world.column("SELECT state FROM roadmaps ORDER BY revision") == [
        "superseded",
        "approved",
    ]

    with pytest.raises(ActionRefused, match="already approved or sent back"):
        await review.world.stories.publish_roadmap(
            ANALYST, PROJECT, "F1", [Kept("S1"), Kept("S2")], basis=0, revises=2,
            submitted_for=plan,  # type: ignore[arg-type]
        )  # fmt: skip


async def test_a_legacy_exchange_of_an_uncommissioned_proposal_keeps_its_findings(
    review: Review,
) -> None:
    """S4-S2-3.6: the build before took an uncommissioned proposal into a review, and it
    raised a blocker. After upgrade, a reconfirmation still shows it."""
    await review.world.stories.open_feature(PRODUCT_OWNER, PROJECT, "F1", "prices need VAT")
    await review.world.stories.publish_roadmap(ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0)
    [gate] = await review.world.column("SELECT gate_id FROM gates WHERE state = 'open'")
    async with review.db.connection() as connection:
        # What that build left: an exchange with no commission, its one round answered
        # with a challenge, and the gate it opened.
        await connection.execute(
            "INSERT INTO exchanges (exchange_id, project_id, feature_id, policy, provider, "
            "model, cap, allowance, state, outcome, gate_id) VALUES ('00000000-0000-7000-8000-"
            "0000000000e1', %s, 'F1', 'best_effort', 'codex', 'm', 1, 1, 'gated', "
            "'not_agreed', %s)",
            (PROJECT, gate),
        )
        await connection.execute(
            "INSERT INTO exchange_rounds (round_id, exchange_id, number, roadmap_revision, "
            "material, digest, state, disposition) VALUES ('00000000-0000-7000-8000-"
            "0000000000a1', '00000000-0000-7000-8000-0000000000e1', 1, 1, '{}'::jsonb, 'd', "
            "'settled', 'CHALLENGE')"
        )
        await connection.execute(
            "INSERT INTO exchange_findings (finding_id, exchange_id, raised_in, claim, evidence, "
            "resolution, blocking, state) VALUES (gen_random_uuid(), '00000000-0000-7000-8000-"
            "0000000000e1', '00000000-0000-7000-8000-0000000000a1', 'a legacy blocker', 'e', "
            "'r', true, 'outstanding')"
        )
    await review.with_counterpart()
    question = await review.world.ask(None)
    await review.world.answer(question, "exports are zero-rated")

    assert await review.reconfirm() == 1

    shown = (await review.gate())["manifest"]["review"]
    assert [each["claim"] for each in shown["outstanding"]] == ["a legacy blocker"]


async def test_a_gate_says_who_reviewed_which_revision_and_who_was_asked_now(
    review: Review,
) -> None:
    """S4-S2-3.8: provider A reviewed the first proposal; B is asked for its successor and
    cannot be had. The gate does not attribute A's review to B."""
    await review.with_counterpart("best_effort", provider="provider-a", model="a-1")
    await review.propose(STANDARD_RATE)
    await review.reply(await review.owed(), disposition="ACCEPT")
    await review.world.decide((await review.gate())["gate_id"], "request_changes", reason="mine")
    await review.with_counterpart("best_effort", provider="provider-b", model="b-1")
    [successor] = await review.world.column(
        "SELECT assignment_id FROM assignments WHERE kind IN ('plan', 'revise') "
        "AND state = 'wanted' ORDER BY created_at DESC LIMIT 1"
    )
    await review.world.stories.publish_roadmap(
        ANALYST, PROJECT, "F1", [STANDARD_RATE], basis=0,
        submitted_for=successor,  # type: ignore[arg-type]
    )  # fmt: skip

    await review.unavailable()

    shown = (await review.gate())["manifest"]["review"]
    assert shown["requested"] == {
        "provider": "provider-b",
        "model_asked_for": "b-1",
        "effort_asked_for": "xhigh",
    }
    [reviewed] = shown["reviewed_by"]
    assert (reviewed["provider"], reviewed["model_asked_for"]) == ("provider-a", "a-1")
    assert (reviewed["roadmap_revision"], reviewed["of_this_proposal"]) == (1, False)
