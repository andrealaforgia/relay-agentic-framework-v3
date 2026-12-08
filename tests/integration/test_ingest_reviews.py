"""Ingest, slice I-6: reviews of claims by a counterpart, on stand-in providers. No real
Codex or Claude call is made here (D-20)."""

# ruff: noqa: F811 - the fixtures of the call tests are used here, by their names
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import approvals, calls, claims, questions, reviews, runs
from relay.persistence.ledger import read_events
from relay.providers.claude import Outcome, ProviderResult
from relay.providers.stream import Terminal
from tests.integration.test_ingest import count
from tests.integration.test_ingest_calls import (  # noqa: F401 - fixtures
    StandIn,
    a_run,
    call_rows,
    claim,
    means,
    replying,
    shop,
)

CODE, TEST = "billing/vat.py", "billing/tests/test_vat.py"


def saying(*verdicts: dict[str, Any]) -> ProviderResult:
    return ProviderResult(
        Outcome.RETURNED,
        Terminal({
            "type": "result", "subtype": "success", "is_error": False,
            "structured_output": {"verdicts": list(verdicts)}, "total_cost_usd": 0.01,
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 10, "outputTokens": 5, "costUSD": 0.01}},
        }),
    )  # fmt: skip


def verdict(
    of: str, what: str = "accept", statement: str = "", *cited: tuple[str, int, int], **more: str
) -> dict[str, Any]:
    return {"claim": of, "verdict": what, "statement": statement,
            "counterevidence": [{"path": path, "lines": [first, last]} for path, first, last in cited],
            "investigation": more.get("investigation", ""), "resolution": more.get("resolution", "")}  # fmt: skip


class World:
    def __init__(self, database: AsyncConnectionPool, identity: str, means: calls.Means) -> None:
        self.database, self.identity, self.means = database, identity, means
        self.codex, self.claude = StandIn(), StandIn()

    def reviewers(self, **unavailable: str) -> dict[str, reviews.Reviewer | str]:
        made: dict[str, reviews.Reviewer | str] = {
            "codex": reviews.Reviewer(
                self.codex, replace(self.means, stage=calls.REVIEW, provider="codex")
            ),
            "claude": reviews.Reviewer(
                self.claude, replace(self.means, stage=calls.REVIEW, provider="claude")
            ),
        }
        made.update(unavailable)
        return made

    async def allow(
        self, *providers: str, uncommitted: bool = False, calls_allowed: int = 20
    ) -> None:
        async with self.database.connection() as connection, connection.transaction():
            for provider in providers:
                await approvals.allow(
                    connection, "shop", provider, 30, uncommitted, "product-owner"
                )
            await approvals.set_limit(
                connection, "shop", self.identity, str(calls_allowed), "keep", "product-owner"
            )

    async def authored(self, *given: dict[str, Any]) -> dict[str, str]:
        """Claims from an architecture call by Claude: text a model wrote, of files it was given."""
        done = await calls.discover(
            self.database,
            StandIn(replying(*given)),
            self.means,
            project="shop",
            run=self.identity,
            again=True,
        )
        assert done["state"] == "applied", done
        return {each["key"]: each["claim"] for each in done["receipt"]["recorded"]}

    async def start(self, *named: str, **more: Any) -> dict[str, Any]:
        # These tests make each review on purpose: asked for again, a review is the one
        # made before unless `again` (I-10-B2.7), which is tested on its own.
        more.setdefault("again", True)
        return await reviews.start(
            self.database, more.pop("reviewers", self.reviewers()), project="shop", run=self.identity,
            named=list(named), **more,
        )  # fmt: skip

    async def again(self, review: str, **more: Any) -> dict[str, Any]:
        return await reviews.again(
            self.database,
            more.pop("reviewers", self.reviewers()),
            project="shop",
            review=review,
            **more,
        )

    async def found(self) -> dict[str, Any]:
        return await claims.read(self.database, self.identity)

    async def standing(self, claim_id: str) -> dict[str, Any]:
        return reviews.standing(await self.found())[claim_id][-1]

    async def respond(
        self, review: str, *responses: dict[str, Any], send_to: tuple[str, ...] = ("codex",)
    ) -> dict[str, Any]:
        data = json.dumps(
            {"schema": "relay.ingest.response/1", "review": review, "responses": list(responses)}
        ).encode()
        run_record = await runs.read(self.database, self.identity)
        assert run_record is not None
        async with self.database.connection() as connection, connection.transaction():
            row = await (
                await connection.execute(
                    "SELECT * FROM ingest_reviews WHERE review_id::text = %s", (review,)
                )
            ).fetchone()
            assert row is not None
            return await reviews.respond(
                connection, run_record, dict(row), data, "operator", list(send_to)
            )


@pytest.fixture
async def world(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> World:
    made = World(database, await a_run(database, shell, shop), means)
    await made.allow("claude", "codex")
    return made


async def test_a_counterpart_is_given_the_claims_and_their_evidence_and_can_challenge(
    world: World,
) -> None:
    """AC-05: Codex receives the primary evidence, in what it is told and with an empty
    directory; its challenge is recorded with counterevidence that was checked; and the
    claim is not accepted by a reviewer while that stands."""
    by_key = await world.authored(
        claim("sound", CODE, [1, 2]), claim("doubtful", CODE, [2, 2], confidence_rationale="zq-rationale"),
        claim("unanswered", TEST, [1, 1]), claim("twice", TEST, [1, 1]), claim("uncited", None, status="unknown"),
        claim("badly-challenged", CODE, [1, 1]),
    )  # fmt: skip
    world.codex.results.append(saying(
        verdict(by_key["sound"]),
        verdict(by_key["doubtful"].upper(), "challenge", "It multiplies, and the claim says it adds.",
                (CODE, 2, 2), investigation="Read the function.", resolution="State what it returns."),
        verdict(by_key["twice"]), verdict(by_key["twice"], "request_information", "Which test?"),
        verdict(by_key["badly-challenged"], "challenge", "No.", ("nowhere.py", 1, 1),
                investigation="x", resolution="y"),
        verdict("00000000-0000-7000-8000-000000000000"),
    ))  # fmt: skip
    review = await world.start()

    # What the reviewer was told, and that it was given no files.
    [request] = world.codex.requests
    assert world.codex.saw == [{}] and world.claude.requests == []
    assert (
        "2:     return net * 1.2" in request.briefing
        and f"CLAIM {by_key['sound']}" in request.briefing
    )
    assert "A claim called doubtful." in request.briefing and f'FILE "{CODE}"' in request.briefing
    for withheld in ("zq-rationale", "supported", "confidence", "archaeologist", by_key["uncited"]):
        assert withheld not in request.briefing, withheld
    assert request.schema is calls.REVIEW_SCHEMA
    rows = await call_rows(world.database)
    assert (rows[-1]["stage"], rows[-1]["provider"], rows[-1]["role"]) == (
        "review",
        "codex",
        "counterpart-reviewer",
    )
    assert rows[-1]["state"] == "applied" and rows[-1]["reply_schema"] == "review/1"

    assert (review["state"], review["rounds_settled"], review["limit_of_rounds"]) == ("open", 1, 2)
    [made] = review["attempts"]
    assert (made["reviewer"], made["settled"], made["owed"], made["claims_sent"]) == (
        "codex",
        True,
        False,
        5,
    )
    assert made["not_sent"] == [{"claim": by_key["uncited"],
                                 "reason": "has no citation: there is no primary evidence to review it against"}]  # fmt: skip
    standing = {each["claim"]: each for each in review["claims"]}
    assert standing[by_key["sound"]]["standing"] == "accepted by a reviewer"
    assert standing[by_key["sound"]]["by"] == "another provider (codex)"
    assert standing[by_key["doubtful"]]["standing"] == "challenged"
    [item] = standing[by_key["doubtful"]]["items"]
    assert (item["kind"], item["state"], item["what_would_resolve_it"]) == (
        "challenge",
        "open",
        "State what it returns.",
    )
    assert item["counterevidence"][0]["path"] == CODE and item["counterevidence"][0]["lines"] == [
        2,
        2,
    ]
    assert standing[by_key["unanswered"]]["standing"] == "not reviewed: no verdict given"
    assert (
        standing[by_key["twice"]]["standing"] == "not reviewed: two verdicts given: neither taken"
    )
    assert standing[by_key["badly-challenged"]]["standing"].startswith(
        "not reviewed: refused: a challenge cites"
    )
    assert standing[by_key["uncited"]]["standing"].startswith("not reviewed: it has no citation")
    # Nothing of any claim changed, and what readers see is versioned by the review.
    found = await world.found()
    assert {each["asserted_status"] for each in found["claims"]} == {"supported", "unknown"}
    assert found["revisions"][-1]["cause"] == "review"
    markdown = claims.render(found).decode()
    assert "## Reviews" in markdown and "two models agreeing verifies nothing" in markdown
    assert found["revisions"][-1]["digest"] == hashlib.sha256(markdown.encode()).hexdigest()
    events = [each.event_type for each in await read_events(world.database, "shop")]
    assert events.count("ingest.review.round_settled") == 1


async def test_rounds_responses_the_limit_and_what_an_answer_settles(world: World) -> None:
    """I-6.5, I-6.6, I-6-R2.6: a rebuttal accepted; a concession, which accepts nothing;
    a request informed; the limit, which escalates; and the Product Owner's answer."""
    by_key = await world.authored(
        claim("rebutted", CODE, [1, 2]), claim("conceded", CODE, [2, 2]),
        claim("asked", TEST, [1, 1]), claim("stubborn", TEST, [1, 1]),
        # It proposes to supersede the one that will be conceded: a successor is that.
        claim("better", CODE, [1, 1], relations=[{"type": "supersedes", "key": "conceded"}]),
    )  # fmt: skip
    challenge = {"investigation": "Look.", "resolution": "Say."}
    world.codex.results.append(saying(
        verdict(by_key["rebutted"], "challenge", "Wrong.", (CODE, 1, 1), **challenge),
        verdict(by_key["conceded"], "challenge", "Also wrong.", (CODE, 2, 2), **challenge),
        verdict(by_key["asked"], "request_information", "What does the test assert?"),
        verdict(by_key["stubborn"], "challenge", "No.", (TEST, 1, 1), **challenge),
    ))  # fmt: skip
    names = [by_key[each] for each in ("rebutted", "conceded", "asked", "stubborn")]
    review = await world.start(*names)
    items = {each["claim"]: each["items"][0]["item"] for each in review["claims"]}

    receipt = await world.respond(
        review["review"],
        {"item": items[by_key["rebutted"]], "kind": "rebut", "statement": "Line 1 defines it.",
         "evidence": [{"path": CODE, "lines": [1, 1]}]},
        {"item": items[by_key["conceded"]], "kind": "concede", "successor": by_key["better"]},
        {"item": items[by_key["asked"]], "kind": "inform", "statement": "It asserts nothing.",
         "evidence": [{"path": TEST, "lines": [1, 1]}]},
        {"item": items[by_key["stubborn"]], "kind": "rebut", "statement": "It is right.",
         "evidence": [{"path": TEST, "lines": [1, 1]}]},
        {"item": "00000000-0000-7000-8000-000000000000", "kind": "rebut", "statement": "x"},
        {"item": items[by_key["asked"]], "kind": "inform", "statement": "again"},
    )  # fmt: skip
    assert [each.get("kind") for each in receipt["responses"]] == [
        "rebut",
        "concede",
        "inform",
        "rebut",
        None,
        None,
    ]
    assert (await world.respond(review["review"], {"item": "x"}))["responses"][0]["refused"]
    # A concession never accepts anything: the original keeps its counterevidence.
    conceded = await world.standing(by_key["conceded"])
    assert conceded["standing"] == "challenged, and conceded by operator"
    assert conceded["items"][0]["counterevidence"][0]["lines"] == [2, 2]

    world.codex.results.append(saying(
        verdict(by_key["rebutted"]), verdict(by_key["asked"]),
        verdict(by_key["stubborn"], "maintain", "Still no."), verdict(by_key["better"]),
    ))  # fmt: skip
    second = await world.again(review["review"])
    told = world.codex.requests[-1].briefing
    assert "the response (rebut): Line 1 defines it." in told and "This is round 2" in told
    assert f"CLAIM {by_key['better']}" in told and f"CLAIM {by_key['conceded']}" not in told
    # The limit was two rounds: reaching it is escalation, and never acceptance.
    assert (second["state"], second["rounds_settled"]) == ("ended", 2)
    assert "not acceptance" in second["ended_as"]
    standing = {each["claim"]: each for each in second["claims"]}
    assert standing[by_key["rebutted"]]["standing"] == "accepted by a reviewer"
    assert standing[by_key["rebutted"]]["items"][0]["state"] == "rebuttal accepted"
    assert (
        standing[by_key["asked"]]["standing"],
        standing[by_key["asked"]]["items"][0]["state"],
    ) == ("accepted by a reviewer", "informed")
    assert standing[by_key["conceded"]]["standing"] == "challenged, and conceded by operator"
    assert standing[by_key["better"]]["standing"] == "accepted by a reviewer"
    assert standing[by_key["stubborn"]]["standing"] == "escalated"
    found = await world.found()
    [question] = [each for each in found["questions"] if each["subject_kind"] == "challenge"]
    assert (
        question["subject"]["claim"] == by_key["stubborn"]
        and question["priority"] == questions.ESCALATED
    )
    with pytest.raises(runs.Refused, match="has no further round"):
        await world.again(review["review"])

    # The Product Owner answers: the question is answered, the item says so, and the
    # claim is still not accepted by any reviewer.
    async with world.database.connection() as connection, connection.transaction():
        of_run = await claims._read(connection, uuid.UUID(world.identity))
        decision = await questions.answer(
            connection, of_run, str(question["question_id"]), kind="answered",
            text="The test is as we mean it.", intended=None, held_to="no decision", by="product-owner",
        )  # fmt: skip
    assert decision is not None
    stubborn = await world.standing(by_key["stubborn"])
    assert (
        stubborn["standing"]
        == "escalated: answered by the Product Owner, not accepted by a reviewer"
    )

    # An informed review carries that decision, and only the right one (I-6-R3.6).
    before = len(world.codex.requests)
    for wrong in (str(uuid.uuid7()), "not-a-decision"):
        with pytest.raises(runs.Refused):
            await world.start(by_key["stubborn"], informed_by=wrong)
    with pytest.raises(
        runs.Refused, match="not the Product Owner's answer to an escalation of claim"
    ):
        await world.start(by_key["rebutted"], informed_by=str(decision["decision_id"]))
    assert (
        len(world.codex.requests) == before and await count(world.database, "ingest_reviews") == 1
    )
    world.codex.results.append(saying(verdict(by_key["stubborn"])))
    informed = await world.start(
        by_key["stubborn"], informed_by=str(decision["decision_id"]), rounds=1
    )
    assert "The Product Owner answered a question about this" in world.codex.requests[-1].briefing
    assert "The test is as we mean it." in world.codex.requests[-1].briefing
    assert informed["informed_by"] == str(decision["decision_id"])
    both = reviews.standing(await world.found())[by_key["stubborn"]]
    assert [each["standing"] for each in both] == [
        "escalated: answered by the Product Owner, not accepted by a reviewer", "accepted by a reviewer",
    ]  # fmt: skip


async def test_who_reviews_and_what_happens_when_codex_cannot(world: World) -> None:
    """I-6.3, I-6-R2.4, I-6-R3.1, failure conditions 3 and 4."""
    route = reviews.routed
    assert route("claude", False, None, None) == ("claude", None)
    assert route("auto", False, None, None) == ("codex", None)
    assert route("claude,codex", False, None, None) == ("codex", None)
    fallen_back = route("auto", False, None, "no approval")
    assert fallen_back[0] == "claude" and "Codex was not available (no approval)" in str(
        fallen_back[1]
    )
    assert route("auto", False, "claude", None) == ("claude", None)
    for mode, installation, with_, unavailable in (
        ("claude,codex", False, None, "no client"), ("auto", True, None, "no client"),
        ("auto", False, "codex", "not logged in"),
    ):  # fmt: skip
        with pytest.raises(reviews.Blocked):
            route(mode, installation, with_, unavailable)
    for mode, installation, with_ in (
        ("claude,codex", False, "claude"),
        ("auto", True, "claude"),
        ("claude", True, None),
    ):
        with pytest.raises(runs.Refused):
            route(mode, installation, with_, None)

    by_key = await world.authored(claim("one", CODE, [1, 1]))
    # The run was made as `auto`. Codex required and absent: blocked, on record, no call.
    before = len(await call_rows(world.database))
    with pytest.raises(reviews.Blocked, match="Nothing was sent"):
        await world.start(
            reviewers=world.reviewers(codex="its client is not installed"),
            installation_requires=True,
        )
    assert len(await call_rows(world.database)) == before and world.claude.requests == []
    [blocked] = reviews.shown(await world.found())
    assert blocked["state"] == "blocked" and "is required, and cannot review" in blocked["ended_as"]
    assert (await world.standing(by_key["one"]))["standing"] == "not reviewed"
    # Optional and absent: Claude, in a session of its own, and the review says so.
    world.claude.results.append(saying(verdict(by_key["one"])))
    by_claude = await world.start(reviewers=world.reviewers(codex="its client is not installed"))
    assert "Codex was not available" in by_claude["note"] and len(world.claude.requests) == 1
    assert by_claude["claims"][0]["by"] == "the same provider (claude), in an independent session"
    # A `claude` run with both available: Claude, and Codex is told nothing.
    assert world.codex.requests == []


async def test_a_claim_is_sent_only_if_what_went_into_it_may_be_given(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-6.2, I-6-R2.1, I-6-R3.2: disclosure follows what an author was given."""
    secret = "zq-uncommitted-words-91"
    (shop / "billing" / "notes.py").write_text(f"# {secret}\nRATE = 1.2\n")
    world = World(database, await a_run(database, shell, shop, "--include-dirty"), means)
    # Claude may be given uncommitted source; Codex may not.
    await world.allow("claude", uncommitted=True)
    await world.allow("codex")
    by_key = await world.authored(
        # Its statement quotes the working file, and it cites only a committed one.
        claim("quoting", CODE, [1, 1], statement=f"The notes say {secret}."),
    )
    person = await claims.propose(
        database,
        json.dumps({"schema": claims.SCHEMA, "run": world.identity,
                    "commit": (await runs.read(database, world.identity))["commit_hash"],  # type: ignore[index]
                    "claims": [{**claim("mine", TEST, [1, 1]),
                                "evidence": [{"path": TEST, "lines": [1, 1], "relationship": "supports",
                                              "rationale": "r", "content": next(
                                                  each["content"] for each in (await runs.read(database, world.identity))["rows"]  # type: ignore[index]
                                                  if each["path"] == TEST)}]}]}).encode(),
        project="shop", by="operator:test",
    )  # fmt: skip
    mine = person["recorded"][0]["claim"]

    nothing = await world.start(by_key["quoting"], mine, with_="codex")
    assert (
        nothing["state"] == "ended"
        and nothing["ended_as"] == "nothing of it could be sent to this reviewer"
    )
    assert world.codex.requests == [] and len(await call_rows(database)) == 1
    reasons = {each["claim"]: each["reason"] for each in nothing["attempts"][0]["not_sent"]}
    assert reasons[by_key["quoting"]].endswith(
        "its author was given more than this reviewer may be"
    )
    assert "was not designated to be sent to this reviewer" in reasons[mine]
    # Claude was the author's own provider, and may be given all of it; a person's claim
    # goes where a command says it may.
    world.claude.results.append(
        saying(
            verdict(by_key["quoting"]),
            verdict(mine, "challenge", "No.", (TEST, 1, 1), investigation="i", resolution="r"),
        )
    )
    sent = await world.start(by_key["quoting"], mine, with_="claude", send_authored=True)
    assert secret in world.claude.requests[-1].briefing and sent["attempts"][0]["claims_sent"] == 2
    # A response is a person's words: without a designation for this reviewer the next
    # round does not carry it.
    item = next(each for each in sent["claims"] if each["claim"] == mine)["items"][0]["item"]
    receipt = await world.respond(
        sent["review"],
        {"item": item, "kind": "rebut", "statement": "It is so.", "evidence": [{"path": TEST, "lines": [1, 1]}]},
        send_to=(),
    )  # fmt: skip
    assert receipt["not_sent_to_anyone"] is True
    held = await world.again(sent["review"])
    assert held["attempts"][-1]["claims_sent"] == 0
    assert (
        "was not designated to be sent to this reviewer"
        in held["attempts"][-1]["not_sent"][0]["reason"]
    )
    assert len(world.claude.requests) == 1


async def test_attempts_a_retry_and_three_that_give_nothing(world: World) -> None:
    """I-6.4, I-6-R2.3, I-6-R3.3: only the attempt that is owed settles its round."""
    by_key = await world.authored(claim("one", CODE, [1, 1]))
    nothing = ProviderResult(Outcome.ERRORED, reason="the provider failed")
    world.codex.results.append(nothing)
    first = await world.start(by_key["one"])
    assert (first["state"], first["rounds_settled"], first["call_state"]) == (
        "open",
        0,
        "gave_nothing",
    )
    assert first["attempts"][0]["owed"] is True
    with pytest.raises(runs.Refused, match="still owed"):
        await world.again(first["review"])
    # Codex was launched and failed. Nothing falls back by itself; the operator may ask Claude.
    world.claude.results.append(saying(verdict(by_key["one"])))
    retried = await world.again(first["review"], retry=True, with_="claude")
    assert [(each["reviewer"], each["owed"], each["settled"]) for each in retried["attempts"]] == [
        ("codex", False, False), ("claude", False, True),
    ]  # fmt: skip
    assert (
        retried["rounds_settled"] == 1
        and retried["claims"][0]["standing"] == "accepted by a reviewer"
    )
    rows = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    assert [each["provider"] for each in rows] == ["codex", "claude"]  # two launches in the account
    with pytest.raises(runs.Refused):
        await world.again(first["review"], retry=True)

    # Three attempts with no usable reply: the round is not reviewed, durably.
    world.codex.results += [nothing, nothing, nothing]
    failing = await world.start(by_key["one"])
    for _ in range(2):
        failing = await world.again(failing["review"], retry=True)
    assert (
        failing["state"] == "ended"
        and failing["ended_as"] == "not reviewed: no usable reply in 3 attempts"
    )
    assert len(failing["attempts"]) == 3 and failing["claims"][0]["standing"] == "not reviewed"
    with pytest.raises(runs.Refused):
        await world.again(failing["review"], retry=True)
    # Where Codex is required, Claude does not take a failed round.
    world.codex.results.append(nothing)
    required = await world.start(by_key["one"], installation_requires=True)
    with pytest.raises(runs.Refused, match="not reviewed by Claude in its place"):
        await world.again(
            required["review"], retry=True, with_="claude", installation_requires=True
        )


async def test_a_paid_reply_is_settled_once_whoever_finishes_it(world: World) -> None:
    """I-6.4: a crash after the reply is stored, then two finishers: one charge, one set
    of verdicts, one receipt; and an unrelated change of the run changes nothing of it."""
    import asyncio

    by_key = await world.authored(claim("one", CODE, [1, 1]), claim("other", TEST, [1, 1]))

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    world.codex.results.append(saying(verdict(by_key["one"])))
    reviewer = world.reviewers()["codex"]
    assert isinstance(reviewer, reviews.Reviewer)
    original = calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    calls.discover = dying  # type: ignore[assignment]
    try:
        with pytest.raises(Killed):
            await world.start(by_key["one"])
    finally:
        calls.discover = original  # type: ignore[assignment]
    [waiting] = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    assert waiting["state"] == "returned"
    # The next ordinary command of the run finds it and applies it, and makes no call.
    resumed = await calls.discover(
        world.database, StandIn(), world.means, project="shop", run=world.identity, again=True
    )
    assert resumed["resumed"] is True and resumed["receipt"]["settled"] is True
    # Something else of the run changes afterwards: a claims revision of its own.
    await world.authored(claim("unrelated", TEST, [1, 1]))
    one, two = await asyncio.gather(
        calls.apply(world.database, waiting["call_id"]),
        calls.apply(world.database, waiting["call_id"]),
    )
    assert (
        one["receipt"]["verdicts"] == two["receipt"]["verdicts"]
        and one["receipt"]["replayed"]
        and two["receipt"]["replayed"]
    )
    assert await count(world.database, "ingest_review_verdicts") == 1
    assert (await world.standing(by_key["one"]))["standing"] == "accepted by a reviewer"
    assert len([each for each in await call_rows(world.database) if each["stage"] == "review"]) == 1


async def test_what_a_round_gives_of_a_large_file_and_where_it_stops(
    world: World, shop: Path, shell: dict[str, str]
) -> None:
    """I-6.1, I-6-R2.2, I-6-R3.5: windows of a large file; a request above 64 KiB that
    reaches the reviewer; and a limit that the manifest agrees with."""
    from tests.ingest_repository import run as git

    big = "".join(f"line {number} of a large file\n" for number in range(1, 6001))
    (shop / "billing" / "big.py").write_text(big)
    git(shop, "add", "-A")
    git(shop, "commit", "-q", "-m", "a large file")
    large = World(world.database, await a_run(world.database, shell, shop), world.means)
    await large.allow("claude", "codex")
    by_key = await large.authored(
        claim("windowed", "billing/big.py", [3000, 3001]), {**claim("whole", None), "status": "supported",
         "evidence": [{"path": "billing/big.py", "relationship": "supports", "rationale": "all of it"}]},
        claim("small", CODE, [1, 1]),
    )  # fmt: skip
    large.codex.results.append(saying())
    review = await large.start()
    told = large.codex.requests[-1].briefing
    assert len(big.encode()) > reviews.WHOLE_FILE
    assert "2980: line 2980 of a large file" in told and "3021: line 3021 of a large file" in told
    assert "2979: line 2979" not in told and "3022: line 3022" not in told
    reasons = {each["claim"]: each["reason"] for each in review["attempts"][0]["not_sent"]}
    assert reasons == {by_key["whole"]: "cites the whole of a file larger than a round gives"}
    # A citation is checked against the lines that were given, and no others.
    manifest = (await large.found())["review_attempts"][-1]["manifest"]
    assert reviews._checked([{"path": "billing/big.py", "lines": [2990, 2990]}], manifest["files"])
    assert not reviews._checked([{"path": "billing/big.py", "lines": [10, 10]}], manifest["files"])
    assert manifest["bytes"] == len(calls.as_written(large.means.definition, told))

    # The limit is on the bytes written, and the manifest says which claims fitted.
    run_record = await runs.read(world.database, large.identity)
    assert run_record is not None
    found = await large.found()
    async with world.database.connection() as connection:
        approval = await approvals.latest(connection, "shop", "codex")
        assert approval is not None
        chosen = [by_key["windowed"], by_key["small"]]
        common: dict[str, Any] = {
            "chosen": chosen, "reviewer": "codex", "approval": approval, "secrets": (), "definition_prompt": "role",
            "send_authored": False, "by": "operator", "review": None, "round_": 1, "decision": None,
        }  # fmt: skip
        made, briefing, whole = await reviews.material(
            connection, run_record, found, claims.shown(found), limit=10**9, **common
        )
        exactly = whole["bytes"]
        _, _, fits = await reviews.material(
            connection, run_record, found, claims.shown(found), limit=exactly, **common
        )
        _, short, one_less = await reviews.material(
            connection, run_record, found, claims.shown(found), limit=exactly - 1, **common
        )
    assert [each["claim"] for each in fits["claims"]] == chosen and fits["not_sent"] == []
    assert [each["claim"] for each in one_less["claims"]] == [by_key["windowed"]]
    assert one_less["not_sent"] == [
        {"claim": by_key["small"], "reason": "is beyond the round's bounds"}
    ]
    assert one_less["bytes"] == len(f"role\n\n---\n\n{short}".encode()) <= exactly - 1
    assert exactly == len(f"role\n\n---\n\n{briefing}".encode())
    # And whoever prepared it, a call sends no request past the limit.
    before = len(await call_rows(world.database))
    codex = large.reviewers()["codex"]
    assert isinstance(codex, reviews.Reviewer)
    with pytest.raises(runs.Refused, match="would be larger than"):
        await calls.discover(
            world.database, large.codex, codex.means, project="shop", run=large.identity,
            prepared=calls.Prepared(made, "x" * (calls.REVIEW_LIMIT + 1)), again=True,
        )  # fmt: skip
    assert len(await call_rows(world.database)) == before


async def test_a_review_by_codex_through_the_command_and_the_real_adapter(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-6.1, AC-05, through `relay ingest review --with codex`: the real Codex adapter,
    and an executable standing in for the client (D-20). A line present only in the
    cited source reaches the client's stdin, and its challenge citing it is recorded."""
    import sys

    from relay.application.boundaries import Boundaries
    from relay.providers import codex as codex_module
    from relay.providers.boundary_suite import Observation, SuiteResult
    from relay.providers.codex_suite import codex_boundary_digest, codex_runtime_for, host_identity
    from relay.runtime import configure, state_directory, stated_policy
    from tests.ingest_repository import make_repository
    from tests.ingest_repository import run as git
    from tests.integration.person import at_a_terminal, with_no_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE

    distinctive = "RATE = 1.2  # zq-only-in-the-cited-source"
    agents = tmp_path / "home" / ".claude" / "agents"
    agents.mkdir(parents=True)
    (agents / "alf-problem-analyzer.md").write_text(
        "---\nname: alf-problem-analyzer\ndescription: Analyses.\n---\nYou review claims.\n"
    )
    shell = {**shell, "HOME": str(tmp_path / "home")}
    root = make_repository(tmp_path).resolve()
    (root / "billing" / "rate.py").write_text(distinctive + "\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "a rate")
    git(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    git(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    identity = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, root).out)["run"]
    found = await runs.read(database, identity)
    assert found is not None
    content = {each["path"]: each["content"] for each in found["rows"]}
    path = "billing/rate.py"
    proposed = await claims.propose(
        database,
        json.dumps({"schema": claims.SCHEMA, "run": identity, "commit": found["commit_hash"],
                    "claims": [{**claim("rate", None), "status": "supported", "statement": "The rate is 1.5.",
                                "evidence": [{"path": path, "lines": [1, 1], "content": content[path],
                                              "relationship": "supports", "rationale": "r"}]}]}).encode(),
        project="shop", by="operator:test",
    )  # fmt: skip
    of_rate = proposed["recorded"][0]["claim"]

    # Codex cannot be had yet: asked for, it is refused, and nothing is done in its place.
    blocked = with_no_terminal(
        ["ingest", "review", "--with", "codex", "--send-authored", "--json"], shell, root
    )
    assert blocked.code == 3 and "cannot review" in json.loads(blocked.out)["message"]
    listed = json.loads(with_no_terminal(["ingest", "reviews", "--json"], shell, root).out)[
        "reviews"
    ]
    assert [each["state"] for each in listed] == ["blocked"] and await count(
        database, "ingest_calls"
    ) == 0

    # The client, standing in; its statement of policy and its pass on this host; and
    # the Product Owner's approval of the project's source for it.
    home = tmp_path / "codex"
    home.mkdir()
    cli = home / "codex"
    fixtures = Path(__file__).parent.parent / "fixtures" / "codex" / "acting_codex.py"
    cli.write_text(f'#!/bin/sh\nCODEX_STANDIN="{home}" exec "{sys.executable}" "{fixtures}" "$@"\n')
    cli.chmod(0o755)
    (home / "script.json").write_text(json.dumps([{
        "when": "CLAIM", "reply": {"verdicts": [verdict(
            of_rate, "challenge", "The line says 1.2.", (path, 1, 1),
            investigation="Read the rate.", resolution="State the rate the line has.")]},
    }]))  # fmt: skip
    await configure(database, codex_cli=str(cli))
    host = host_identity(state_directory(shell))  # where the command keeps its own
    statement = "no managed policy applies to this host"
    # The installation's own statement first: the host's is kept beside it.
    assert at_a_terminal(["policy", "state", statement], [PASSPHRASE], shell, root).code == 0
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE installation SET policy = coalesce(policy, '{}'::jsonb) || jsonb_build_object("
            "'hosts', coalesce(policy->'hosts', '{}'::jsonb) || jsonb_build_object(%s::text, "
            "jsonb_build_object('statement', %s::text)))",
            (host, statement),
        )
    adapter = codex_module.CodexAdapter(
        str(cli),
        environment={
            name: value for name, value in shell.items() if name in codex_module._NEEDED_TO_START
        },
    )
    runtime = codex_runtime_for(adapter, host, statement, "gpt-6.2-astra", "")
    await Boundaries(database).record(
        SuiteResult(
            "counterpart",
            codex_boundary_digest(runtime),
            dict(runtime),
            (Observation("held", True, ""),),
            None,
        )
    )
    assert at_a_terminal(["ingest", "allow", "codex"], [PASSPHRASE], shell, root).code == 0
    async with database.connection() as connection, connection.transaction():
        await approvals.set_limit(connection, "shop", identity, "5", "keep", "product-owner")

    async with database.connection() as connection:
        assert await stated_policy(connection, host) == statement, await (
            await connection.execute("SELECT policy FROM installation")
        ).fetchone()
    # Without the designation, a person's claim goes nowhere. Asked as the blocked review
    # was, it would be that review: `--again` makes another (I-10-B2.7).
    held = with_no_terminal(
        ["ingest", "review", "--with", "codex", "--json", "--again"], shell, root
    )
    assert json.loads(held.out).get("ended_as") == "nothing of it could be sent to this reviewer", (
        held.out
    )
    assert not (home / "launched.jsonl").exists()
    ran = with_no_terminal(
        ["ingest", "review", "--with", "codex", "--send-authored", "--again"], shell, root
    )
    assert ran.code == 0, ran.printed
    [launched] = [json.loads(each) for each in (home / "launched.jsonl").read_text().splitlines()]
    assert f"1: {distinctive}" in launched["told"] and "You review claims." in launched["told"]
    assert "The rate is 1.5." in launched["told"] and "operator:test" not in launched["told"]
    assert f"claim {of_rate}: challenged, by another provider (codex)" in ran.printed
    assert f'cited against it: "{path}" lines 1-1' in ran.printed
    review = json.loads(with_no_terminal(["ingest", "reviews", "--json"], shell, root).out)[
        "reviews"
    ][-1]
    [item] = review["claims"][0]["items"]
    assert item["counterevidence"] == [{"path": path, "lines": [1, 1], "version": content[path]}]
    [row] = await call_rows(database)
    assert (row["provider"], row["stage"], row["state"]) == ("codex", "review", "applied")
    assert row["launched_at"] is not None and row["provider_cost_usd"] is None  # no price (D-22)

    # The author's side, designated for Codex; and an escalation by the operator.
    response = tmp_path / "response.json"
    response.write_text(json.dumps({"schema": "relay.ingest.response/1", "review": review["review"],
                                    "responses": [{"item": item["item"], "kind": "concede"}]}))  # fmt: skip
    said = with_no_terminal(
        ["ingest", "review", "respond", review["review"], str(response), "--send-to", "codex"],
        shell,
        root,
    )
    assert (
        said.code == 0
        and "May be sent to: codex." in said.printed
        and "conceded by operator" in said.printed
    )
    assert with_no_terminal(["ingest", "review", "round", review["review"]], shell, root).code == 2
    ended = with_no_terminal(
        ["ingest", "review", "escalate", review["review"], "--json"], shell, root
    )
    assert ended.code == 0 and "not acceptance" in json.loads(ended.out)["ended_as"]
    assert with_no_terminal(["ingest", "review", "nonsense"], shell, root).code == 2
    assert (
        "## Reviews" in (root / ".relay" / "ingest" / "runs" / identity / "claims.md").read_text()
    )


async def test_a_reply_for_a_round_that_is_no_longer_owed_settles_nothing(world: World) -> None:
    """I-6.4, I-6-R2.3: the reply stays on record, charged, and settles nothing."""
    by_key = await world.authored(claim("one", CODE, [1, 1]))

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    world.codex.results.append(saying(verdict(by_key["one"])))
    original = calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    calls.discover = dying  # type: ignore[assignment]
    try:
        with pytest.raises(Killed):
            await world.start(by_key["one"])
    finally:
        calls.discover = original  # type: ignore[assignment]
    [waiting] = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    [review] = reviews.shown(await world.found())
    # Meanwhile the operator ends the review: its round is owed by nobody now.
    run_record = await runs.read(world.database, world.identity)
    assert run_record is not None
    async with world.database.connection() as connection, connection.transaction():
        row = await (await connection.execute("SELECT * FROM ingest_reviews")).fetchone()
        assert row is not None
        await reviews.escalate(connection, run_record, dict(row))
    late = await calls.apply(world.database, waiting["call_id"])
    assert late["state"] == "applied" and late["receipt"]["settled"] is False
    assert "settles nothing" in late["receipt"]["why"]
    assert await count(world.database, "ingest_review_verdicts") == 0
    assert (await world.standing(by_key["one"]))["standing"] == "not reviewed"
    [kept] = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    assert (
        kept["state"] == "applied"
        and kept["provider_cost_usd"] is not None
        and review["rounds_settled"] == 0
    )


async def test_a_launch_is_on_the_account_even_where_writing_it_down_failed(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-6-R3.4: through ingestion and the real Codex adapter, with an executable
    standing in for the client. The callback fails; the client is ended; the account
    says a launch occurred; there is one call."""
    from relay.ingest import package
    from tests.integration.test_codex_adapter import Codex

    by_key = await world.authored(claim("one", CODE, [1, 1]))
    home = tmp_path / "codex-home"
    home.mkdir()
    standing_in = Codex(home)
    standing_in.script(
        {"when": "CLAIM", "reply": {"verdicts": [verdict(by_key["one"])]}, "linger": 30}
    )

    def cannot(self: Any, text: str) -> None:
        raise OSError("the note could not be written")

    monkeypatch.setattr(package.Written, "note", cannot)
    reviewers = world.reviewers()
    codex = reviewers["codex"]
    assert isinstance(codex, reviews.Reviewer)
    reviewers["codex"] = reviews.Reviewer(standing_in.adapter, codex.means)
    made = await world.start(by_key["one"], reviewers=reviewers)
    assert made["call_state"] == "uncertain" and made["rounds_settled"] == 0
    [row] = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    assert row["state"] == "uncertain" and row["launched_at"] is not None
    # The client was ended at once: it may not even have read what it was told.
    assert not (home / "launched.jsonl").exists() or len(standing_in.launched()) == 1


async def test_what_the_first_review_of_the_built_slice_found(
    world: World, shop: Path, shell: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-6-B1.1 to I-6-B1.10 and I-6-B1.12, each by the entry point it was found through."""
    from relay.runtime import configure

    secret = "zq-a-known-secret-value-5512"
    world.means = replace(world.means, secrets=(secret,))
    database = world.database
    by_key = await world.authored(
        claim("one", CODE, [1, 1]), claim("two", TEST, [1, 1]), claim("three", CODE, [2, 2]),
        claim("unrelated", TEST, [1, 1]),
    )  # fmt: skip
    challenge = {"investigation": f"Look, {secret}.", "resolution": "Say."}

    # B1.7: a line is what a newline ends, here as where a claim's citation is checked.
    text, spans = reviews._numbered("first still first\nsecond\n".encode(), None)
    assert spans == [[1, 2]] and text.startswith("1: first still first\n2: second")
    assert claims.lines_of("first still first\nsecond\n".encode()) == 2

    # B1.1: a request prepared under one approval is not admitted under another.
    codex = world.reviewers()["codex"]
    assert isinstance(codex, reviews.Reviewer)
    run_record = await runs.read(database, world.identity)
    assert run_record is not None
    found = await world.found()
    async with database.connection() as connection:
        approval = await approvals.latest(connection, "shop", "codex")
        assert approval is not None
        made, briefing, _ = await reviews.material(
            connection, run_record, found, claims.shown(found), chosen=[by_key["one"]], reviewer="codex",
            approval=approval, secrets=(), definition_prompt="role", limit=10**6, send_authored=False,
            by="operator", review=None, round_=1, decision=None,
        )  # fmt: skip
    await world.allow("codex")  # another revision of the approval
    before = len(await call_rows(database))
    with pytest.raises(calls.NeedsDecision, match="changed while the request was prepared"):
        await calls.discover(
            database, world.codex, codex.means, project="shop", run=world.identity,
            prepared=calls.Prepared(made, briefing, approval["revision"]), again=True,
        )  # fmt: skip
    # And a requirement made since the reviewer was chosen is found at admission.
    await configure(database, counterpart={"ingest": "required"})
    with pytest.raises(runs.Refused, match="a counterpart of another provider is required now"):
        await world.start(by_key["one"], with_="claude")
    await configure(database, counterpart={"ingest": "optional"})
    assert (
        len(await call_rows(database)) == before
        and world.claude.requests == []
        and world.codex.requests == []
    )
    assert reviews.shown(await world.found()) == []  # refused before admission: no review of it

    # B1.12: a blocked review is part of what readers see, and is versioned as it is made.
    with pytest.raises(reviews.Blocked):
        await world.start(
            by_key["one"], with_="codex", reviewers=world.reviewers(codex="no client")
        )
    found = await world.found()
    assert found["revisions"][-1]["cause"] == "review"
    assert found["revisions"][-1]["digest"] == hashlib.sha256(claims.render(found)).hexdigest()

    # B1.3, B1.4: everything put to a later round is redacted, with the evidence of both
    # sides; and a response's citations are checked against the pinned bytes.
    world.codex.results.append(saying(
        verdict(by_key["one"], "challenge", f"It says {secret}.", (CODE, 1, 1), **challenge),
        verdict(by_key["two"]), verdict(by_key["three"], "request_information", "What is the rate?"),
    ))  # fmt: skip
    review = await world.start(by_key["one"], by_key["two"], by_key["three"], rounds=3)
    items = {each["claim"]: each["items"][0]["item"] for each in review["claims"] if each["items"]}
    refused = await world.respond(
        review["review"],
        {"item": items[by_key["one"]], "kind": "rebut", "statement": "No evidence."},
        {"item": items[by_key["three"]], "kind": "inform", "statement": "x", "evidence": [{"path": CODE, "lines": [1, 99]}]},
    )  # fmt: skip
    assert "cites the lines it rests on" in refused["responses"][0]["refused"]
    assert "lines of billing/vat.py that are not there" in refused["responses"][1]["refused"]
    not_a_successor = await world.respond(
        review["review"],
        {"item": items[by_key["one"]], "kind": "concede", "successor": by_key["unrelated"]},
    )
    assert "proposes to supersede the conceded one" in not_a_successor["responses"][0]["refused"]
    await world.respond(
        review["review"],
        {"item": items[by_key["one"]], "kind": "rebut", "statement": f"The test shows it, {secret}.",
         "evidence": [{"path": TEST, "lines": [1, 1]}]},
    )  # fmt: skip

    # B1.5: the review is ended while its next round is being prepared: no call is drawn.
    original = calls.discover

    async def ended_meanwhile(*given: Any, **more: Any) -> Any:
        async with database.connection() as connection, connection.transaction():
            await connection.execute(
                "UPDATE ingest_reviews SET state = 'ended' WHERE review_id::text = %s",
                (review["review"],),
            )
        return await original(*given, **more)

    drawn = len(await call_rows(database))
    monkeypatch.setattr(calls, "discover", ended_meanwhile)
    with pytest.raises(runs.Refused, match="no longer open"):
        await world.again(review["review"])
    monkeypatch.undo()
    assert len(await call_rows(database)) == drawn and len(world.codex.requests) == 1
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_reviews SET state = 'open' WHERE review_id::text = %s",
            (review["review"],),
        )
        assert await (
            await connection.execute("SELECT count(*) AS n FROM ingest_review_attempts WHERE owed")
        ).fetchone() == {"n": 0}

    # B1.6: the reply to round 2 is recorded and not yet applied when the response is
    # replaced. The acceptance was of the response the reviewer saw: it closes nothing now.
    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    world.codex.results.append(saying(verdict(by_key["one"])))
    monkeypatch.setattr(calls, "discover", dying)
    with pytest.raises(Killed):
        await world.again(review["review"])
    monkeypatch.undo()
    told = world.codex.requests[-1].briefing
    assert secret not in told and "[redacted" in told
    assert (
        f'cited against it: "{CODE}" lines 1-1' in told
        and "what it asked to be looked into: Look," in told
    )
    assert f'cited in the response: "{TEST}" lines 1-1' in told and f'FILE "{TEST}"' in told
    await world.respond(
        review["review"],
        {"item": items[by_key["one"]], "kind": "rebut", "statement": "A better answer.",
         "evidence": [{"path": TEST, "lines": [1, 1]}]},
        send_to=("codex", "claude"),
    )  # fmt: skip
    [waiting] = [each for each in await call_rows(database) if each["state"] == "returned"]
    applied = await calls.apply(database, waiting["call_id"])
    assert applied["receipt"]["verdicts"][0]["verdict"] == "accept"
    one = await world.standing(by_key["one"])
    assert (
        one["items"][0]["state"] == "responded"
        and one["items"][0]["response"]["statement"] == "A better answer."
    )
    assert one["standing"] == "challenged"

    # B1.12: by whom is the reviewer whose verdict of that claim it is.
    world.claude.results.append(saying(verdict(by_key["one"], "maintain", "Still.")))
    third = await world.again(review["review"], with_="claude")
    by = {each["claim"]: each["by"] for each in third["claims"]}
    assert by[by_key["two"]] == "another provider (codex)"
    assert by[by_key["one"]] == "the same provider (claude), in an independent session"
    # It was the third round of three: what is open is escalated.
    assert (
        third["state"] == "ended"
        and {each["claim"]: each["standing"] for each in third["claims"]}[by_key["one"]]
        == "escalated"
    )

    # B1.10: an answer corrected to unknown leaves the escalation escalated, in both views.
    question = next(
        each
        for each in (await world.found())["questions"]
        if each["subject"].get("claim") == by_key["one"]
    )

    async def decide(held_to: str, **more: Any) -> None:
        async with database.connection() as connection, connection.transaction():
            of_run = await claims._read(connection, uuid.UUID(world.identity))
            assert await questions.answer(
                connection, of_run, str(question["question_id"]), held_to=held_to, by="product-owner",
                **{"kind": "answered", "text": None, "intended": None, **more},
            ) is not None  # fmt: skip

    await decide("no decision", text="It is as meant.")
    assert (await world.standing(by_key["one"]))["standing"].startswith(
        "escalated: answered by the Product Owner"
    )
    await decide("decision revision 1", kind="unknown")
    assert (await world.standing(by_key["one"]))["standing"] == "escalated"
    assert "(escalated)" in claims.render(await world.found()).decode()

    # B1.9: the run that is named governs a round, as it does everything else.
    other = await a_run(database, shell, shop)
    with pytest.raises(runs.Refused, match="and not of run"):
        await world.again(review["review"], retry=True, run=other)


async def test_a_designation_is_of_text_for_one_provider(world: World) -> None:
    """I-6-B1.2, I-6-B1.3: a person's claim designated for Codex does not reach Claude on
    a retry, and a reviewer's words about designated text do not reach another."""
    found = await runs.read(world.database, world.identity)
    assert found is not None
    content = next(each["content"] for each in found["rows"] if each["path"] == TEST)
    person = await claims.propose(
        world.database,
        json.dumps({"schema": claims.SCHEMA, "run": world.identity, "commit": found["commit_hash"],
                    "claims": [{**claim("mine", None), "status": "supported", "statement": "zq-a-person-wrote-this",
                                "evidence": [{"path": TEST, "lines": [1, 1], "content": content,
                                              "relationship": "supports", "rationale": "r"}]}]}).encode(),
        project="shop", by="operator:test",
    )  # fmt: skip
    mine = person["recorded"][0]["claim"]
    world.codex.results.append(ProviderResult(Outcome.ERRORED, reason="failed"))
    first = await world.start(mine, send_authored=True, rounds=3)
    assert "zq-a-person-wrote-this" in world.codex.requests[-1].briefing
    # Tried again by Claude: the designation was for Codex.
    held = await world.again(first["review"], retry=True, with_="claude")
    assert world.claude.requests == [] and held["attempts"][-1]["claims_sent"] == 0
    assert (
        "was not designated to be sent to this reviewer"
        in held["attempts"][-1]["not_sent"][0]["reason"]
    )
    # By Codex again, it stands; and Codex challenges it.
    world.codex.results.append(
        saying(
            verdict(
                mine,
                "challenge",
                "It quotes zq-a-person-wrote-this.",
                (TEST, 1, 1),
                investigation="i",
                resolution="r",
            )
        )
    )
    again = await world.again(first["review"], retry=True)
    item = again["claims"][0]["items"][0]["item"]
    await world.respond(
        first["review"], {"item": item, "kind": "rebut", "statement": "s", "evidence": [{"path": TEST, "lines": [1, 1]}]},
        send_to=("codex", "claude"),
    )  # fmt: skip
    # Codex's words were of text designated for Codex alone: they do not go to Claude,
    # whoever the response was designated for.
    switched = await world.again(first["review"], with_="claude", send_authored=True)
    assert world.claude.requests == []
    assert (
        "of text that was designated for that reviewer alone"
        in switched["attempts"][-1]["not_sent"][0]["reason"]
    )


async def test_a_claim_that_does_not_fit_leaves_the_round_as_it_was(
    world: World, shop: Path, shell: dict[str, str]
) -> None:
    """I-6-B1.8: the windows of a claim that was left out are not in the request."""
    from tests.ingest_repository import run as git

    (shop / "billing" / "big.py").write_text(
        "".join(f"line {number} of a large file\n" for number in range(1, 6001))
    )
    git(shop, "add", "-A")
    git(shop, "commit", "-q", "-m", "a large file")
    large = World(world.database, await a_run(world.database, shell, shop), world.means)
    await large.allow("claude", "codex")
    by_key = await large.authored(
        claim("near", "billing/big.py", [100, 100]), claim("far", "billing/big.py", [800, 800])
    )
    run_record = await runs.read(world.database, large.identity)
    assert run_record is not None
    found = await large.found()
    async with world.database.connection() as connection:
        approval = await approvals.latest(connection, "shop", "codex")
        assert approval is not None
        common: dict[str, Any] = {
            "chosen": [by_key["near"], by_key["far"]], "reviewer": "codex", "approval": approval, "secrets": (),
            "definition_prompt": "role", "send_authored": False, "by": "operator", "review": None, "round_": 1,
            "decision": None,
        }  # fmt: skip
        _, _, both = await reviews.material(
            connection, run_record, found, claims.shown(found), limit=10**6, **common
        )
        _, one_only, alone = await reviews.material(
            connection, run_record, found, claims.shown(found), limit=both["bytes"] - 1, **common
        )
    assert [each["claim"] for each in alone["claims"]] == [by_key["near"]]
    assert (
        alone["files"]["billing/big.py"]["lines"] == [[80, 120]] and "800: line 800" not in one_only
    )
    assert alone["bytes"] < both["bytes"] - 1 and alone["bytes"] == len(
        f"role\n\n---\n\n{one_only}".encode()
    )


async def test_what_the_second_review_of_the_built_slice_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """I-6-B2.1 to I-6-B2.8, each by the entry point it was found through."""
    working = "zq-words-of-a-working-file-33"
    (shop / "billing" / "notes.py").write_text(f"# {working}\nRATE = 1.2\n")
    world = World(database, await a_run(database, shell, shop, "--include-dirty"), means)
    await world.allow("claude", "codex", uncommitted=True)
    by_key = await world.authored(
        claim("committed", CODE, [1, 1]), claim("of-working", "billing/notes.py", [1, 1]),
        claim("asked", TEST, [1, 1]),
    )  # fmt: skip
    # Codex is given both, and quotes the working file while challenging the other.
    world.codex.results.append(saying(
        verdict(by_key["committed"], "challenge", f"The notes say {working}.", (CODE, 1, 1),
                investigation="i", resolution="r"),
        verdict(by_key["of-working"]), verdict(by_key["asked"], "request_information", "What does it assert?"),
    ))  # fmt: skip
    review = await world.start(by_key["committed"], by_key["of-working"], by_key["asked"], rounds=3)
    items = {each["claim"]: each["items"][0]["item"] for each in review["claims"] if each["items"]}

    # B2.8: malformed evidence is that response's refusal, beside a valid sibling.
    receipt = await world.respond(
        review["review"],
        {"item": items[by_key["committed"]], "kind": "rebut", "statement": "s", "evidence": [{"path": [CODE], "lines": [1, 1]}]},
        {"item": items[by_key["asked"]], "kind": "inform", "statement": "It asserts nothing.",
         "evidence": [{"path": TEST, "lines": [1, 1]}]},
    )  # fmt: skip
    assert (
        'a citation is {"path": text' in receipt["responses"][0]["refused"]
        and receipt["responses"][1]["kind"] == "inform"
    )
    for bad in ([{"path": CODE, "lines": [True, True]}], []):
        again = await world.respond(
            review["review"],
            {
                "item": items[by_key["committed"]],
                "kind": "rebut",
                "statement": "s",
                "evidence": bad,
            },
        )
        assert again["responses"][0].get("refused"), bad
    # Information cites the lines it rests on, as a rebuttal does.
    bare = await world.respond(
        review["review"],
        {"item": items[by_key["asked"]], "kind": "inform", "statement": "Trust me."},
    )
    assert "cites the lines it rests on" in bare["responses"][0]["refused"]
    await world.respond(
        review["review"],
        {"item": items[by_key["committed"]], "kind": "rebut", "statement": "It is so.", "evidence": [{"path": CODE, "lines": [1, 1]}]},
    )  # fmt: skip

    # B2.3: asked of Claude, the round can send nothing (the responses were designated
    # for Codex). That takes a number, and the next valid attempt takes the next.
    held = await world.again(review["review"], with_="claude")
    assert held["attempts"][-1]["claims_sent"] == 0 and world.claude.requests == []

    # B2.1: the approval narrows. Codex itself is no longer sent its earlier words,
    # which were of an attempt that held the working file.
    await world.allow("codex")
    narrowed = await world.again(review["review"])
    assert len(world.codex.requests) == 1
    reasons = {each["claim"]: each["reason"] for each in narrowed["attempts"][-1]["not_sent"]}
    assert "this reviewer may" in reasons[by_key["committed"]]
    assert [(each["round"], each["number"]) for each in narrowed["attempts"]] == [
        (1, 1),
        (2, 1),
        (2, 2),
    ]
    # Widened again, round two goes; and a challenge on reading the answer to a request
    # is a challenge of its own, with its counterevidence (B2.5).
    await world.allow("codex", uncommitted=True)
    world.codex.results.append(saying(
        verdict(by_key["committed"]),
        verdict(by_key["asked"], "challenge", "Then the claim is wrong.", (TEST, 1, 1), investigation="i", resolution="r"),
    ))  # fmt: skip
    second = await world.again(review["review"])
    assert second["attempts"][-1]["number"] == 3 and second["rounds_settled"] == 2
    asked = next(each for each in second["claims"] if each["claim"] == by_key["asked"])
    assert asked["standing"] == "challenged"
    assert sorted((each["kind"], each["state"]) for each in asked["items"]) == [
        ("challenge", "open"),
        ("request", "informed"),
    ]
    raised = next(each for each in asked["items"] if each["kind"] == "challenge")
    assert raised["counterevidence"] == [
        {"path": TEST, "lines": [1, 1], "version": raised["counterevidence"][0]["version"]}
    ]

    # B2.7: a reply paid for under a manifest of the build before, which listed items by
    # identity alone, is settled: its verdict kept, and no response credited with it.
    await world.respond(
        review["review"],
        {"item": raised["item"], "kind": "rebut", "statement": "No.", "evidence": [{"path": TEST, "lines": [1, 1]}]},
    )  # fmt: skip

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    original = calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    world.codex.results.append(saying(verdict(by_key["asked"])))
    monkeypatch.setattr(calls, "discover", dying)
    with pytest.raises(Killed):
        await world.again(review["review"])
    monkeypatch.undo()
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_review_attempts SET manifest = jsonb_set(manifest, '{claims,0,items}', %s) WHERE owed",
            (json.dumps([raised["item"]]),),
        )
    [waiting] = [each for each in await call_rows(database) if each["state"] == "returned"]
    applied = await calls.apply(database, waiting["call_id"])
    assert (
        applied["state"] == "applied" and applied["receipt"]["verdicts"][0]["verdict"] == "accept"
    )
    kept = next(
        each
        for each in (await world.standing(by_key["asked"]))["items"]
        if each["item"] == raised["item"]
    )
    assert kept["state"] == "escalated"  # the third round of three: not closed by that acceptance


async def test_a_round_that_fails_three_times_ends_whoever_finds_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-6-B2.4: the caller is lost after the third call and before the review is ended."""
    by_key = await world.authored(claim("one", CODE, [1, 1]))
    nothing = ProviderResult(Outcome.ERRORED, reason="failed")
    world.codex.results += [nothing, nothing, nothing]
    review = await world.start(by_key["one"])
    await world.again(review["review"], retry=True)

    class Killed(BaseException):
        pass

    async def lost(*given: Any, **more: Any) -> Any:
        raise Killed

    monkeypatch.setattr(reviews, "exhausted", lost)
    with pytest.raises(Killed):
        await world.again(review["review"], retry=True)
    monkeypatch.undo()
    [still] = reviews.shown(await world.found())
    assert still["state"] == "open" and len(still["attempts"]) == 3
    # Whatever command comes next puts it right: here, recovery of the run.
    done = await calls.recover(
        world.database, "shop", world.means.packages, uuid.UUID(world.identity)
    )
    # And it says which run's readers now see something else, to be published (I-6-B3.8).
    assert done["reviews_ended_in"] == [world.identity]
    [ended] = reviews.shown(await world.found())
    assert (
        ended["state"] == "ended"
        and ended["ended_as"] == "not reviewed: no usable reply in 3 attempts"
    )
    assert len([each for each in await call_rows(world.database) if each["stage"] == "review"]) == 3
    assert await reviews.recovered(world.database, "shop") == []


async def test_redaction_is_of_the_words_as_written_and_the_manifest_has_what_was_sent(
    world: World,
) -> None:
    """I-6-B2.2: a known value with two spaces in it; in the request and in the manifest."""
    secret = "zq-two  words-of-a-secret-8841"
    world.means = replace(world.means, secrets=(secret,))
    by_key = await world.authored(claim("one", CODE, [1, 1]))
    world.codex.results.append(
        saying(
            verdict(
                by_key["one"], "challenge", "No.", (CODE, 1, 1), investigation="i", resolution="r"
            )
        )
    )
    first = await world.start(by_key["one"], rounds=1)
    question = next(each for each in (await world.found())["questions"])
    async with world.database.connection() as connection, connection.transaction():
        of_run = await claims._read(connection, uuid.UUID(world.identity))
        decision = await questions.answer(
            connection, of_run, str(question["question_id"]), kind="answered",
            text=f"It is as meant: {secret}, and so on.", intended=None, held_to="no decision", by="product-owner",
        )  # fmt: skip
    assert decision is not None and first["state"] == "ended"
    world.codex.results.append(saying(verdict(by_key["one"])))
    await world.start(by_key["one"], informed_by=str(decision["decision_id"]), rounds=1)
    told = world.codex.requests[-1].briefing
    assert (
        "zq-two" not in told
        and "words-of-a-secret" not in told
        and "It is as meant: [redacted" in told
    )
    manifest = (await world.found())["review_attempts"][-1]["manifest"]
    assert (
        manifest["decision"]["decision"] == str(decision["decision_id"])
        and manifest["decision"]["revision"] == 1
    )
    assert "zq-two" not in json.dumps(manifest) and "[redacted" in manifest["decision"]["text"]


async def test_an_earlier_rounds_words_are_held_to_the_approval_as_it_is_now(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means
) -> None:
    """I-6-B2.1: the same provider, a later round, and an approval that has narrowed. Its
    own earlier words were of an attempt that held a working file."""
    working = "zq-words-of-a-working-file-77"
    (shop / "billing" / "notes.py").write_text(f"# {working}\nRATE = 1.2\n")
    world = World(database, await a_run(database, shell, shop, "--include-dirty"), means)
    await world.allow("claude", "codex", uncommitted=True)
    by_key = await world.authored(claim("of-working", "billing/notes.py", [1, 1]))
    found = await runs.read(database, world.identity)
    assert found is not None
    content = next(each["content"] for each in found["rows"] if each["path"] == CODE)
    person = await claims.propose(
        database,
        json.dumps({"schema": claims.SCHEMA, "run": world.identity, "commit": found["commit_hash"],
                    "claims": [{**claim("mine", None), "status": "supported",
                                "evidence": [{"path": CODE, "lines": [1, 1], "content": content,
                                              "relationship": "supports", "rationale": "r"}]}]}).encode(),
        project="shop", by="operator:test",
    )  # fmt: skip
    mine = person["recorded"][0]["claim"]
    world.codex.results.append(saying(
        verdict(mine, "challenge", f"The notes say {working}.", (CODE, 1, 1), investigation="i", resolution="r"),
        verdict(by_key["of-working"]),
    ))  # fmt: skip
    review = await world.start(mine, by_key["of-working"], send_authored=True, rounds=3)
    item = next(each for each in review["claims"] if each["claim"] == mine)["items"][0]["item"]
    await world.respond(
        review["review"],
        {
            "item": item,
            "kind": "rebut",
            "statement": "s",
            "evidence": [{"path": CODE, "lines": [1, 1]}],
        },
    )
    await world.allow("codex")  # committed source only, from now
    narrowed = await world.again(review["review"], send_authored=True)
    assert len(world.codex.requests) == 1
    [why] = narrowed["attempts"][-1]["not_sent"]
    assert (
        why["claim"] == mine and "of evidence this reviewer may not be given now" in why["reason"]
    )


async def test_what_the_last_review_of_the_built_slice_found(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: calls.Means,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """I-6-B3.1 to I-6-B3.5, I-6-B3.7 and I-6-B3.9."""
    secret = "zq-two  words-kept-apart-6620"
    working = "zq-words-of-a-working-file-55"
    (shop / "billing" / "notes.py").write_text(f"# {working}\nRATE = 1.2\n")
    world = World(
        database,
        await a_run(database, shell, shop, "--include-dirty"),
        replace(means, secrets=(secret,)),
    )
    await world.allow("claude", "codex", uncommitted=True)
    by_key = await world.authored(claim("of-working", "billing/notes.py", [1, 1]))
    found = await runs.read(database, world.identity)
    assert found is not None
    content = {each["path"]: each["content"] for each in found["rows"]}

    async def person(key: str, path: str) -> str:
        made = await claims.propose(
            database,
            json.dumps({"schema": claims.SCHEMA, "run": world.identity, "commit": found["commit_hash"],
                        "claims": [{**claim(key, None), "status": "supported",
                                    "evidence": [{"path": path, "lines": [1, 1], "content": content[path],
                                                  "relationship": "supports", "rationale": "r"}]}]}).encode(),
            project="shop", by="operator:test",
        )  # fmt: skip
        return str(made["recorded"][0]["claim"])

    mine, other = await person("mine", CODE), await person("other", TEST)

    # B3.7: the caller is lost before its first attempt is admitted: there is no review.
    class Killed(BaseException):
        pass

    async def lost(*given: Any, **more: Any) -> Any:
        raise Killed

    original = calls.discover
    monkeypatch.setattr(calls, "discover", lost)
    with pytest.raises(Killed):
        await world.start(mine, send_authored=True)
    monkeypatch.undo()
    assert await count(database, "ingest_reviews") == 0

    # Round one, by Codex: it is shown the working file's claim too, and asks about the
    # others, quoting what it saw and a known value.
    world.codex.results.append(saying(
        verdict(mine, "request_information", f"The notes say {working}. And {secret}?"),
        verdict(other, "request_information", "What does the test assert?"),
        verdict(by_key["of-working"]),
    ))  # fmt: skip
    review = await world.start(mine, other, by_key["of-working"], send_authored=True, rounds=3)
    items = {each["claim"]: each["items"][0]["item"] for each in review["claims"] if each["items"]}

    # B3.9: a response is judged whole, or not at all.
    with pytest.raises(runs.Refused, match="at most"):
        run_record = await runs.read(database, world.identity)
        assert run_record is not None
        async with database.connection() as connection, connection.transaction():
            row = await (await connection.execute("SELECT * FROM ingest_reviews")).fetchone()
            assert row is not None
            await reviews.respond(
                connection,
                run_record,
                dict(row),
                b"{}" + b" " * reviews.LARGEST_RESPONSE,
                "operator",
                [],
            )
    assert await count(database, "ingest_review_responses") == 0

    cites = {"evidence": [{"path": CODE, "lines": [1, 1]}]}
    await world.respond(
        review["review"],
        {"item": items[mine], "kind": "inform", "statement": f"For Codex alone: {secret}.", **cites},
        {"item": items[other], "kind": "inform", "statement": "It asserts nothing.", "evidence": [{"path": TEST, "lines": [1, 1]}]},
    )  # fmt: skip

    # B3.4: two commands prepare round two; one settles it; the other spends no call.
    async def settled_meanwhile(*given: Any, **more: Any) -> Any:
        monkeypatch.undo()
        world.codex.results.append(saying(
            verdict(mine, "challenge", "Then it is wrong.", (CODE, 1, 1), investigation="i", resolution="r"),
            # B3.5: a challenge that cites nothing it was given, and a request maintained.
            verdict(other, "challenge", "No.", (CODE, 999, 999), investigation="i", resolution="r"),
        ))  # fmt: skip
        await world.again(review["review"], send_authored=True)
        return await original(*given, **more)

    monkeypatch.setattr(calls, "discover", settled_meanwhile)
    with pytest.raises(runs.Refused, match="was settled meanwhile"):
        await world.again(review["review"], send_authored=True)
    told = world.codex.requests[-1].briefing
    # B3.3: the reviewer's own words and the response were kept as written, so the known
    # value in each is matched: neither of its words is in round two.
    assert "zq-two" not in told and "words-kept-apart" not in told and told.count("[redacted") >= 2
    reviewing = [each for each in await call_rows(database) if each["stage"] == "review"]
    assert len(reviewing) == 2 and len(world.codex.requests) == 2
    second = reviews.shown(await world.found())[0]
    assert second["rounds_settled"] == 2
    standing = {each["claim"]: each for each in second["claims"]}
    # The refused challenge closed nothing: the request is as it was.
    assert standing[other]["standing"] == "information requested"
    refused = [
        each for each in (await world.found())["review_verdicts"] if str(each["claim_id"]) == other
    ]
    assert refused[-1]["outcome"].startswith("refused: a challenge cites")
    assert [(each["kind"], each["state"]) for each in standing[other]["items"]] == [
        ("request", "responded")
    ]
    raised = next(each for each in standing[mine]["items"] if each["kind"] == "challenge")
    assert sorted((each["kind"], each["state"]) for each in standing[mine]["items"]) == [
        ("challenge", "open"),
        ("request", "informed"),
    ]

    # B3.1: the challenge was raised on a response designated for Codex alone. Whatever
    # is designated since, Claude is not sent those words.
    await world.respond(
        review["review"],
        {"item": raised["item"], "kind": "rebut", "statement": "s", **cites},
        send_to=("codex", "claude"),
    )
    by_claude = await world.again(review["review"], with_="claude", send_authored=True)
    assert world.claude.requests == []
    assert any("of a response that was not designated for this reviewer" in each["reason"]
               or "designated for that reviewer alone" in each["reason"]
               for each in by_claude["attempts"][-1]["not_sent"])  # fmt: skip

    # B3.2: and after the approval narrows, Codex itself is not sent the round-two
    # challenge: it was raised on a request that quoted the working file, two rounds back.
    await world.allow("codex")
    narrowed = await world.again(review["review"], send_authored=True)
    assert len(world.codex.requests) == 2
    reasons = {each["claim"]: each["reason"] for each in narrowed["attempts"][-1]["not_sent"]}
    assert "of evidence this reviewer may not be given now" in reasons[mine]
    manifest = next(
        each["manifest"]
        for each in (await world.found())["review_attempts"]
        if each["round"] == 2 and each["settled"]
    )
    assert len(manifest["inherits"]) == 1 and "billing/notes.py" not in manifest["files"]

    # B3.5: a request is not something to maintain.
    await world.allow("codex", uncommitted=True)
    world.codex.results.append(saying(verdict(other, "maintain", "Still."), verdict(mine)))
    third = await world.again(review["review"], send_authored=True)
    standing = {each["claim"]: each for each in third["claims"]}
    assert standing[other]["standing"].startswith(
        "escalated"
    ) or "refused: there is no earlier challenge" in json.dumps(third)
    verdicts = (await world.found())["review_verdicts"]
    assert any(
        each["outcome"].startswith("refused: there is no earlier challenge") for each in verdicts
    )


async def test_words_raised_on_a_response_go_only_where_that_response_was_designated(
    world: World,
) -> None:
    """I-6-B3.1, with nothing else in the way: the claim is a model's, and no text of the
    round was designated for one reviewer but the response itself."""
    by_key = await world.authored(claim("one", CODE, [1, 1]))
    world.codex.results.append(
        saying(verdict(by_key["one"], "request_information", "What is the rate?"))
    )
    review = await world.start(by_key["one"], rounds=3)
    asked = review["claims"][0]["items"][0]["item"]
    cites = {"evidence": [{"path": CODE, "lines": [1, 1]}]}
    await world.respond(
        review["review"],
        {"item": asked, "kind": "inform", "statement": "zq-for-codex-alone", **cites},
        send_to=("codex",),
    )
    world.codex.results.append(
        saying(
            verdict(
                by_key["one"],
                "challenge",
                "Then no.",
                (CODE, 1, 1),
                investigation="i",
                resolution="r",
            )
        )
    )
    second = await world.again(review["review"])
    raised = next(each for each in second["claims"][0]["items"] if each["kind"] == "challenge")
    await world.respond(
        review["review"], {"item": raised["item"], "kind": "rebut", "statement": "It is so.", **cites},
        send_to=("codex", "claude"),
    )  # fmt: skip
    by_claude = await world.again(review["review"], with_="claude")
    assert world.claude.requests == []
    [why] = by_claude["attempts"][-1]["not_sent"]
    assert "of a response that was not designated for this reviewer" in why["reason"]
    # Codex, whom it was designated for, is sent it.
    world.codex.results.append(saying(verdict(by_key["one"])))
    third = await world.again(review["review"])
    assert third["rounds_settled"] == 3 and "It is so." in world.codex.requests[-1].briefing


async def test_every_response_is_kept_and_which_one_a_reviewer_was_shown(world: World) -> None:
    """I-9, C-3: a rebuttal replaced after a round keeps both, each saying whether a
    reviewer was shown it, and a theory's content keeps the rounds as they went."""
    by_key = await world.authored(claim("disputed", CODE, [1, 2]))
    disputed = by_key["disputed"]
    world.codex.results.append(saying(verdict(
        disputed, "challenge", "Wrong.", (CODE, 1, 1), investigation="Look.", resolution="Say.",
    )))  # fmt: skip
    review = await world.start(disputed, rounds=3)
    item = review["claims"][0]["items"][0]["item"]
    first = {"item": item, "kind": "rebut", "statement": "The first rebuttal.",
             "evidence": [{"path": CODE, "lines": [1, 1]}]}  # fmt: skip
    await world.respond(review["review"], first)
    world.codex.results.append(saying(verdict(disputed, "maintain", "Still wrong.")))
    second_round = await world.again(review["review"])
    shown_attempt = second_round["attempts"][-1]["attempt"]
    await world.respond(review["review"], {**first, "statement": "The second rebuttal."})

    [history] = reviews.history(await world.found())
    [kept] = history["items"]
    assert [each["response"]["statement"] for each in kept["responses"]] == [
        "The first rebuttal.", "The second rebuttal.",
    ]  # fmt: skip
    assert kept["responses"][0]["shown_to"] == [shown_attempt]
    assert kept["responses"][1]["shown_to"] == []
    assert not any(each["earlier_unavailable"] for each in kept["responses"])
    verdicts = [v["verdict"] for each in history["attempts"] for v in each["verdicts"]]
    assert verdicts == ["challenge", "maintain"]

    # The first rebuttal again, word for word, shown to a third attempt: each revision is
    # credited with the attempt that was shown it, not with every attempt shown the
    # same words (I-9-B1.11).
    # (Another document, by the order of its keys; the same response, by its digest.)
    await world.respond(review["review"], dict(reversed(list(first.items()))))
    world.codex.results.append(saying(verdict(disputed, "maintain", "Still wrong.")))
    third_round = await world.again(review["review"])
    third_attempt = third_round["attempts"][-1]["attempt"]
    [history] = reviews.history(await world.found())
    [kept] = history["items"]
    assert [each["shown_to"] for each in kept["responses"]] == [
        [shown_attempt],
        [],
        [third_attempt],
    ]

    # Published, the claim's page shows the rounds as they went (I-9-B1.6).
    from relay.ingest import theory
    from tests.integration.test_dashboard import local

    published = await theory.publish(world.database, "shop", world.identity)
    assert published["state"] == "accepted", published
    async with local(world.database, "shop") as reader:
        page = await reader.get(f"/understanding/claim/{disputed}?version=1")
    assert page.status_code == 200, page.text
    assert "The second rebuttal." in page.text and shown_attempt in page.text
    assert "Still wrong." in page.text
    # A discovered claim's call is on its proposal: it was a model's (I-9-B1.12).
    assert "Handed in by a person" not in page.text and "claude-sonnet-5-5" in page.text


async def test_a_late_verdict_settles_only_the_revision_its_reviewer_was_shown(
    world: World,
) -> None:
    """I-9-B2.7: revision 1 shown, its reply kept unapplied; revisions 2 and 3 recorded,
    3 repeating 1 word for word. The reply, applied late, closes nothing: the reviewer
    was shown revision 1, and revision 3 is another."""
    by_key = await world.authored(claim("disputed", CODE, [1, 2]))
    disputed = by_key["disputed"]
    world.codex.results.append(saying(verdict(
        disputed, "challenge", "Wrong.", (CODE, 1, 1), investigation="Look.", resolution="Say.",
    )))  # fmt: skip
    review = await world.start(disputed, rounds=3)
    item = review["claims"][0]["items"][0]["item"]
    first = {"item": item, "kind": "rebut", "statement": "The first rebuttal.",
             "evidence": [{"path": CODE, "lines": [1, 1]}]}  # fmt: skip
    await world.respond(review["review"], first)

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    world.codex.results.append(saying(verdict(disputed)))  # it accepts what it was shown
    original = calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    calls.discover = dying  # type: ignore[assignment]
    try:
        with pytest.raises(Killed):
            await world.again(review["review"])
    finally:
        calls.discover = original  # type: ignore[assignment]
    waiting = [each for each in await call_rows(world.database) if each["stage"] == "review"][-1]
    assert waiting["state"] == "returned"
    await world.respond(review["review"], {**first, "statement": "The second rebuttal."})
    await world.respond(review["review"], dict(reversed(list(first.items()))))
    late = await calls.apply(world.database, waiting["call_id"])
    assert late["state"] == "applied" and late["receipt"]["settled"] is True, late
    async with world.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT state FROM ingest_review_items WHERE item_id::text = %s", (item,)
            )
        ).fetchone()
    assert row is not None and row["state"] == "responded", row


async def test_a_correction_read_during_preparation_lends_no_number_to_earlier_words(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-9-B3.8: the words sent are revision 1's, and a revision 2 is read beside them,
    as two separate reads could find them. The manifest credits revision 1."""
    by_key = await world.authored(claim("disputed", CODE, [1, 2]))
    disputed = by_key["disputed"]
    world.codex.results.append(saying(verdict(
        disputed, "challenge", "Wrong.", (CODE, 1, 1), investigation="Look.", resolution="Say.",
    )))  # fmt: skip
    review = await world.start(disputed, rounds=3)
    item = review["claims"][0]["items"][0]["item"]
    await world.respond(review["review"], {
        "item": item, "kind": "rebut", "statement": "The first rebuttal.",
        "evidence": [{"path": CODE, "lines": [1, 1]}],
    })  # fmt: skip
    real = reviews.read

    async def with_a_correction(connection: Any, run: Any) -> Any:
        found = await real(connection, run)
        later = [dict(each) for each in found["review_responses"] if str(each["item_id"]) == item]
        found["review_responses"].append({
            **later[-1], "revision": later[-1]["revision"] + 1,
            "response": {**later[-1]["response"], "statement": "A correction."},
        })  # fmt: skip
        return found

    monkeypatch.setattr(reviews, "read", with_a_correction)
    world.codex.results.append(saying(verdict(disputed, "maintain", "Still wrong.")))
    second = await world.again(review["review"])
    monkeypatch.setattr(reviews, "read", real)
    async with world.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT manifest FROM ingest_review_attempts WHERE attempt_id::text = %s",
                (second["attempts"][-1]["attempt"],),
            )
        ).fetchone()
    assert row is not None
    [shown] = [each for about in row["manifest"]["claims"] for each in about["items"]]
    assert shown["revision"] == 1, shown


async def test_a_review_and_an_attempt_of_one_are_each_made_once(world: World) -> None:
    """I-10, C-1, I-10-B2.7, B2.8: a review asked for again, as it was asked before, is
    the review made before, blocked or not, unless `again`; an attempt bound to its
    request is made once, however often that request is sent."""
    from relay.ingest import requests

    by_key = await world.authored(claim("one", CODE, [1, 1]))
    nothing = ProviderResult(Outcome.ERRORED, reason="the provider failed")
    world.codex.results += [nothing, nothing]
    first = await world.start(by_key["one"], again=False)
    with pytest.raises(reviews.MadeBefore) as made:
        await world.start(by_key["one"], again=False)
    assert made.value.review == first["review"]
    unavailable = world.reviewers(codex="its client is not installed")
    with pytest.raises(reviews.Blocked):
        await world.start(by_key["one"], with_="codex", reviewers=unavailable, again=False)
    with pytest.raises(reviews.MadeBefore):
        await world.start(by_key["one"], with_="codex", reviewers=unavailable, again=False)
    assert await count(world.database, "ingest_reviews") == 2

    wanted = {"review": first["review"], "what": "retry", "with": None, "send_authored": False}
    bind = requests.binding("shop", "q-1", "review", uuid.UUID(world.identity), wanted)
    retried = await world.again(first["review"], retry=True, created=bind)
    assert retried["call_state"] == "gave_nothing"
    assert (
        await requests.made_by(world.database, "shop", "q-1", "review", wanted) == first["review"]
    )
    with pytest.raises(runs.Refused, match="made meanwhile"):
        await world.again(first["review"], retry=True, created=bind)
    assert len(world.codex.requests) == 2

    # A later attempt that gave something is not what q-1 made: q-1 is held to its own
    # attempt, which gave nothing (I-10-B3.10).
    world.codex.results.append(saying(verdict(by_key["one"])))
    succeeded = await world.again(
        first["review"], retry=True,
        created=requests.binding("shop", "q-2", "review", uuid.UUID(world.identity), wanted),
    )  # fmt: skip
    assert succeeded["call_state"] == "applied"
    attempt = await requests.attempt_of(world.database, "shop", "q-1")
    assert attempt is not None and attempt != await requests.attempt_of(
        world.database, "shop", "q-2"
    )
    async with world.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT c.state FROM ingest_review_attempts a JOIN ingest_calls c USING (call_id) "
                "WHERE a.attempt_id = %s",
                (uuid.UUID(attempt),),
            )
        ).fetchone()
    assert row is not None and row["state"] != "applied"

    # A request recorded before `--again` was a flag asked for nothing again: sent again
    # by this version, which says `again` is false, it is the same request (I-10-B3.7).
    before = {"run": world.identity, "claims": [by_key["one"]], "with": None}
    async with world.database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_requests (project_id, request_id, kind, run_id, asked, made) "
            "VALUES ('shop', 'o-1', 'review', %s, %s, %s)",
            (
                uuid.UUID(world.identity),
                json.dumps(before),
                json.dumps({"review": first["review"]}),
            ),
        )
    assert (
        await requests.made_by(world.database, "shop", "o-1", "review", {**before, "again": False})
        == first["review"]
    )


async def test_a_blocked_review_is_its_request_s_and_the_latest_made_is_the_one(
    world: World,
) -> None:
    """I-10-B3.9, B3.10: a review recorded as blocked is what its request made, so that
    sent again it records no other; and asked for again after `--again` made another, a
    review is the latest made, not the blocked one."""
    from relay.ingest import requests

    by_key = await world.authored(claim("one", CODE, [1, 1]))
    unavailable = world.reviewers(codex="its client is not installed")
    wanted = {"claims": [by_key["one"]], "with": "codex"}
    bind = requests.binding("shop", "b-1", "review", uuid.UUID(world.identity), wanted)
    with pytest.raises(reviews.Blocked):
        await world.start(
            by_key["one"], with_="codex", reviewers=unavailable, again=False, blocked_bind=bind
        )
    blocked = await requests.made_by(world.database, "shop", "b-1", "review", wanted)
    assert blocked is not None
    world.codex.results.append(saying(verdict(by_key["one"])))
    made = await world.start(by_key["one"], with_="codex", again=True)
    with pytest.raises(reviews.MadeBefore) as before:
        await world.start(by_key["one"], with_="codex", again=False)
    assert before.value.review == made["review"] != blocked


async def test_a_reply_to_a_skipped_refresh_review_settles_nothing(world: World) -> None:
    """I-10-B2.12: a refresh plan's review skipped by `--publish-partial` while its call
    was out: its reply, applied later, is kept, and gives no verdict."""
    by_key = await world.authored(claim("one", CODE, [1, 1]))

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    world.codex.results.append(saying(verdict(by_key["one"])))
    original = calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    calls.discover = dying  # type: ignore[assignment]
    try:
        with pytest.raises(Killed):
            await world.start(by_key["one"])
    finally:
        calls.discover = original  # type: ignore[assignment]
    [waiting] = [each for each in await call_rows(world.database) if each["stage"] == "review"]
    async with world.database.connection() as connection:
        review = await (await connection.execute("SELECT review_id FROM ingest_reviews")).fetchone()
        assert review is not None
        await connection.execute(
            "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
            "target, input_digest, state, review_id) VALUES (%s, %s, %s, 0, 'review', '{}', 'd', "
            "'skipped', %s)",
            (uuid.uuid7(), uuid.UUID(world.identity), uuid.uuid7(), review["review_id"]),
        )
    kept = await calls.apply(world.database, waiting["call_id"])
    assert kept["state"] == "kept" and "--publish-partial" in kept["reason"]
    assert await count(world.database, "ingest_review_verdicts") == 0
