"""Ingest, slice I-9 (C-6): the Product Owner's challenges of claims, on stand-in
providers. No real Codex or Claude call is made here (D-20)."""

# ruff: noqa: F811 - the fixtures of the review tests are used here, by their names
from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.ingest import approvals, behaviours, challenges, claims, reviews, runs
from tests.integration.test_ingest import count
from tests.integration.test_ingest_calls import (  # noqa: F401 - fixtures
    claim,
    means,
    shop,
)
from tests.integration.test_ingest_reviews import (  # noqa: F401 - fixtures
    CODE,
    TEST,
    World,
    saying,
    verdict,
    world,
)

PO = "product-owner"
SECRET = "a-challenged-secret-0123456789"


async def challenged(
    world: World, of: str, *, cites: tuple[str, ...] = (f"{TEST}:1-1",), provider: str | None = None,
    because: str = "The test says otherwise.",
) -> dict[str, Any]:  # fmt: skip
    async with world.database.connection() as connection, connection.transaction():
        await runs._lock(connection, "shop")
        return await challenges.make(
            connection, "shop",
            {"claim": of, "run": world.identity, "because": because, "cites": list(cites),
             "investigate": "Whether VAT is added twice.", "settled_by": "A test that shows it.",
             "provider": provider},
            PO, str(uuid.uuid4()),
        )  # fmt: skip


async def resolved(world: World, challenge: str, kind: str, shown: str | None = None) -> Any:
    async with world.database.connection() as connection, connection.transaction():
        row = await challenges.row_of(connection, "shop", challenge)
        return await challenges.resolve(
            connection, "shop", challenge, kind, "Because.", shown or challenges.as_shown(row), PO
        )


async def shown_claim(world: World, identity: str) -> dict[str, Any]:
    return next(each for each in claims.shown(await world.found()) if each["claim"] == identity)


async def test_a_challenge_puts_a_claim_in_dispute_and_an_uphold_rejects_it(world: World) -> None:
    by_key = await world.authored(claim("adds", CODE, [1, 2]))
    adds = by_key["adds"]
    # Counterevidence is checked against the run's snapshot.
    for wrong in (("nowhere.py:1-1",), (f"{TEST}:1-99",), ("not a citation",), ()):
        with pytest.raises(runs.Refused):
            await challenged(world, adds, cites=wrong)
    assert await count(world.database, "ingest_challenges") == 0

    first = await challenged(world, adds)
    assert first["state"] == "open" and first["investigation"]["state"] == "none"
    assert first["lineage"] == adds  # a claim of a first run is its own lineage
    found = await world.found()
    assert reviews.standing(found)[adds][-1]["standing"] == challenges.CHALLENGED
    before = challenges.as_identity(found)

    # Two challenges compose: one upheld rejects the claim, whatever becomes of the other.
    second = await challenged(world, adds, because="And the document says otherwise.")
    assert (await resolved(world, second["challenge"], "dismiss"))["state"] == "dismissed"
    assert not (await shown_claim(world, adds))["rejected"]
    assert (await resolved(world, first["challenge"], "uphold"))["state"] == "upheld"
    now = await shown_claim(world, adds)
    assert now["rejected"] is True
    assert behaviours._earned(now) == ([], [])
    standing = [each["standing"] for each in reviews.standing(await world.found())[adds]]
    assert standing == [challenges.REJECTED]
    assert challenges.as_identity(await world.found()) != before

    # A resolution is of the challenge as it was shown: a second from the same preview,
    # or one of a challenge no longer open, changes nothing.
    third = await challenged(world, adds)
    async with world.database.connection() as connection:
        shown = challenges.as_shown(await challenges.row_of(connection, "shop", third["challenge"]))
    assert await resolved(world, third["challenge"], "uphold", shown) is not None
    assert await resolved(world, third["challenge"], "dismiss", shown) is None


async def test_a_challenge_is_put_to_a_counterpart_whole_and_bound_to_its_review(
    world: World,
) -> None:
    by_key = await world.authored(claim("adds", CODE, [1, 2]))
    adds = by_key["adds"]
    made = await challenged(world, adds, provider="codex", because="VAT is added twice here.")
    assert made["investigation"] == {"state": "owed", "why": "not asked yet"}
    world.codex.results.append(saying(verdict(adds, "request_information", "Which document?")))
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    told = world.codex.requests[-1].briefing
    assert f"The Product Owner challenges claim {adds}" in told
    assert "VAT is added twice here." in told and "Whether VAT is added twice." in told
    assert f'FILE "{TEST}"' in told  # the counterevidence's lines are given
    assert done["investigation"]["state"] == "answered"
    assert done["investigation"]["verdict"] == "request_information"
    async with world.database.connection() as connection:
        row = await challenges.row_of(connection, "shop", made["challenge"])
    assert row["review_id"] is not None and row["state"] == "open"  # a verdict resolves nothing
    with pytest.raises(runs.Refused, match="answered"):
        await challenges.investigate(
            world.database, world.reviewers(), project="shop", challenge=made["challenge"]
        )


async def test_an_investigation_that_cannot_be_had_is_owed_and_makes_no_review(
    world: World, broker: Any
) -> None:
    by_key = await world.authored(claim("adds", CODE, [1, 2]))
    made = await challenged(world, by_key["adds"], provider="codex")
    unavailable = world.reviewers(codex="the client is not installed")
    for _ in range(2):
        done = await challenges.investigate(
            world.database, unavailable, project="shop", challenge=made["challenge"],
            installation_requires=True,
        )  # fmt: skip
        assert done["investigation"]["state"] == "owed"
        assert "Codex" in done["investigation"]["why"] or "codex" in done["investigation"]["why"]
    assert await count(world.database, "ingest_reviews") == 0
    assert world.codex.requests == []

    # Without the approval, nothing either: it says which is needed.
    async with world.database.connection() as connection, connection.transaction():
        await approvals.disallow(connection, "shop", "codex", PO)
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    assert done["investigation"]["state"] == "owed"
    assert "relay ingest allow codex" in done["investigation"]["why"]
    assert await count(world.database, "ingest_reviews") == 0
    # The doctor reports it, with the command that moves it, and does nothing.
    from relay.cli import doctor

    said = {each.what: each for each in await doctor.examine(world.database, broker)}
    owed = said["challenge investigations"]
    assert not owed.ok and made["challenge"] in owed.saw
    assert f"relay challenge investigate {made['challenge']} --project shop" in owed.do


async def test_a_challenge_of_a_working_file_is_sent_only_where_uncommitted_source_may_be(
    database: AsyncConnectionPool, shop: Path, shell: dict[str, str], means: Any
) -> None:
    from tests.integration.test_ingest_calls import a_run

    (shop / "billing" / "notes.md").write_text("It is added twice.\nSo it says.\n")
    (shop / "billing" / f"{SECRET}.md").write_text("It is added twice.\n")
    world = World(database, await a_run(database, shell, shop, "--include-dirty"), means)
    await world.allow("claude", "codex")  # committed source only
    by_key = await world.authored(claim("adds", CODE, [1, 2]))
    made = await challenged(
        world, by_key["adds"], cites=("billing/notes.md:1-1",), provider="codex",
        because="The notes say it is added twice.",
    )  # fmt: skip
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    assert done["investigation"]["state"] == "owed"
    assert "--with-uncommitted" in done["investigation"]["why"]
    assert world.codex.requests == [] and await count(database, "ingest_reviews") == 0
    # With no approval in force at all, it is that approval that is said to be needed.
    async with database.connection() as connection, connection.transaction():
        await approvals.disallow(connection, "shop", "codex", PO)
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    assert "`relay ingest allow codex`" in done["investigation"]["why"]

    # Uncommitted source allowed, a file Relay may still not give, because its name holds
    # a known secret: the review refuses before anything is made or sent.
    await world.allow("codex", uncommitted=True)
    world.means = replace(world.means, secrets=(SECRET,))
    named = await challenged(
        world, by_key["adds"], cites=(f"billing/{SECRET}.md:1-1",), provider="codex",
        because="The file says so.",
    )  # fmt: skip
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=named["challenge"]
    )
    assert done["investigation"]["state"] == "owed"
    assert "may not be given to codex" in done["investigation"]["why"]
    assert world.codex.requests == [] and await count(database, "ingest_reviews") == 0


async def test_a_challenge_resolved_while_a_theory_is_built_makes_it_another_version(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """An uphold before a candidate is built is in it; one between its build and its
    acceptance supersedes it, and publishing again builds it with the rejection."""
    from relay.ingest import theory
    from tests.integration.test_ingest_behaviours import Handing  # noqa: F401
    from tests.integration.test_ingest_dashboard import checked_out

    _, _, mine = await checked_out(database, shell, tmp_path)
    adds = mine.claims["adds"]  # type: ignore[attr-defined]
    world = World(database, mine.identity, None)  # type: ignore[arg-type]
    first = await challenged(world, adds, cites=("billing/vat.py:1-1",))
    entry = mine.claims["entry"]  # type: ignore[attr-defined]
    before = await resolved(
        world,
        (await challenged(world, entry, cites=("billing/vat.py:1-1",)))["challenge"],
        "uphold",
    )
    assert before["state"] == "upheld"

    async def upholding(point: str) -> None:
        if point == "built":
            await resolved(world, first["challenge"], "uphold")

    raced = await theory.publish(database, "shop", mine.identity, hold=upholding)
    assert raced["state"] == "superseded"
    assert "changed before it was accepted" in " ".join(raced["reasons"])
    again = await theory.publish(database, "shop", mine.identity)
    assert again["state"] == "accepted"
    async with database.connection() as connection:
        content = (await theory.accepted_of(connection, "shop"))["content"]  # type: ignore[index]
    [shown] = [each for each in content["claims"] if each["claim"] == adds]
    assert shown["rejected"] is True
    standing = [each["standing"] for each in content["review_standing"][adds]]
    assert challenges.REJECTED in standing
    # The interface claim upheld against before the build earns no gate.
    [billing] = [
        each for each in content["readiness"]["components"] if each["component"] == "billing"
    ]
    [mapped] = [
        each
        for each in billing["discovered"]["gates"]
        if each["gate"] == "an interface of it is mapped"
    ]
    assert not mapped["holds"] and entry not in (mapped["rests_on"] or [])
    # It earns nothing: the behaviour that rested on it has no inferred outcome now.
    assert content["not_known"]["behaviours_with_no_inferred_outcome"] == [
        each["behaviour"] for each in content["behaviours"]
    ]


async def test_an_open_challenge_of_the_interface_a_component_rests_on_holds_it_up(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-9-B1.10: the interface a component's gates rest on, challenged, is in dispute;
    dismissed, it is not. Nothing else changes between the two."""
    from relay.ingest import theory
    from tests.integration.test_ingest_dashboard import checked_out

    _, _, mine = await checked_out(database, shell, tmp_path)
    entry = mine.claims["entry"]  # type: ignore[attr-defined]
    world = World(database, mine.identity, None)  # type: ignore[arg-type]

    async def disputed() -> dict[str, Any]:
        published = await theory.publish(database, "shop", mine.identity)
        assert published["state"] == "accepted", published
        async with database.connection() as connection:
            content = (await theory.accepted_of(connection, "shop"))["content"]  # type: ignore[index]
        [billing] = [e for e in content["readiness"]["components"] if e["component"] == "billing"]
        return next(
            each for each in billing["verified"]["gates"]
            if each["gate"] == "no claim it rests on is in dispute"
        )  # fmt: skip

    assert (await disputed())["holds"]
    made = await challenged(world, entry, cites=("billing/vat.py:1-1",))
    # Before it is published again, what it would do is said beside the assessment kept,
    # which it does not change (I-9-B2.12).
    async with database.connection() as connection:
        accepted = await theory.accepted_of(connection, "shop")
        assert accepted is not None
        [since] = await challenges.since_publication(connection, accepted)
    assert since["challenge"] == made["challenge"] and since["claim"] == entry
    assert (
        since["components"] == ["billing"] and "would not hold for billing" in since["consequence"]
    )
    from tests.integration.test_ingest_dashboard import browser

    async with browser(database) as reader:
        page = await reader.get("/understanding")
    assert page.status_code == 200 and "would not hold for billing" in page.text
    held = await disputed()
    assert not held["holds"] and held["rests_on"] == [entry]
    await resolved(world, made["challenge"], "acknowledge")
    assert (await disputed())["holds"]  # resolved, it holds nothing up
    async with database.connection() as connection:
        version = (await theory.accepted_of(connection, "shop"))["version"]  # type: ignore[index]
    # Acknowledged, it leaves the claim's standing; its page keeps it, as it was resolved,
    # with its counterevidence as checked (I-9-B2.11).
    async with browser(database) as reader:
        page = await reader.get(f"/understanding/claim/{entry}?version={version}")
    assert page.status_code == 200, page.text
    assert made["challenge"] in page.text and "acknowledged" in page.text
    assert "billing/vat.py</code> 1-1" in page.text


async def test_a_challenge_is_of_the_occurrence_the_page_selected(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-9-B1.13: two versions of one run; the older one selected is the one recorded,
    and a version must show the claim. A claim a refresh superseded is refused."""
    from relay.ingest import theory
    from tests.integration.test_ingest_dashboard import checked_out

    _, _, mine = await checked_out(database, shell, tmp_path)
    adds, entry = mine.claims["adds"], mine.claims["entry"]  # type: ignore[attr-defined]
    world = World(database, mine.identity, None)  # type: ignore[arg-type]
    assert (await theory.publish(database, "shop", mine.identity))["version"] == 1
    await resolved(
        world,
        (await challenged(world, entry, cites=("billing/vat.py:1-1",)))["challenge"],
        "dismiss",
    )
    assert (await theory.publish(database, "shop", mine.identity))["version"] == 2
    async with database.connection() as connection:
        assert (await challenges.occurrence(connection, "shop", adds, None))["version"] == 2
        assert (await challenges.occurrence(connection, "shop", adds, None, 1))["version"] == 1
        for wrong, why in ((9, "no theory version 9"),):
            with pytest.raises(runs.Refused, match=why):
                await challenges.occurrence(connection, "shop", adds, None, wrong)
        with pytest.raises(runs.Refused, match="is of run"):
            await challenges.occurrence(connection, "shop", adds, str(uuid.uuid4()), 1)
    # A claim added to the accepted version's run since it was published is of the run
    # alone: no version showed it, and none is recorded (I-9-B2.8).
    later = await mine.hand_in([mine.claim("later", "billing/vat.py", [1, 1], scope="billing")], [])
    [added] = [each["claim"] for each in later["recorded"]]
    async with database.connection() as connection:
        assert (await challenges.occurrence(connection, "shop", added, None))["version"] is None
    made = await challenged(world, added, cites=("billing/vat.py:1-1",))
    assert made.get("version") is None, made
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_claims SET lifecycle = 'stale', impact = %s WHERE claim_id = %s",
            ('{"state": "superseded", "by": "x"}', adds),
        )
        with pytest.raises(runs.Refused, match="superseded"):
            await challenges.occurrence(connection, "shop", adds, None)


async def test_a_challenge_goes_only_to_the_counterpart_named_and_only_while_open(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-9-B1.5: whoever runs `investigate` cannot change whom the Product Owner's words
    go to, nor send them for a challenge resolved while the review was prepared."""
    by_key = await world.authored(claim("adds", CODE, [1, 2]))
    to_codex = await challenged(world, by_key["adds"], provider="codex")
    with pytest.raises(runs.Refused, match="as the Product Owner said"):
        await challenges.investigate(
            world.database, world.reviewers(), project="shop", challenge=to_codex["challenge"],
            provider="claude",
        )  # fmt: skip
    to_nobody = await challenged(world, by_key["adds"])
    with pytest.raises(runs.Refused, match="names no counterpart"):
        await challenges.investigate(
            world.database, world.reviewers(), project="shop", challenge=to_nobody["challenge"],
            provider="claude",
        )  # fmt: skip

    # Dismissed while the review is prepared: nothing is sent.
    real = reviews.start

    async def dismissed_meanwhile(*args: Any, **kwargs: Any) -> Any:
        await resolved(world, to_codex["challenge"], "dismiss")
        return await real(*args, **kwargs)

    monkeypatch.setattr(reviews, "start", dismissed_meanwhile)
    world.codex.results.append(saying(verdict(by_key["adds"], "maintain", "Fine.")))
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=to_codex["challenge"]
    )
    assert "resolved or put to a review meanwhile" in done["investigation"]["why"]
    assert world.codex.requests == [] and await count(world.database, "ingest_reviews") == 0


async def test_every_attempt_of_an_investigation_is_held_to_the_challenge(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-9-B2.2, I-9-B2.6: a later attempt goes only to the counterpart named, only while
    the challenge is open at its revision; and a reply with no verdict of the challenged
    claim leaves the investigation to be tried again."""
    from relay.providers.claude import Outcome, ProviderResult

    by_key = await world.authored(
        claim("adds", CODE, [1, 2]),
        claim("rate", CODE, [1, 1]),
        claim("sum", CODE, [2, 2]),
        claim("net", CODE, [1, 2]),
    )

    # Its reply kept, and applied later: applying it advances the claims revision, so a
    # publication built before is not the one built after (I-9-B3.7).
    from relay.ingest import calls as ingest_calls
    from tests.integration.test_ingest_calls import call_rows

    held = await challenged(world, by_key["net"], provider="codex")

    class Killed(BaseException):
        pass

    async def dies(point: str) -> None:
        if point == "returned":
            raise Killed

    original = ingest_calls.discover

    async def dying(*given: Any, **more: Any) -> Any:
        return await original(*given, **more, hold=dies)

    world.codex.results.append(saying())
    ingest_calls.discover = dying  # type: ignore[assignment]
    try:
        with pytest.raises(Killed):
            await challenges.investigate(
                world.database, world.reviewers(), project="shop", challenge=held["challenge"]
            )
    finally:
        ingest_calls.discover = original  # type: ignore[assignment]
    waiting = [each for each in await call_rows(world.database) if each["stage"] == "review"][-1]
    stored = (await world.found())["claims_revision"]
    late = await ingest_calls.apply(world.database, waiting["call_id"])
    assert late["receipt"].get("unanswered_challenge") == held["challenge"], late
    assert (await world.found())["claims_revision"] > stored

    # No verdict of the challenged claim: the round stays owed, and is tried again.
    unanswered = await challenged(world, by_key["rate"], provider="codex")
    world.codex.results.append(saying())
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=unanswered["challenge"]
    )
    assert done["investigation"]["state"] == "bound", done

    world.codex.results.append(saying(verdict(by_key["rate"])))
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=unanswered["challenge"]
    )
    assert done["investigation"]["state"] == "answered", done
    assert done["investigation"]["verdict"] == "accept"

    # Three replies, none with a verdict of the claim: not reviewed, and said so.
    exhausted = await challenged(world, by_key["sum"], provider="codex")
    for _ in range(3):
        world.codex.results.append(saying())
        done = await challenges.investigate(
            world.database, world.reviewers(), project="shop", challenge=exhausted["challenge"]
        )
    assert done["investigation"]["state"] == "not reviewed", done
    with pytest.raises(runs.Refused, match="ended"):
        await challenges.investigate(
            world.database, world.reviewers(), project="shop", challenge=exhausted["challenge"]
        )

    # A failed first attempt leaves the review bound, and an attempt owed.
    made = await challenged(world, by_key["adds"], provider="codex")
    world.codex.results.append(ProviderResult(Outcome.ERRORED, reason="the provider failed"))
    first = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    assert first["investigation"]["state"] == "bound", first
    async with world.database.connection() as connection:
        review = str((await challenges.row_of(connection, "shop", made["challenge"]))["review_id"])
    launched = len(world.codex.requests)
    # The ordinary retry cannot send it to another provider, even when told to.
    world.claude.results.append(saying(verdict(by_key["adds"], "maintain", "Fine.")))
    with pytest.raises(runs.Refused, match="as the Product Owner said"):
        await world.again(review, retry=True, with_="claude", send_authored=True)
    assert world.claude.requests == []
    # Nor to the one named, once the challenge is dismissed while the retry is prepared.
    real = reviews.again

    async def dismissed_meanwhile(*args: Any, **kwargs: Any) -> Any:
        await resolved(world, made["challenge"], "dismiss")
        return await real(*args, **kwargs)

    monkeypatch.setattr(reviews, "again", dismissed_meanwhile)
    world.codex.results.append(saying(verdict(by_key["adds"], "maintain", "Fine.")))
    done = await challenges.investigate(
        world.database, world.reviewers(), project="shop", challenge=made["challenge"]
    )
    assert "resolved or revised since" in done["investigation"]["why"], done
    assert len(world.codex.requests) == launched


async def test_a_publication_made_before_the_challenge_history_is_made_again(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """I-9-B3.9: a version an earlier Relay made, of the same facts, stays readable; the
    next publication makes a new one, with the history this Relay keeps."""
    from relay.ingest import theory
    from tests.integration.test_ingest_dashboard import browser, checked_out

    _, _, mine = await checked_out(database, shell, tmp_path)
    entry = mine.claims["entry"]  # type: ignore[attr-defined]
    world = World(database, mine.identity, None)  # type: ignore[arg-type]
    made = await challenged(world, entry, cites=("billing/vat.py:1-1",))
    await resolved(world, made["challenge"], "acknowledge")
    # As an earlier Relay published it: its schema, and no history of challenges.
    monkeypatch.setattr(theory, "SCHEMA", "relay.theory/3")
    old = await theory.publish(database, "shop", mine.identity)
    assert old["state"] == "accepted" and old["version"] == 1
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_theories SET content = content - 'challenge_history' WHERE version = 1"
        )
    monkeypatch.undo()
    new = await theory.publish(database, "shop", mine.identity)
    assert new["state"] == "accepted" and new["version"] == 2, new
    async with browser(database) as reader:
        earlier = await reader.get(f"/understanding/claim/{entry}?version=1")
        now = await reader.get(f"/understanding/claim/{entry}?version=2")
    assert earlier.status_code == 200 and "did not keep its challenges" in earlier.text
    assert now.status_code == 200 and made["challenge"] in now.text
