"""Ingest, slice I-8, step 1: a refresh pins the theory it refreshes, compares the two
snapshots down to the lines evidence cites, and carries what still stands, with what is
stale kept as history. No model is called."""

# ruff: noqa: F811 - the fixtures of the behaviour tests are used here, by their names
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from relay.ingest import claims, questions, refresh, runs, theory
from relay.persistence.ledger import read_events
from tests.ingest_repository import run as git
from tests.integration.test_ingest import count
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
from tests.integration.test_ingest_theory import accepted, accepted_after

WEB = "web/app.ts"


async def understood(handing: Handing) -> dict[str, str]:
    receipt = await handing.hand_in(
        [
            handing.claim("entry", CODE, [1, 1], kind="interface", scope="billing"),
            handing.claim("rate", CODE, [2, 2], kind="dependency", scope="billing",
                          statement="VAT is 20 per cent."),
            handing.claim("uses", TEST, [1, 1], scope="billing",
                          relations=[{"type": "depends_on", "key": "rate"}]),
            handing.claim("tested", TEST, scope="billing"),
            handing.claim("doc", DOC, [3, 3], scope="billing", statement="VAT is 25 per cent."),
            handing.claim("app", WEB, [1, 1], kind="interface", scope="web"),
        ],
        [behaviour("vat", [part("VAT is added at the rate.", "rate")])],
    )  # fmt: skip
    assert receipt["refused"] == [], receipt["refused"]
    return {each["key"]: each["claim"] for each in receipt["recorded"]}


def commit(root: Path, message: str = "a change") -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


async def refreshed(handing: Handing, shop: Path, **more: Any) -> dict[str, Any]:
    return await refresh.start(handing.database, runs.Asked(shop), **more)


async def shown_of(handing: Handing, run: str) -> dict[str, dict[str, Any]]:
    found = await claims.read(handing.database, run)
    return {each["key"]: each for each in claims.shown(found)}


async def test_a_refresh_carries_what_stands_and_keeps_what_is_stale_as_history(
    handing: Handing, shop: Path
) -> None:
    """AC-08's first half, failure condition 16, I-8.2 to I-8.4, I-8-R1.2, I-8-R2.2."""
    by_key = await understood(handing)
    first = await accepted_after(handing)
    stored_before = json.dumps(first["content"], sort_keys=True, default=str)

    # At B: a line is added above `def vat`, the rate changes, the test file is renamed
    # with its words intact, the document is deleted, and `web` is not touched.
    (shop / "billing" / "vat.py").write_text("# VAT\ndef vat(net):\n    return net * 1.25\n")
    git(shop, "mv", "billing/tests/test_vat.py", "billing/tests/test_rates.py")
    (shop / "docs" / "pricing.md").unlink()
    new_commit = commit(shop)

    done = await refreshed(handing, shop)
    assert done["replayed"] is False and done["baseline"]["version"] == 1
    assert done["changed"]["billing/vat.py"] == "modified" and done["changed"][DOC] == "deleted"
    assert done["changed"][TEST] == "renamed to billing/tests/test_rates.py"
    assert set(done["stale"]) == {by_key["rate"], by_key["doc"], by_key["uses"]}
    assert done["affected_components"] == ["billing", "docs"]

    new = done["run"]
    shown = await shown_of(handing, new)
    # Carried at its new lines: the same bytes, one line down.
    [entry] = shown["entry"]["citations"]
    assert (shown["entry"]["lifecycle"], entry["lines"], entry["stale"]) == (
        "current",
        [2, 2],
        None,
    )
    assert shown["entry"]["carried_from"] == by_key["entry"]
    # Carried at its new path: renamed, and the same bytes.
    assert [each["path"] for each in shown["tested"]["citations"]] == [
        "billing/tests/test_rates.py"
    ]
    # Stale, with why, and kept as history of the baseline's snapshot.
    [rate] = shown["rate"]["citations"]
    assert shown["rate"]["lifecycle"] == "stale" and rate["stale"] == refresh.LINES
    assert rate["commit"] == handing.commit and rate["lines"] == [2, 2]
    assert shown["doc"]["citations"][0]["stale"] == refresh.DELETED
    # Doubt travels along `depends_on`: the test claim rests on the rate.
    assert shown["uses"]["lifecycle"] == "stale"
    assert any(by_key["rate"] in cause for cause in shown["uses"]["impact"]["causes"])
    # Failure condition 16: what is outside the change is carried current, untouched.
    assert (shown["app"]["lifecycle"], shown["app"]["impact"]) == ("current", None)

    # Published: version 2, from version 1, which is as it was (AC-08).
    made = await theory.publish(handing.database, "shop", new)
    assert (made["state"], made["version"]) == ("accepted", 2), made
    now = await accepted(handing)
    assert now is not None and now["content"]["refreshed_from"]["version"] == 1
    assert now["content"]["snapshot"]["commit"] == new_commit
    assert set(now["content"]["not_known"]["stale"]) >= {shown["rate"]["claim"]}
    async with handing.database.connection() as connection:
        old = await (
            await connection.execute("SELECT content FROM ingest_theories WHERE version = 1")
        ).fetchone()
    assert (
        old is not None and json.dumps(old["content"], sort_keys=True, default=str) == stored_before
    )
    # Every gate says on which snapshot it was earned (D-37).
    for component in now["content"]["readiness"]["components"]:
        for level in ("discovered", "verified", "maintenance_ready"):
            for gate in component[level]["gates"]:
                assert gate["snapshot"] == {"run": new, "commit": new_commit}
    web = next(
        each for each in now["content"]["readiness"]["components"] if each["component"] == "web"
    )
    assert web["discovered"]["gates"][1]["holds"] is True  # its interface claim still stands
    events = [each.event_type for each in await read_events(handing.database, "shop")]
    assert "ingest.refresh.carried" in events


async def test_what_a_refresh_refuses_and_what_a_dry_run_writes(
    handing: Handing, shop: Path
) -> None:
    """I-8.1, I-8-R2.1."""
    await understood(handing)
    with pytest.raises(runs.Refused, match="no theory of shop is accepted"):
        await refreshed(handing, shop)
    await accepted_after(handing)
    with pytest.raises(runs.Refused, match="nothing changed since theory version 1"):
        await refreshed(handing, shop)
    with pytest.raises(runs.Refused, match="no accepted theory of shop is of deadbeef"):
        await refreshed(handing, shop, since="deadbeef")
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    runs_before = await count(handing.database, "ingestion_runs")
    planned = await refreshed(handing, shop, dry_run=True)
    assert planned["dry_run"] is True and planned["written"] == "nothing" and planned["stale"]
    assert await count(handing.database, "ingestion_runs") == runs_before
    # `--since` the accepted version's commit is the same as no `--since`.
    named = await refreshed(handing, shop, since=handing.commit[:12])
    assert named["baseline"]["commit"] == handing.commit


async def test_citations_carried_only_where_they_say_the_same(handing: Handing, shop: Path) -> None:
    """I-8-R1.2, I-8-R2.2: a whole-file edit, an insertion inside a range, a file now
    sensitive under its new name."""
    by_key = await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text(
        "def vat(net):\n    # inserted\n    return net * 1.2\n"
    )
    git(shop, "mv", "billing/tests/test_vat.py", "billing/tests/.env")
    commit(shop)
    done = await refreshed(handing, shop)
    shown = await shown_of(handing, done["run"])
    # `entry` cites line 1 of vat.py, which did not change; `rate` cites line 2, which
    # is now line 3: carried, since the span is intact.
    assert shown["entry"]["lifecycle"] == "current" and shown["entry"]["citations"][0]["lines"] == [
        1,
        1,
    ]
    assert shown["rate"]["citations"][0]["lines"] == [3, 3]
    # The whole-file citation of the test, renamed to a sensitive name: no longer eligible.
    stale = shown["tested"]["citations"][0]
    assert shown["tested"]["lifecycle"] == "stale" and stale["stale"] not in (
        refresh.LINES,
        refresh.DELETED,
    )
    assert by_key


def test_a_span_is_carried_only_where_it_is_contiguous_and_unchanged() -> None:
    old = b"a\nb\nc\nd\n"
    assert refresh.span(old, b"x\na\nb\nc\nd\n", [2, 3]) == [3, 4]
    assert refresh.span(old, b"a\nb\ninserted\nc\nd\n", [2, 3]) is None  # an insertion inside it
    assert refresh.span(old, b"a\nB\nc\nd\n", [2, 3]) is None
    assert refresh.component_of("README.md") == "." and refresh.component_of("web/app.ts") == "web"


async def test_a_question_about_what_went_stale_is_reopened(handing: Handing, shop: Path) -> None:
    """I-8.3 item 6, I-8-R3.4: the decision is kept, and the question blocks again."""
    from relay.ingest import behaviours as behaviour_rules

    # A part where the code and a document disagree: the question the owner answers.
    receipt = await handing.hand_in(
        [
            handing.claim("rate", CODE, [2, 2], scope="billing", statement="VAT is 20 per cent."),
            handing.claim("doc", DOC, [3, 3], scope="billing", statement="VAT is 25 per cent.",
                          relations=[{"type": "contradicts", "key": "rate"}]),
        ],
        [behaviour("vat", [part("VAT is added at the rate.", "rate", "doc")])],
    )  # fmt: skip
    by_key = {each["key"]: each["claim"] for each in receipt["recorded"]}
    async with handing.database.connection() as connection, connection.transaction():
        found = await claims._read(connection, uuid.UUID(handing.identity))
        derived = await questions.derive(
            connection, found, behaviour_rules.shown(found, claims.shown(found))
        )
        [(question, _)] = derived
        await questions.answer(
            connection, found, str(question["question_id"]), kind="answered", text="The document.",
            intended=by_key["doc"], held_to="no decision", by="product-owner",
        )  # fmt: skip
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    done = await refreshed(handing, shop)
    assert done["carried"]["questions_reopened"] == 1
    found = await claims.read(handing.database, done["run"])
    [carried] = questions.shown(found)
    assert carried["state"] == "reopened" and carried["decision"]["kind"] == "answered"
    assert "no longer current" in carried["reopened"]["why"]


async def test_a_refresh_that_stopped_before_carrying_is_carried_once(
    handing: Handing, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-8-R1.7: a pinned run is read as whole by nothing until its carry commits."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    original = refresh.finish_carry

    async def lost(*arguments: Any, **more: Any) -> Any:
        raise RuntimeError("the process died before it carried")

    monkeypatch.setattr(refresh, "finish_carry", lost)
    with pytest.raises(RuntimeError):
        await refreshed(handing, shop)
    monkeypatch.setattr(refresh, "finish_carry", original)
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT run_id FROM ingestion_runs WHERE refresh_state = 'pinned'"
            )
        ).fetchone()
    assert row is not None
    pinned = str(row["run_id"])
    with pytest.raises(runs.Refused, match="carry has not finished"):
        await theory.publish(handing.database, "shop", pinned)
    done = await refresh.finish_carry(handing.database, pinned)
    again = await refresh.finish_carry(handing.database, pinned)
    assert done["replayed"] is False and again["replayed"] is True
    assert (await count(handing.database, "ingest_claims")) == 12  # six, and six carried, once


async def test_a_refresh_whose_baseline_was_displaced_is_not_accepted(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-8-R2.1: a later accepted version may hold the owner's later word."""
    from tests.integration.person import with_no_terminal

    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    done = await refreshed(handing, shop)
    # Meanwhile another run is published and accepted.
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    assert (await theory.publish(handing.database, "shop", other))["version"] == 2
    displaced = await theory.publish(handing.database, "shop", done["run"])
    assert displaced["state"] == "baseline_displaced" and "--reconcile" in displaced["reasons"][0]
    # From a version that was not the accepted one: a theory of comparison only.
    (shop / "web" / "app.ts").write_text("export const app = 2;\n")
    commit(shop)
    historical = await refreshed(handing, shop, since=handing.commit[:12])
    made = await theory.publish(handing.database, "shop", historical["run"])
    assert made["state"] == "not_from_the_accepted_version"
