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

from relay.ingest import claims, inventory, questions, refresh, runs, theory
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
    git(root, "add", "-A", "--", ".", ":!.relay")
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
    """AC-08's first half, failure condition 16, I-8.2 to I-8.4, I-8-R1.2, I-8-R2.2,
    I-8-B3.7."""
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
    # Its own citation is intact, and it earns nothing all the same (I-8-B3.7).
    from relay.ingest import behaviours

    assert shown["uses"]["citations"][0]["stale"] is None
    assert behaviours._earned(shown["uses"]) == ([], [])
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
    # The doctor reports it, with what carries it (C-9).
    from relay.cli import doctor

    left = {each.what: each for each in await doctor._ingest_left(handing.database)}
    assert not left["refresh runs"].ok and pinned in left["refresh runs"].saw
    assert left["refresh runs"].do == f"relay ingest refresh --resume {pinned}"
    with pytest.raises(runs.Refused, match="carry has not finished"):
        await theory.publish(handing.database, "shop", pinned)
    # Abandoned while pinned, it is not carried: that would displace another run's
    # work after its end (I-10-B1.8).
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingestion_runs SET abandoned_at = clock_timestamp() WHERE run_id = %s",
            (uuid.UUID(pinned),),
        )
    with pytest.raises(runs.Refused, match="was abandoned"):
        await refresh.finish_carry(handing.database, pinned)
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingestion_runs SET abandoned_at = NULL WHERE run_id = %s", (uuid.UUID(pinned),)
        )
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


# Step 2: the plan and the workflow.

from relay.ingest import refresh_flow


class StandIn:
    """Makes what the workflow asks for, as the command would, without a provider: a
    call row bound to its operation in the transaction that admits it."""

    def __init__(self, database: Any, *, state: str = "applied", dies: bool = False) -> None:
        self.database, self.state, self.dies = database, state, dies
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.reviews: list[list[str]] = []

    async def reanalyse(
        self, run: str, stage: str, scopes: tuple[str, ...], admitted: Any
    ) -> dict[str, Any]:
        call = uuid.uuid7()
        async with self.database.connection() as connection, connection.transaction():
            await admitted(connection, call)
            await connection.execute(
                "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, state, scopes, "
                "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
                "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at, ended_at) "
                "VALUES (%s, %s, 'shop', %s, 'r', %s, %s, 'claude', 'm', '{}', 1, %s, 'd', 'p', 'b', "
                "'k', 0, clock_timestamp(), clock_timestamp())",
                (call, uuid.UUID(run), stage, self.state, json.dumps(list(scopes)), uuid.uuid7()),
            )
        self.calls.append((stage, scopes))
        if self.dies:
            raise RuntimeError("the process died after its call was applied")
        return {"state": self.state, "call": str(call)}

    async def review(self, run: str, claims_chosen: list[str], created: Any) -> dict[str, Any]:
        self.reviews.append(claims_chosen)
        return {"skipped": True, "why": "no counterpart in a test"}

    async def verify(self, run: str, proposal: str, reserved: Any) -> dict[str, Any]:
        raise runs.Refused("not granted for this run")


async def test_a_refresh_is_walked_to_publication_and_resumed_without_repeating(
    handing: Handing, shop: Path
) -> None:
    """AC-08 through the workflow; I-8-R1.7, I-8-R2.6, I-8-R3.5, I-8-R3.7."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    done = await refreshed(handing, shop)
    run = done["run"]

    # A call admitted, applied, and the process lost before the operation said so.
    dying = StandIn(handing.database, dies=True)
    with pytest.raises(RuntimeError):
        await refresh_flow.advance(handing.database, run, dying)
    async with handing.database.connection() as connection:
        planned = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert [each["kind"] for each in planned] == ["reanalyse", "reanalyse", "review", "publish"]
    assert planned[0]["target"] == {"stage": "architecture", "scopes": ["billing"]}
    assert planned[0]["call_id"] is not None and planned[0]["state"] == "planned"

    # Resumed: the call is found applied and is not made again.
    steady = StandIn(handing.database)
    walked = await refresh_flow.advance(handing.database, run, steady)
    assert walked["state"] == "published", walked
    assert steady.calls == [("behaviour", ("billing",))]  # architecture was not repeated
    assert walked["theory"]["state"] == "accepted" and walked["theory"]["version"] == 2
    again = await refresh_flow.advance(handing.database, run, StandIn(handing.database))
    assert again["state"] == "published" and again["done"] == []


class Killed(BaseException):
    """A command's process ending where it stands, not an error it handles."""


class KilledWhileBinding(StandIn):
    """Killed with the call bound to its operation and admitted, before that commits."""

    async def reanalyse(
        self, run: str, stage: str, scopes: tuple[str, ...], admitted: Any
    ) -> dict[str, Any]:
        async with self.database.connection() as connection, connection.transaction():
            await admitted(connection, uuid.uuid7())
            raise Killed


async def test_a_refresh_killed_on_either_side_of_binding_its_call_is_resumed_once(
    handing: Handing, shop: Path
) -> None:
    """C-10: killed before the binding commits, the operation is bound to nothing and
    the resume makes its call; killed after (the walk test above), the bound call is
    found and not made again."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    with pytest.raises(Killed):
        await refresh_flow.advance(handing.database, run, KilledWhileBinding(handing.database))
    async with handing.database.connection() as connection:
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert first["call_id"] is None and first["state"] == "planned"
    assert await count(handing.database, "ingest_calls") == 0
    steady = StandIn(handing.database)
    walked = await refresh_flow.advance(handing.database, run, steady)
    assert walked["state"] == "published", walked
    assert steady.calls == [("architecture", ("billing",)), ("behaviour", ("billing",))]


async def test_a_refresh_call_kept_without_effect_stops_it_until_a_retry(
    handing: Handing, shop: Path
) -> None:
    """I-10-B1.7: a reanalysis whose reply was kept without effect has settled, and
    gave nothing: the refresh stops with `--retry`, and the retry makes one successor."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    stopped = await refresh_flow.advance(
        handing.database, run, StandIn(handing.database, state="kept")
    )
    assert stopped["state"] == "stopped" and "gave nothing usable" in stopped["why"], stopped
    assert any("--retry" in each for each in stopped["needs"])
    steady = StandIn(handing.database)
    retried = await refresh_flow.advance(handing.database, run, steady, retry=stopped["operation"])
    assert retried["state"] == "published", retried
    assert steady.calls[0] == ("architecture", ("billing",))


async def test_a_call_that_gave_nothing_stops_the_refresh_until_the_operator_says(
    handing: Handing, shop: Path
) -> None:
    """I-8-R3.5: a new attempt, with the charge kept; or partial knowledge published."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    stopped = await refresh_flow.advance(
        handing.database, run, StandIn(handing.database, state="gave_nothing")
    )
    assert stopped["state"] == "stopped" and "gave nothing usable" in stopped["why"]
    assert any("--retry" in each for each in stopped["needs"])
    operation = stopped["operation"]
    retried = await refresh_flow.advance(
        handing.database, run, StandIn(handing.database), retry=operation
    )
    assert retried["state"] == "published"
    async with handing.database.connection() as connection:
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert (
        len(first["attempts"]) == 1 and first["attempts"][0]["outcome"]["state"] == "gave_nothing"
    )


async def test_partial_knowledge_is_published_only_when_asked(handing: Handing, shop: Path) -> None:
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    stopped = await refresh_flow.advance(
        handing.database, run, StandIn(handing.database, state="gave_nothing")
    )
    assert stopped["state"] == "stopped"
    partial = await refresh_flow.advance(
        handing.database, run, StandIn(handing.database), publish_partial=True
    )
    assert partial["state"] == "published"
    stored = await accepted(handing)
    assert stored is not None and stored["content"]["not_known"]["stale"]


async def test_an_empty_scope_plans_no_call(handing: Handing, shop: Path) -> None:
    """I-8-R1.7, I-8-R3.7, I-8-B1.4: a change that touches no claim and no component of
    one. The scope is recorded when the refresh is pinned, and a later walk's own is not
    what plans it."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "web" / "app.ts").write_text("export const app = 1;\n// a comment\n")
    commit(shop)
    run = (await refreshed(handing, shop, scope=("billing",)))["run"]
    bounded = StandIn(handing.database)
    walked = await refresh_flow.advance(handing.database, run, bounded, bound=("web",))
    assert walked["state"] == "published" and bounded.calls == []


async def test_a_refresh_through_the_command_stops_for_what_only_a_person_can_give(
    database: Any, shell: dict[str, str], tmp_path: Path
) -> None:
    """As an operator runs it: carried, stopped for an approval, published partial."""
    from tests.ingest_repository import make_repository
    from tests.integration.person import at_a_terminal, with_no_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE

    root = make_repository(tmp_path).resolve()
    git(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "shop.git"))
    git(root, "remote", "add", "origin", str(tmp_path / "shop.git"))
    assert at_a_terminal(init(tmp_path), [PASSPHRASE, PASSPHRASE], shell, root).code == 0
    made = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, root).out)
    found = await runs.read(database, made["run"])
    assert found is not None
    mine = Handing(
        database,
        made["run"],
        found["commit_hash"],
        {e["path"]: e["content"] for e in found["rows"]},
    )
    await understood_here(mine)
    assert with_no_terminal(["ingest", "publish"], shell, root).code == 0

    # D-36: a fresh run says a theory exists, and how to bring it up to date.
    fresh = with_no_terminal(["ingest", "."], shell, root)
    assert fresh.code == 0 and "`relay ingest refresh` brings it up to date" in fresh.printed

    (root / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(root)
    git(root, "push", "-q", "origin", "main")  # the trunk's remote is at the new commit
    stopped = with_no_terminal(["ingest", "refresh"], shell, root)
    assert stopped.code == 3, stopped.printed
    assert (
        "1 claim(s) stale" in stopped.printed
        and "not approved to be given to claude" in stopped.printed
    )
    async with database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT run_id FROM ingestion_runs WHERE refreshes IS NOT NULL"
            )
        ).fetchone()
    assert row is not None
    run = str(row["run_id"])
    partial = with_no_terminal(
        ["ingest", "refresh", "--resume", run, "--publish-partial"], shell, root
    )
    assert partial.code == 0, partial.printed
    # As `relay ingest publish` says it: the version accepted now, and the checkout's
    # files written at it, with exit 0 (I-8-B1.7).
    assert "published: theory version 2 is accepted" in partial.printed
    assert ".relay/knowledge/theory.json: at this version" in partial.printed
    # History, newest first: what each version refreshed, and which is accepted now.
    told = with_no_terminal(["ingest", "history"], shell, root)
    assert told.code == 0 and "* version 2 (accepted)" in told.printed
    assert "refreshed version 1: 1 path(s) changed, 1 stale" in told.printed
    listed = json.loads(
        with_no_terminal(["ingest", "history", "--limit", "1", "--json"], shell, root).out
    )
    assert [each["version"] for each in listed["history"]] == [2]


async def understood_here(handing: Handing) -> None:
    receipt = await handing.hand_in(
        [handing.claim("rate", CODE, [2, 2], kind="dependency", scope="billing")], []
    )
    assert receipt["refused"] == []


async def test_a_displaced_refresh_is_reconciled_from_the_version_accepted_now(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-8-R2.1, I-8-R3.3: the owner's later word is what is carried; nothing is reused.
    I-8-B3.4: and it is the displaced run's project's, whatever else is named."""
    from tests.integration.person import with_no_terminal

    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    displaced = (await refreshed(handing, shop))["run"]
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    assert (await theory.publish(handing.database, "shop", other))["version"] == 2
    stopped = await refresh_flow.advance(handing.database, displaced, StandIn(handing.database))
    assert stopped["theory"]["state"] == "baseline_displaced"
    # Said as it came out: not published (I-8-B1.7).
    assert stopped["state"] == "baseline_displaced"
    with pytest.raises(runs.Refused, match="is not a refresh run"):
        await refresh.reconcile(handing.database, other, runs.Asked(shop))
    # Another project of the same repository, named from the environment: reconciling
    # stays the displaced run's project's (I-8-B3.4).
    async with handing.database.connection() as connection:
        await connection.execute(
            "INSERT INTO projects (project_id, repository, trunk) SELECT 'fork', repository, "
            "'release' FROM projects WHERE project_id = 'shop'"
        )
    made = await refresh.reconcile(
        handing.database, displaced, runs.Asked(shop), environ_project="fork"
    )
    assert made["reconciles"] == displaced and made["baseline"]["version"] == 2
    assert (await runs.read(handing.database, made["run"]) or {})["project_id"] == "shop"
    walked = await refresh_flow.advance(handing.database, made["run"], StandIn(handing.database))
    assert walked["state"] == "published" and walked["theory"]["state"] == "accepted"
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT reconciles FROM ingestion_runs WHERE run_id = %s", (uuid.UUID(made["run"]),)
            )
        ).fetchone()
    assert row is not None and str(row["reconciles"]) == displaced


# Step 3: reanalysis that resolves.

from dataclasses import replace

from relay.ingest import calls, resolutions
from relay.providers.claude import Outcome, ProviderResult
from relay.providers.stream import Terminal
from tests.integration import test_ingest_calls as standing
from tests.integration.test_ingest_behaviours import answering, cited, means  # noqa: F401


def saying(said: dict[str, Any]) -> ProviderResult:
    return ProviderResult(
        Outcome.RETURNED,
        Terminal({
            "type": "result", "subtype": "success", "is_error": False, "structured_output": said,
            "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 2},
            "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 10, "outputTokens": 2, "costUSD": 0.01}},
        }),
    )  # fmt: skip


class Reanalysing(StandIn):
    """Makes the calls through `discover` itself, with a stand-in provider: an
    architecture reply with one claim, and a behaviour reply confirming every target."""

    def __init__(self, database: Any, means: calls.Means) -> None:
        super().__init__(database)
        self.means, self.briefings = means, []  # type: ignore[var-annotated]

    async def reanalyse(
        self, run: str, stage: str, scopes: tuple[str, ...], admitted: Any
    ) -> dict[str, Any]:
        if stage == calls.STAGE:
            provider = standing.StandIn(answering([cited("again", CODE)], None))
            done = await calls.discover(
                self.database, provider, replace(self.means, stage=calls.STAGE), project="shop",
                run=run, scopes=scopes, admitted=admitted, planned=True,
            )  # fmt: skip
        else:
            found = await runs.read(self.database, run)
            async with self.database.connection() as connection:
                targets = await resolutions.targets_for(connection, found, scopes, "claude", ())
            said = {
                "claims": [cited("adds-now", TEST)], "behaviours": [],
                "resolutions": [{"target": each["target"], "action": "confirm", "rests_on": ["adds-now"]}
                                for each in targets["given"]],
            }  # fmt: skip
            provider = standing.StandIn(saying(said))
            done = await calls.discover(
                self.database, provider, self.means, project="shop", run=run, scopes=scopes,
                admitted=admitted, planned=True,
            )  # fmt: skip
            self.briefings.append(provider.requests[0].briefing)
        self.calls.append((stage, scopes))
        return done


async def test_a_stale_part_is_confirmed_by_a_reply_and_takes_effect_when_its_stage_ends(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """AC-08 whole: changed evidence, the part it held up, reanalysed, published.
    I-8-R2.4, I-8-R3.1, I-8-R3.2, I-8-R3.4, I-8-R3.6."""
    await standing.allowed(handing.database, handing.identity)
    first = await calls.discover(
        handing.database,
        standing.StandIn(answering([cited("adds", TEST)], [behaviour("vat", [part("VAT is added.", "adds")])])),
        means, project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert first["state"] == "applied", first
    await accepted_after(handing)

    (shop / "billing" / "tests" / "test_vat.py").write_text("def test_vat_is_added():\n    pass\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    await standing.allowed(handing.database, run)
    async with handing.database.connection() as connection:
        found = await runs.read_in(connection, run)
        before = await resolutions.targets_for(connection, found, ("billing",), "claude", ())
    [target] = before["given"]
    assert target["words"] == "VAT is added." and target["origins"] == [first["call"]]
    # Carried where the baseline had them: parts keep their positions.
    baseline_view = await calls.behaviours_of(handing.database, handing.identity)
    carried_view = await calls.behaviours_of(handing.database, run)
    assert [
        (p["kind"], p["position"], p["text"])
        for b in carried_view["view"]["behaviours"]
        for p in b["parts"]
    ] == [
        (p["kind"], p["position"], p["text"])
        for b in baseline_view["view"]["behaviours"]
        for p in b["parts"]
    ]

    doer = Reanalysing(handing.database, means)
    walked = await refresh_flow.advance(handing.database, run, doer)
    assert walked["state"] == "published", walked
    assert "target `" in doer.briefings[0] and "VAT is added." in doer.briefings[0]
    # The part rests on the new claim, and says it was changed by a refresh, unreviewed.
    view = await calls.behaviours_of(handing.database, run)
    [vat] = [each for each in view["view"]["behaviours"] if each["key"] == "vat"]
    outcome = next(each for each in vat["parts"] if each["kind"] == "outcome")
    keys = {
        each["claim"]: each["key"]
        for each in claims.shown(await claims.read(handing.database, run))
    }
    assert [keys[c["claim"]] for c in outcome["claims"]] == ["adds-now"]
    assert outcome["resolution"]["action"] == "confirm" and outcome["resolution"][
        "reviewed"
    ].startswith("unreviewed")
    # The call that resolved it holds, in its record, what it was given and where from.
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT targets FROM ingest_calls WHERE run_id = %s AND stage = 'behaviour'",
                (uuid.UUID(run),),
            )
        ).fetchone()
    assert row is not None and row["targets"]["given"][0]["origins"] == [first["call"]]
    # What the resolving call returns drew on what its target's author was supplied: both
    # disclosure rules count those files as its own (I-8-R3.2).
    async with handing.database.connection() as connection:
        resolving = await (
            await connection.execute(
                "SELECT call_id FROM ingest_calls WHERE run_id = %s AND stage = 'behaviour'",
                (uuid.UUID(run),),
            )
        ).fetchone()
        supplied_first = {
            each["path"] for each in await (
                await connection.execute(
                    "SELECT path FROM ingest_call_files WHERE call_id = %s AND given", (uuid.UUID(first["call"]),)
                )
            ).fetchall()
        }  # fmt: skip
        from relay.ingest import understanding

        rule = await understanding.rule_of(connection, await runs.read_in(connection, run), ())
    assert resolving is not None and supplied_first
    assert supplied_first <= {path for path, _ in rule._scopes[resolving["call_id"]]}
    stored = await accepted(handing)
    assert stored is not None and stored["version"] == 2


async def test_two_replies_about_one_record_contest_it_until_the_owner_chooses(
    handing: Handing, shop: Path
) -> None:
    """I-8-R3.4: neither is applied; a question; the answer applies the one chosen."""
    by_key = await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        shown = {
            each["key"]: each
            for each in claims.shown(await claims._read(connection, uuid.UUID(run)))
        }
        rate = shown["rate"]["claim"]
        for call, new in (
            (uuid.uuid7(), shown["entry"]["claim"]),
            (uuid.uuid7(), shown["tested"]["claim"]),
        ):
            await connection.execute(
                "INSERT INTO ingest_resolutions (resolution_id, run_id, call_id, stage, kind, subject, "
                "subject_key, action, claims) VALUES (%s, %s, %s, 'architecture', 'claim', %s, %s, "
                "'replace', %s)",
                (uuid.uuid7(), uuid.UUID(run), call, json.dumps({"claim": rate}), f"claim:{rate}",
                 json.dumps([new])),
            )  # fmt: skip
        ended = await resolutions.end_stage(connection, found, "architecture")
    assert ended == {"applied": 0, "contested": 1}
    found = await claims.read(handing.database, run)
    [contest] = [each for each in questions.shown(found) if each["about"] == "contest"]
    async with handing.database.connection() as connection, connection.transaction():
        await questions.answer(
            connection, await claims._read(connection, uuid.UUID(run)), contest["question"],
            kind="answered", text=None, intended=shown["tested"]["claim"], held_to="no decision",
            by="product-owner",
        )  # fmt: skip
        settled = await resolutions.settle_contests(connection, await runs.read_in(connection, run))
    assert settled == 1
    after = {each["key"]: each for each in claims.shown(await claims.read(handing.database, run))}
    assert after["rate"]["impact"]["by"] == shown["tested"]["claim"]
    assert by_key


# Step 4: what the trunk's move makes stale, before any refresh.


async def test_a_change_on_the_trunk_is_stale_before_any_refresh(
    handing: Handing, shop: Path
) -> None:
    """Failure condition 13, I-8-R1.8: two pushes are one comparison; a revert is none."""
    by_key = await understood(handing)
    stored = await accepted_after(handing)
    async with handing.database.connection() as connection:
        assert (await refresh.live(connection, stored, handing.commit))["state"] == "current"
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    first = commit(shop)
    (shop / "web" / "app.ts").write_text("export const app = 2;\n")
    second = commit(shop)
    async with handing.database.connection() as connection:
        moved = await refresh.live(connection, stored, second)
    assert moved["state"] == "stale" and by_key["rate"] in moved["stale"]
    assert set(moved["changed"]) == {"billing/vat.py", WEB}
    assert by_key["app"] in moved["stale"]  # its cited line changed too
    assert first
    # Put back as it was: the same content as the theory's snapshot, so nothing changed.
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.2\n")
    (shop / "web" / "app.ts").write_text("export const app = 1;\n")
    reverted = commit(shop)
    async with handing.database.connection() as connection:
        back = await refresh.live(connection, stored, reverted)
        unknown = await refresh.live(connection, stored, "f" * 40)
        unread = await refresh.live(connection, stored, None, "the remote could not be reached")
    assert back["state"] == "current" and back["changed"] == {}
    assert unknown["state"] == "unknown" and "not available here" in unknown["why"]
    assert unread["state"] == "unknown" and unread["why"] == "the remote could not be reached"


async def test_a_turn_compares_against_the_trunk_it_observed(
    handing: Handing, shop: Path, broker: Any, runner_image: str
) -> None:
    """I-8-R2.7: the trunk moves between two pages of one turn; the turn keeps its
    observation. A path the theory does not know is counted, not named."""
    from relay.application import conversations
    from relay.ingest import approvals, understanding

    await understood(handing)
    async with handing.database.connection() as connection, connection.transaction():
        await approvals.allow(connection, "shop", "claude", 30, False, "product-owner")
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    (shop / "billing" / "new.py").write_text("NEW = 1\n")
    moved = commit(shop)
    talk = await conversations.open_conversation(handing.database, "shop")
    await conversations.begin_turn(handing.database, talk, "What changed?", "m")
    first = await understanding.supply(handing.database, "shop", talk, secrets=())
    since = first["since_accepted"]
    assert (
        since["observed_head"] == moved and since["state"] == "stale" and since["claims_stale"] >= 1
    )
    assert since["changed"] == {"billing/vat.py": "modified"} and since["changed_not_named"] == 1
    (shop / "web" / "app.ts").write_text("export const app = 3;\n")
    commit(shop)
    second = await understanding.supply(
        handing.database, "shop", talk, component="billing", secrets=()
    )
    assert second["since_accepted"]["observed_head"] == moved  # the turn's own observation


# What the first breakage pass found no test reaching.


async def test_a_changed_whole_file_a_manifest_and_relays_own_files(
    handing: Handing, shop: Path
) -> None:
    """I-8-R1.2, I-8-R1.4: a whole-file citation of a file that changed is stale; a root
    manifest makes every claim's impact unknown; a committed `.relay` file is no change."""
    by_key = await understood(handing)
    whole = handing.claim("whole", TEST, scope="billing")
    whole["evidence"] = [{k: v for k, v in whole["evidence"][0].items() if k != "lines"}]
    assert (await handing.hand_in([whole], []))["refused"] == []
    await accepted_after(handing)
    (shop / "billing" / "tests" / "test_vat.py").write_text("def test_vat():\n    assert True\n")
    (shop / "pyproject.toml").write_text("[project]\nname = 'shop'\nversion = '2'\n")
    (shop / ".relay" / "notes.txt").parent.mkdir(exist_ok=True)
    (shop / ".relay" / "notes.txt").write_text("Relay's own\n")
    git(shop, "add", "-f", ".relay/notes.txt")
    commit(shop)
    head = git(shop, "rev-parse", "HEAD")
    async with handing.database.connection() as connection:
        moved = await refresh.live(connection, (await accepted(handing)) or {}, head)
    assert ".relay/notes.txt" not in moved["changed"] and "pyproject.toml" in moved["changed"]
    done = await refreshed(handing, shop)
    assert ".relay/notes.txt" not in done["changed"]
    shown = await shown_of(handing, done["run"])
    # Cited whole, and no longer the same bytes: stale, though its first line is unchanged.
    assert shown["whole"]["lifecycle"] == "stale"
    assert shown["whole"]["citations"][0]["stale"] == refresh.LINES
    assert shown["tested"]["lifecycle"] == "current"  # line 1 of it is still line 1
    # The root's manifest: every claim still current is of unknown impact, and says why.
    assert shown["app"]["lifecycle"] == "current" and shown["app"]["impact"]["state"] == "unknown"
    assert any("configuration, manifest" in cause for cause in shown["app"]["impact"]["causes"])
    assert done["wide"] == ["."] and by_key


async def test_a_claim_whose_author_was_supplied_a_changed_file_is_of_unknown_impact(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-R1.4: supplied, not read; carried, and doubtful until reanalysed."""
    await standing.allowed(handing.database, handing.identity)
    made = await calls.discover(
        handing.database,
        standing.StandIn(answering([cited("adds", TEST)], [behaviour("vat", [part("VAT is added.", "adds")])])),
        means, project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert made["state"] == "applied"
    await accepted_after(handing)
    # A file the call was given, and its claim did not cite, changes.
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    shown = await shown_of(handing, (await refreshed(handing, shop))["run"])
    assert shown["adds"]["lifecycle"] == "current" and shown["adds"]["impact"]["state"] == "unknown"
    assert any(
        "supplied files that changed: billing/vat.py" in c
        for c in shown["adds"]["impact"]["causes"]
    )


async def test_an_operation_is_bound_once_whoever_binds_it(handing: Handing, shop: Path) -> None:
    """I-8-R2.6: a second resumer's admission is refused before anything is spent."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        await refresh_flow.make_plan(connection, found)
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
    bind = refresh_flow._binder(first["operation_id"], "call_id")
    async with handing.database.connection() as connection, connection.transaction():
        await bind(connection, uuid.uuid7())
    with pytest.raises(runs.Refused, match="taken by another command"):
        async with handing.database.connection() as connection, connection.transaction():
            await bind(connection, uuid.uuid7())


async def test_a_revision_reopens_the_parts_question_with_its_decision_kept(
    handing: Handing, shop: Path
) -> None:
    """I-8-R2.4: the owner's decision stays on its rule; the question is open again.
    I-8-B3.9: even where it was answered in this run before the revision; and only an
    answer after the revision closes it."""
    from relay.ingest import behaviours as behaviour_rules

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
        [(question, _)] = await questions.derive(
            connection, found, behaviour_rules.shown(found, claims.shown(found))
        )
        await questions.answer(
            connection, found, str(question["question_id"]), kind="answered", text="The document.",
            intended=by_key["doc"], held_to="no decision", by="product-owner",
        )  # fmt: skip
    await accepted_after(handing)
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")  # changes nothing of the part
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection, connection.transaction():
        on_run = await claims._read(connection, uuid.UUID(run))
        [asked] = questions.shown(on_run)
        await questions.answer(
            connection, on_run, asked["question"], kind="answered", text="Still the document.",
            intended=None, held_to=asked["held_to"], by="product-owner",
        )  # fmt: skip
    [answered] = questions.shown(await claims.read(handing.database, run))
    assert answered["state"] == "answered"
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        shown = {
            each["key"]: each
            for each in claims.shown(await claims._read(connection, uuid.UUID(run)))
        }
        [vat] = behaviour_rules.shown(
            await claims._read(connection, uuid.UUID(run)), list(shown.values())
        )
        outcome = next(each for each in vat["parts"] if each["kind"] == "outcome")
        await connection.execute(
            "INSERT INTO ingest_resolutions (resolution_id, run_id, call_id, stage, kind, subject, "
            "subject_key, action, text, claims) VALUES (%s, %s, %s, 'behaviour', 'part', %s, %s, "
            "'revise', 'VAT is added at 25 per cent.', %s)",
            (uuid.uuid7(), uuid.UUID(run), uuid.uuid7(),
             json.dumps({"behaviour": vat["behaviour"], "kind": "outcome", "position": outcome["position"]}),
             resolutions.target_key(vat["behaviour"], "outcome", outcome["position"]),
             json.dumps([shown["doc"]["claim"]])),
        )  # fmt: skip
        assert await resolutions.end_stage(connection, found, "behaviour") == {
            "applied": 1,
            "contested": 0,
        }
    [carried] = questions.shown(await claims.read(handing.database, run))
    assert carried["state"] == "reopened" and carried["decision"]["text"] == "Still the document."
    assert "revised by reanalysis" in carried["reopened"]["why"]
    async with handing.database.connection() as connection, connection.transaction():
        on_run = await claims._read(connection, uuid.UUID(run))
        await questions.answer(
            connection, on_run, carried["question"], kind="answered", text="The new rule.",
            intended=None, held_to=carried["held_to"], by="product-owner",
        )  # fmt: skip
    [again] = questions.shown(await claims.read(handing.database, run))
    assert again["state"] == "answered"


async def test_where_a_component_was_verified_is_shown_and_earns_nothing(
    handing: Handing, shop: Path
) -> None:
    """D-37: verification is of the commit it ran against."""
    from tests.integration.test_ingest_theory import of, ran, said
    from tests.integration.test_ingest_theory import understood as understood_billing

    await understood_billing(handing)
    for _ in range(2):
        await ran(handing, report=said(2))
    before = await accepted_after(handing)
    assert of(before["content"], "billing")["verified"]["holds"] is True
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    made = await theory.publish(handing.database, "shop", run)
    assert made["state"] == "accepted", made
    billing = of((await accepted(handing))["content"], "billing")  # type: ignore[index]
    assert billing["verified"]["holds"] is False
    assert billing["verified_at"]["snapshot"]["commit"] == handing.commit
    assert billing["verified_at"]["executions"] and billing["verified_at"]["earns"].startswith(
        "nothing at this snapshot"
    )
    # And through the next refresh: still where it was last verified (I-8-B1.12).
    (shop / "web" / "app.ts").write_text("export const app = 10;\n")
    commit(shop)
    later = (await refreshed(handing, shop))["run"]
    assert (await theory.publish(handing.database, "shop", later))["state"] == "accepted"
    billing = of((await accepted(handing))["content"], "billing")  # type: ignore[index]
    assert billing["verified_at"]["snapshot"]["commit"] == handing.commit


async def test_a_resolution_rests_on_claims_its_reply_recorded(
    handing: Handing, shop: Path
) -> None:
    """I-8-R2.4: one that rests on nothing recorded is rejected, with why."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    call = {
        "call_id": uuid.uuid7(),
        "stage": "behaviour",
        "scopes": ["billing"],
        "targets": {
            "given": [{"target": "b:outcome:1", "behaviour": "b", "kind": "outcome", "position": 1}]
        },
    }
    reply = {"claims": [], "resolutions": [
        {"target": "b:outcome:1", "action": "confirm", "rests_on": ["never-recorded"]},
        {"target": "elsewhere:outcome:1", "action": "confirm", "rests_on": []},
    ]}  # fmt: skip
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        assert await resolutions.record(connection, found, call, reply, {}) == {
            "staged": 0,
            "rejected": 2,
        }
        reasons = {
            each["subject_key"]: each["reason"]
            for each in await (
                await connection.execute("SELECT subject_key, reason FROM ingest_resolutions WHERE call_id = %s",
                                         (call["call_id"],))
            ).fetchall()
        }  # fmt: skip
    assert reasons["b:outcome:1"] == "it rests on no claim of this reply that was recorded"
    assert reasons["elsewhere:outcome:1"] == "it is not one of the parts this call was given"


# What Astra's first review of slice I-8 as built found (I-8-B1).


async def test_two_proposals_with_the_same_key_are_carried_each_in_its_own(
    handing: Handing, shop: Path
) -> None:
    """I-8-B1.1: a key is its proposal's own; the carry keeps the grouping."""
    await handing.hand_in([handing.claim("c1", CODE, [1, 1], scope="billing")], [])
    await handing.hand_in(
        [handing.claim("c1", TEST, [1, 1], scope="billing", statement="Another.")], []
    )
    await accepted_after(handing)
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")
    commit(shop)
    done = await refreshed(handing, shop)
    carried = [
        each
        for each in claims.shown(await claims.read(handing.database, done["run"]))
        if each["key"] == "c1"
    ]
    assert len(carried) == 2 and len({each["proposal"] for each in carried}) == 2


def test_a_line_is_compared_with_its_own_bytes() -> None:
    """I-8-B1.2: I-2's lines, a newline ending each; a carriage return is part of one."""
    assert refresh.span(b"a\rb\nc\n", b"a\rX\nc\n", [1, 1]) is None
    assert refresh.span(b"a\r\nc\n", b"a\nc\n", [1, 1]) is None
    assert refresh.span(b"a\nc\n", b"x\na\nc\n", [1, 2]) == [2, 3]


async def test_a_path_a_limit_left_out_is_not_deleted(handing: Handing, shop: Path) -> None:
    """I-8-B1.3: what the new run did not list is of unknown impact, never deleted."""
    by_key = await understood(handing)
    await accepted_after(handing)
    done = await refresh.start(handing.database, runs.Asked(shop, limits=inventory.Limits(files=1)))
    assert done["changed"][WEB] == "not listed"
    assert by_key["app"] in done["unknown"] and by_key["app"] not in done["stale"]
    [app] = [
        each
        for each in claims.shown(await claims.read(handing.database, done["run"]))
        if each["key"] == "app"
    ]
    assert app["lifecycle"] == "current" and app["citations"][0]["stale"] == refresh.NOT_LISTED


async def test_full_and_a_nested_scope_are_planned_as_asked(handing: Handing, shop: Path) -> None:
    """I-8-B1.4: `--full` reanalyses an unchanged project; a bound inside a component is
    what of it is reanalysed."""
    await understood(handing)
    await accepted_after(handing)

    async def planned(run: str) -> list[dict[str, Any]]:
        async with handing.database.connection() as connection, connection.transaction():
            await refresh_flow.make_plan(connection, await runs.read_in(connection, run))
            return await refresh_flow.operations_of(connection, uuid.UUID(run))

    whole = await planned((await refreshed(handing, shop, full=True))["run"])
    assert whole[0]["kind"] == "reanalyse" and "billing" in whole[0]["target"]["scopes"]
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    nested = await planned((await refreshed(handing, shop, scope=("billing/tests",)))["run"])
    assert nested[0]["target"]["scopes"] == ["billing/tests"]


async def test_a_rename_to_a_sensitive_name_is_not_named_to_the_interpreter(
    handing: Handing, shop: Path
) -> None:
    """I-8-B1.5: both ends of a rename are checked; what cannot be named is counted."""
    from relay.application import conversations
    from relay.ingest import approvals, understanding

    await understood(handing)
    async with handing.database.connection() as connection, connection.transaction():
        await approvals.allow(connection, "shop", "claude", 30, False, "product-owner")
    await accepted_after(handing)
    git(shop, "mv", TEST, "billing/tests/credentials_test.py")
    commit(shop)
    talk = await conversations.open_conversation(handing.database, "shop")
    await conversations.begin_turn(handing.database, talk, "What changed?", "m")
    page = await understanding.supply(handing.database, "shop", talk, secrets=())
    since = page["since_accepted"]
    assert TEST not in since["changed"] and since["changed_not_named"] >= 1
    assert "credentials_test" not in json.dumps(page)


async def discovered_then_refreshed(handing: Handing, shop: Path, means: calls.Means) -> str:
    """A baseline whose claim and part a call made, so that their words may be given;
    then its test file changed, and a refresh of it, approved."""
    await standing.allowed(handing.database, handing.identity)
    first = await calls.discover(
        handing.database,
        standing.StandIn(answering([cited("adds", TEST)], [behaviour("vat", [part("VAT is added.", "adds")])])),
        means, project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert first["state"] == "applied", first
    await accepted_after(handing)
    (shop / "billing" / "tests" / "test_vat.py").write_text("def test_vat_is_added():\n    pass\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    await standing.allowed(handing.database, run)
    return run


async def test_a_targets_words_are_redacted_and_a_part_is_given_once(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B1.6, I-8-B1.9: what is known to be secret is masked in a part's words; a
    target given to an applied call is not given again."""
    run = await discovered_then_refreshed(handing, shop, means)
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        made = await resolutions.targets_for(
            connection, found, ("billing",), "claude", ("is added",)
        )
        [target] = made["given"]
        assert "is added" not in target["words"] and "redacted" in target["words"]
        await connection.execute(
            "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, state, scopes, "
            "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
            "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at, ended_at, "
            "targets) VALUES (%s, %s, 'shop', 'behaviour', 'r', 'applied', '[]', 'claude', 'm', '{}', "
            "1, %s, 'd', 'p', 'b', 'k', 0, clock_timestamp(), clock_timestamp(), %s)",
            (uuid.uuid7(), uuid.UUID(run), uuid.uuid7(), json.dumps(made)),
        )  # fmt: skip
        again = await resolutions.targets_for(connection, found, ("billing",), "claude", ())
    assert again["given"] == [] and again["deferred"] == []


async def test_a_stage_ends_with_its_last_call_or_not_at_all(
    handing: Handing, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-8-B1.9: a crash while a stage ends leaves the operation undone, and a resumer
    ends it."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    ending = resolutions.end_stage

    async def lost(*_: Any) -> Any:
        raise RuntimeError("lost while the stage ended")

    monkeypatch.setattr(resolutions, "end_stage", lost)
    with pytest.raises(RuntimeError):
        await refresh_flow.advance(handing.database, run, StandIn(handing.database))
    async with handing.database.connection() as connection:
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert first["state"] == "planned" and first["call_id"] is not None
    monkeypatch.setattr(resolutions, "end_stage", ending)
    resumer = StandIn(handing.database)
    walked = await refresh_flow.advance(handing.database, run, resumer)
    assert walked["state"] == "published" and resumer.calls[0][0] == "behaviour"


async def test_a_resolution_needs_a_claim_with_evidence(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B1.10: an uncited claim confirms, revises or retires nothing; and an
    architecture call is told which claims it may replace."""
    run = await discovered_then_refreshed(handing, shop, means)
    found_run = await runs.read(handing.database, run)
    assert found_run is not None
    on_new = Handing(handing.database, run, found_run["commit_hash"], handing.content)
    receipt = await on_new.hand_in([on_new.claim("bare", scope="billing")], [])
    [bare] = receipt["recorded"]
    call = {"call_id": uuid.uuid7(), "stage": "behaviour", "scopes": ["billing"],
            "targets": {"given": [{"target": "b:outcome:1", "behaviour": "b", "kind": "outcome",
                                   "position": 1}]}}  # fmt: skip
    reply = {"claims": [], "resolutions": [
        {"target": "b:outcome:1", "action": "retire", "rests_on": ["bare"]}]}  # fmt: skip
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        assert await resolutions.record(
            connection, found, call, reply, {"bare": bare["claim"]}
        ) == {
            "staged": 0,
            "rejected": 1,
        }
        given = await resolutions.targets_for(
            connection, found, ("billing",), "claude", (), "architecture"
        )
    assert given["given"] == [] and [each["statement"] for each in given["claims"]]
    assert "`addresses`" in resolutions.claims_section(given["claims"])


async def test_reconciliation_is_onto_the_displaced_runs_own_snapshot(
    handing: Handing, shop: Path
) -> None:
    """I-8-B1.11: what was pinned, path for path, or nothing is recorded."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    displaced = await runs.read(handing.database, (await refreshed(handing, shop))["run"])
    assert displaced is not None
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")
    commit(shop)
    with pytest.raises(runs.Refused, match="is not that snapshot now"):
        await refresh.start(handing.database, runs.Asked(shop), full=True, expect=displaced)


async def test_what_a_refresh_superseded_stays_superseded_through_the_next(
    handing: Handing, shop: Path
) -> None:
    """I-8-B1.12: A to B to C; a superseded claim is never current again."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    second = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, second)
        shown = {
            each["key"]: each
            for each in claims.shown(await claims._read(connection, uuid.UUID(second)))
        }
        await connection.execute(
            "INSERT INTO ingest_resolutions (resolution_id, run_id, call_id, stage, kind, subject, "
            "subject_key, action, claims) VALUES (%s, %s, %s, 'architecture', 'claim', %s, %s, "
            "'replace', %s)",
            (uuid.uuid7(), uuid.UUID(second), uuid.uuid7(), json.dumps({"claim": shown["rate"]["claim"]}),
             f"claim:{shown['rate']['claim']}", json.dumps([shown["entry"]["claim"]])),
        )  # fmt: skip
        await resolutions.end_stage(connection, found, "architecture")
    assert (await theory.publish(handing.database, "shop", second))["state"] == "accepted"
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")
    commit(shop)
    third = await shown_of(handing, (await refreshed(handing, shop))["run"])
    assert third["rate"]["lifecycle"] == "stale"
    assert third["rate"]["impact"]["state"] == "superseded"
    assert third["rate"]["impact"]["by"] == third["entry"]["claim"]


async def test_a_proposal_added_after_publication_is_not_carried(
    handing: Handing, shop: Path
) -> None:
    """I-8-B1.13: what is carried is what the accepted theory shows."""
    from relay.ingest import verify

    await understood(handing)
    await accepted_after(handing)
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, handing.identity)
        later, _ = await verify.propose_in(
            connection, found, verify.export_of(found), ["true"], ".", "operator"
        )
    (shop / "web" / "app.ts").write_text("export const app = 9;\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT count(*) AS n FROM ingest_verify_proposals WHERE run_id = %s AND carried_from = %s",
                (uuid.UUID(run), later["proposal_id"]),
            )
        ).fetchone()
    assert row is not None and row["n"] == 0


class LostAfterTheReview(Reanalysing):
    """Makes the review, bound in the transaction that creates it, and is lost before the
    workflow says so."""

    made: uuid.UUID | None = None

    async def review(self, run: str, claims_chosen: list[str], created: Any) -> dict[str, Any]:
        self.made = uuid.uuid7()
        async with self.database.connection() as connection, connection.transaction():
            await connection.execute(
                "INSERT INTO ingest_reviews (review_id, run_id, project_id, round_cap, requirement, "
                "claims, made_by) VALUES (%s, %s, 'shop', 1, 'required', %s, 'test')",
                (self.made, uuid.UUID(run), json.dumps(claims_chosen)),
            )
            await created(connection, self.made)
        raise RuntimeError("lost after the review was made")


async def test_a_review_is_made_once_and_waited_for(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B1.8, I-8-B2.3: bound where it is created, a review is never started again,
    and the refresh does not go past it until its first round has a verdict."""
    run = await discovered_then_refreshed(handing, shop, means)
    lost = LostAfterTheReview(handing.database, means)
    with pytest.raises(RuntimeError):
        await refresh_flow.advance(handing.database, run, lost)
    resumer = Reanalysing(handing.database, means)
    waiting = await refresh_flow.advance(handing.database, run, resumer)
    assert waiting["state"] == "stopped" and "has no verdict yet" in waiting["why"]
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_reviews SET state = 'ended', ended_as = 'settled' WHERE review_id = %s",
            (lost.made,),
        )
    walked = await refresh_flow.advance(handing.database, run, resumer)
    assert walked["state"] == "published", walked
    assert resumer.reviews == [] and resumer.calls == []


# What Astra's second review of slice I-8 as built found (I-8-B2).


async def test_a_predecessors_words_keep_where_they_came_from(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B2.1: a claim given to be addressed carries its author's call, and what a
    call that was given it returns draws on that call's files."""
    run = await discovered_then_refreshed(handing, shop, means)
    async with handing.database.connection() as connection:
        [author] = await (
            await connection.execute(
                "SELECT call_id FROM ingest_calls WHERE run_id = %s", (uuid.UUID(handing.identity),)
            )
        ).fetchall()
        found = await runs.read_in(connection, run)
        given = await resolutions.targets_for(
            connection, found, ("billing",), "claude", (), "architecture"
        )
        later = uuid.uuid7()
        await connection.execute(
            "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, state, scopes, "
            "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
            "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at, ended_at, "
            "targets) VALUES (%s, %s, 'shop', 'architecture', 'r', 'applied', '[]', 'claude', 'm', '{}', "
            "1, %s, 'd', 'p', 'b', 'k', 0, clock_timestamp(), clock_timestamp(), %s)",
            (later, uuid.UUID(run), uuid.uuid7(), json.dumps(given)),
        )  # fmt: skip
        drawn = await resolutions._origins_of(connection, {str(later)})
    assert [each["origins"] for each in given["claims"]] == [[str(author["call_id"])]]
    assert str(author["call_id"]) in drawn


async def test_a_name_holding_a_known_secret_is_not_named(handing: Handing, shop: Path) -> None:
    """I-8-B2.2: the redactor is asked of both names of a rename."""
    from relay.application import conversations
    from relay.ingest import approvals, understanding

    await understood(handing)
    async with handing.database.connection() as connection, connection.transaction():
        await approvals.allow(connection, "shop", "claude", 30, False, "product-owner")
    await accepted_after(handing)
    git(shop, "mv", TEST, "billing/tests/test_Zq7SyntheticValue9.py")
    commit(shop)
    talk = await conversations.open_conversation(handing.database, "shop")
    await conversations.begin_turn(handing.database, talk, "What changed?", "m")
    page = await understanding.supply(
        handing.database, "shop", talk, secrets=("Zq7SyntheticValue9",)
    )
    assert "Zq7SyntheticValue9" not in json.dumps(page)
    assert page["since_accepted"]["changed_not_named"] >= 1


class ReservedAndLost(StandIn):
    """Reserves an execution, bound to its operation, and returns before it has ended."""

    async def verify(self, run: str, proposal: str, reserved: Any) -> dict[str, Any]:
        async with self.database.connection() as connection, connection.transaction():
            await reserved(connection, uuid.uuid7())
        return {"execution": None, "outcome": "not known: the engine stopped answering"}


async def test_verification_is_done_only_when_its_execution_has_ended(
    handing: Handing, shop: Path
) -> None:
    """I-8-B2.4: a pending execution stops the refresh before publication."""
    from relay.ingest import verify

    await understood(handing)
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, handing.identity)
        await verify.propose_in(
            connection, found, verify.export_of(found), ["true"], "billing", "operator"
        )
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    walked = await refresh_flow.advance(handing.database, run, ReservedAndLost(handing.database))
    assert walked["state"] == "stopped" and "is not settled" in walked["why"]
    assert (await accepted(handing))["version"] == 1  # type: ignore[index]


class ApplyingAnother(StandIn):
    """The first time, settles a call that was waiting and returns it, as `discover` does
    with a reply left from an earlier command; then makes its own."""

    async def reanalyse(
        self, run: str, stage: str, scopes: tuple[str, ...], admitted: Any
    ) -> dict[str, Any]:
        if not self.calls:
            self.calls.append(("waiting", ()))
            return {"state": "applied", "call": str(uuid.uuid7())}
        return await super().reanalyse(run, stage, scopes, admitted)


async def test_a_waiting_reply_settled_on_the_way_does_not_complete_the_operation(
    handing: Handing, shop: Path
) -> None:
    """I-8-B2.5: the operation is done by its own call."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    doer = ApplyingAnother(handing.database)
    walked = await refresh_flow.advance(handing.database, run, doer)
    assert walked["state"] == "published"
    async with handing.database.connection() as connection:
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert first["outcome"]["call"] == str(first["call_id"])
    assert [stage for stage, _ in doer.calls] == ["waiting", "architecture", "behaviour"]


async def test_a_stage_is_completed_once_whoever_completes_it(handing: Handing, shop: Path) -> None:
    """I-8-B2.6: two completions of one applied call plan one deferred successor.
    I-8-B3.2: the one that lost reads the plan again, so it walks the successor too."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    async with handing.database.connection() as connection, connection.transaction():
        await refresh_flow.make_plan(connection, await runs.read_in(connection, run))
        [first, *_] = await refresh_flow.operations_of(connection, uuid.UUID(run))
        call = uuid.uuid7()
        await connection.execute(
            "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, state, scopes, "
            "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
            "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at, ended_at, "
            "targets) VALUES (%s, %s, 'shop', 'architecture', 'r', 'applied', '[]', 'claude', 'm', '{}', "
            "1, %s, 'd', 'p', 'b', 'k', 0, clock_timestamp(), clock_timestamp(), %s)",
            (call, uuid.UUID(run), uuid.uuid7(), json.dumps({"given": [], "claims": [], "deferred": ["claim:x"]})),
        )  # fmt: skip
        # Bound to its operation, as the plan binds it (I-10-B3.12).
        await connection.execute(
            "UPDATE ingest_refresh_operations SET call_id = %s WHERE operation_id = %s",
            (call, first["operation_id"]),
        )
    outcome = {"call": str(call), "state": "applied"}
    assert await refresh_flow._after_stage(handing.database, run, first, str(call), outcome) is True
    assert await refresh_flow._after_stage(handing.database, run, first, str(call), outcome) is True
    async with handing.database.connection() as connection:
        after = await refresh_flow.operations_of(connection, uuid.UUID(run))
    assert sum(1 for each in after if each["target"].get("deferred_from")) == 1


async def test_a_replayed_publication_says_what_is_accepted_now(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-8-B2.7: version 2 was this refresh's; version 3 is accepted now."""
    from tests.integration.person import with_no_terminal

    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    first = await refresh_flow.advance(handing.database, run, StandIn(handing.database))
    assert first["state"] == "published" and first["theory"]["version"] == 2
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    assert (await theory.publish(handing.database, "shop", other))["version"] == 3
    replayed = await refresh_flow.advance(handing.database, run, StandIn(handing.database))
    assert replayed["state"] == "accepted" and replayed["theory"]["version"] == 2
    assert replayed["theory"]["accepted_now"]["version"] == 3


async def test_what_one_run_could_not_list_is_compared_again_by_the_next(
    handing: Handing, shop: Path
) -> None:
    """I-8-B2.8: not being listed was never a change."""
    by_key = await understood(handing)
    await accepted_after(handing)
    capped = await refresh.start(
        handing.database, runs.Asked(shop, limits=inventory.Limits(files=1))
    )
    assert by_key["app"] in capped["unknown"]
    assert (await theory.publish(handing.database, "shop", capped["run"]))["state"] == "accepted"
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    again = await shown_of(handing, (await refreshed(handing, shop))["run"])
    assert (again["app"]["lifecycle"], again["app"]["impact"]) == ("current", None)
    assert again["app"]["citations"][0]["stale"] is None


async def test_history_and_current_evidence_of_the_same_bytes_are_apart(
    handing: Handing, shop: Path
) -> None:
    """I-8-B2.9: a claim checked now does not inherit an old citation's staleness."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    second = (await refreshed(handing, shop))["run"]
    assert (await theory.publish(handing.database, "shop", second))["state"] == "accepted"
    git(shop, "checkout", "HEAD~1", "--", "billing/vat.py")
    back = commit(shop)
    third = (await refreshed(handing, shop))["run"]
    on_third = Handing(handing.database, third, back, handing.content)
    receipt = await on_third.hand_in([on_third.claim("fresh", CODE, [2, 2], scope="billing")], [])
    assert receipt["refused"] == [], receipt["refused"]
    shown = await shown_of(handing, third)
    assert shown["fresh"]["citations"][0]["stale"] is None
    assert shown["rate"]["lifecycle"] == "stale" and shown["rate"]["citations"][0]["stale"]


async def test_a_dirty_dry_run_finds_what_the_refresh_finds(handing: Handing, shop: Path) -> None:
    """I-8-B2.12: the preview compares the working bytes it read."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("# VAT\n" + (shop / "billing" / "vat.py").read_text())
    asked = runs.Asked(shop, include_dirty=True)
    preview = await refresh.start(handing.database, asked, dry_run=True)
    real = await refresh.start(handing.database, asked)
    assert (preview["stale"], preview["unknown"]) == (real["stale"], real["unknown"])
    assert preview["stale"] == []


def test_targets_are_chosen_whole_within_a_briefings_share() -> None:
    """I-8-B2.13: forty long statements do not make a briefing too large to send."""
    many = [
        {"target": f"claim:{n}", "claim": str(n), "kind": "behaviour", "scope": "billing",
         "statement": "x" * 1800, "state": "stale", "origins": []}
        for n in range(40)
    ]  # fmt: skip
    chosen = resolutions._fitting(many, resolutions.claims_section)
    assert 0 < len(chosen) < 40
    assert len(resolutions.claims_section(chosen).encode()) <= resolutions.BUDGET


async def test_a_path_the_baseline_left_out_is_newly_listed_and_changes_nothing(
    handing: Handing, shop: Path
) -> None:
    """I-8-B2.10: wider coverage is not a change: a configuration file the baseline did
    not list makes nothing doubtful."""
    from tests.integration.test_ingest_behaviours import SETTING

    await understood(handing)
    first = await accepted_after(handing)
    whole = await runs.read(handing.database, handing.identity)
    assert whole is not None
    capped = {**whole, "rows": [each for each in whole["rows"] if each["path"] != SETTING],
              "gaps": [{"directory": ".", "what": "unexamined", "reason": "a limit"}]}  # fmt: skip
    async with handing.database.connection() as connection:
        compared = await refresh.compare(connection, capped, whole, first["content"], {}, {}, {})
    assert compared["changed"][SETTING] == "newly listed" and compared["wide"] == []
    assert all(each["state"] == "current" for each in compared["claims"].values())


# What Astra's third review of slice I-8 as built found (I-8-B3).


async def test_a_call_recorded_before_origins_keeps_where_its_words_came_from(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B3.1: a claim given by a call recorded before targets carried keys and origins
    is known by its identity; its author is found through it, and one whose author
    cannot be found is unestablished."""
    from relay.ingest import understanding

    run = await discovered_then_refreshed(handing, shop, means)
    async with handing.database.connection() as connection:
        [author] = await (
            await connection.execute(
                "SELECT call_id FROM ingest_calls WHERE run_id = %s", (uuid.UUID(handing.identity),)
            )
        ).fetchall()
        found = await runs.read_in(connection, run)
        [claim] = (await resolutions.targets_for(
            connection, found, ("billing",), "claude", (), "architecture"
        ))["claims"]  # fmt: skip
        older = {"given": [], "claims": [{"claim": claim["claim"], "statement": "old"}]}
        unknown = {"given": [], "claims": [{"claim": str(uuid.uuid7()), "statement": "lost"}]}
        made = []
        for targets in (older, unknown):
            made.append(uuid.uuid7())
            await connection.execute(
                "INSERT INTO ingest_calls (call_id, run_id, project_id, stage, role, state, scopes, "
                "provider, model, definition, approval_revision, boundary_pass, boundary_digest, "
                "remote_policy, briefing_digest, package_digest, package_bytes, gives_up_at, ended_at, "
                "targets) VALUES (%s, %s, 'shop', 'architecture', 'r', 'applied', '[]', 'claude', 'm', '{}', "
                "1, %s, 'd', 'p', 'b', 'k', 0, clock_timestamp(), clock_timestamp(), %s)",
                (made[-1], uuid.UUID(run), uuid.uuid7(), json.dumps(targets)),
            )  # fmt: skip
        again = await resolutions.targets_for(
            connection, found, ("billing",), "claude", (), "architecture"
        )
        drawn = await resolutions._origins_of(connection, {str(made[0])})
        lost = await resolutions._origins_of(connection, {str(made[1])})
        # A claim that call wrote: what it rests on cannot be told, so it is withheld.
        await connection.execute(
            "UPDATE ingest_claims SET origin_call = %s WHERE claim_id = %s",
            (made[1], uuid.UUID(claim["claim"])),
        )
        rule = await understanding.rule_of(connection, found, (), "claude")
    assert again["claims"] == []  # given already, by the older call
    assert str(author["call_id"]) in drawn and resolutions.UNESTABLISHED not in drawn
    assert resolutions.UNESTABLISHED in lost
    assert rule.drawn_on(made[1], []) == understanding.NOT_NOW


async def test_a_baseline_accepted_when_selected_stays_so_whatever_is_published_meanwhile(
    handing: Handing, shop: Path, shell: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-8-B3.3: the baseline and whether it is accepted are read in one snapshot."""
    from tests.integration.person import with_no_terminal

    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    read_inputs = refresh._inputs
    once: list[bool] = []

    async def published_meanwhile(connection: Any, accepted: dict[str, Any]) -> dict[str, Any]:
        made = await read_inputs(connection, accepted)
        if not once:  # publication reads them too
            once.append(True)
            assert (await theory.publish(handing.database, "shop", other))["state"] == "accepted"
        return made

    monkeypatch.setattr(refresh, "_inputs", published_meanwhile)
    run = (await refreshed(handing, shop))["run"]
    found = await runs.read(handing.database, run)
    assert found is not None and found["refresh_asked"]["was_accepted"] is True


async def test_a_change_git_established_is_one_whatever_the_baseline_listed(
    handing: Handing, shop: Path
) -> None:
    """I-8-B3.5: a configuration file the baseline left out, which Git says changed, is
    modified, and its change is wide; one the new run left out is not listed, and its
    change is wide all the same."""
    from tests.integration.test_ingest_behaviours import SETTING

    await understood(handing)
    first = await accepted_after(handing)
    whole = await runs.read(handing.database, handing.identity)
    assert whole is not None
    capped = {**whole, "rows": [each for each in whole["rows"] if each["path"] != SETTING],
              "gaps": [{"directory": ".", "what": "unexamined", "reason": "a limit"}]}  # fmt: skip
    (shop / SETTING).write_text((shop / SETTING).read_text() + "rate: 25\n")
    commit(shop)
    new = await runs.read(handing.database, (await refreshed(handing, shop))["run"])
    assert new is not None
    async with handing.database.connection() as connection:
        compared = await refresh.compare(connection, capped, new, first["content"], {}, {}, {})
    assert compared["changed"][SETTING] == "modified" and compared["wide"] != []
    assert any(each["state"] != "current" for each in compared["claims"].values())
    # And where the new run left it out: not listed, and the change still established.
    left_out = {**new, "rows": [each for each in new["rows"] if each["path"] != SETTING],
                "gaps": [{"directory": ".", "what": "unexamined", "reason": "a limit"}]}  # fmt: skip
    async with handing.database.connection() as connection:
        unlisted = await refresh.compare(connection, whole, left_out, first["content"], {}, {}, {})
    assert unlisted["changed"][SETTING] == "not listed" and unlisted["wide"] != []


async def test_what_two_runs_could_not_list_is_unknown_not_stale(
    handing: Handing, shop: Path
) -> None:
    """I-8-B3.6: a citation neither run listed, of unchanged bytes, stays of unknown
    impact through a second capped refresh."""
    by_key = await understood(handing)
    await accepted_after(handing)
    capped = runs.Asked(shop, limits=inventory.Limits(files=1))
    second = await refresh.start(handing.database, capped)
    assert by_key["app"] in second["unknown"]
    assert (await theory.publish(handing.database, "shop", second["run"]))["state"] == "accepted"
    third = await refresh.start(handing.database, capped, full=True)
    shown = await shown_of(handing, third["run"])
    assert shown["app"]["lifecycle"] != "stale" and shown["app"]["impact"] is not None
    assert shown["app"]["citations"][0]["stale"] == refresh.NOT_LISTED


async def test_the_interpreter_is_told_what_is_history(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B3.8: a claim as the Interpreter is given it says it is stale, since when, which
    citation is history and of which snapshot, and which standing is of an earlier one."""
    from relay.ingest import understanding

    run = await discovered_then_refreshed(handing, shop, means)
    assert (await theory.publish(handing.database, "shop", run))["state"] == "accepted"
    now = await accepted(handing)
    assert now is not None
    [adds] = [each for each in now["content"]["claims"] if each["lifecycle"] == "stale"]
    earlier = {"review": "r", "standing": "accepted by a reviewer", "by": "claude",
               "historical": "of the baseline, at abc"}  # fmt: skip
    async with handing.database.connection() as connection:
        rule = await understanding.rule_of(connection, now, (), "claude")
    said, _ = rule.claim(adds, [earlier])
    assert "withheld" not in said, said
    assert said["lifecycle"] == "stale" and said["impact"]["since"]["commit"] == handing.commit
    [cited] = said["citations"]
    assert cited["stale"] and cited["checked_at"]["commit"] == handing.commit
    assert said["review_standing"][0]["historical"] == "of the baseline, at abc"


async def test_two_replacements_of_one_claim_in_one_reply_replace_nothing(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-8-B3.10: which of two cited claims replaces a third is not the reply's order."""
    run = await discovered_then_refreshed(handing, shop, means)
    found_run = await runs.read(handing.database, run)
    assert found_run is not None
    on_new = Handing(handing.database, run, found_run["commit_hash"],
                     {each["path"]: each["content"] for each in found_run["rows"]})  # fmt: skip
    receipt = await on_new.hand_in(
        [on_new.claim("one", TEST, [1, 1], scope="billing"),
         on_new.claim("two", TEST, [2, 2], scope="billing")], [],
    )  # fmt: skip
    assert receipt["refused"] == [], receipt["refused"]
    recorded = {each["key"]: each["claim"] for each in receipt["recorded"]}
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        [old] = (await resolutions.targets_for(
            connection, found, ("billing",), "claude", (), "architecture"
        ))["claims"]  # fmt: skip
        call = {"call_id": uuid.uuid7(), "stage": "architecture", "scopes": ["billing"],
                "targets": {"given": [], "claims": [old]}}  # fmt: skip
        reply = {"claims": [{"key": "one", "addresses": old["claim"]},
                            {"key": "two", "addresses": old["claim"]}], "resolutions": []}  # fmt: skip
        made = await resolutions.record(connection, found, call, reply, recorded)
        row = await (
            await connection.execute(
                "SELECT state, reason FROM ingest_resolutions WHERE call_id = %s",
                (call["call_id"],),
            )
        ).fetchone()
    assert made == {"staged": 0, "rejected": 1}
    assert row is not None and row["state"] == "rejected" and "more than one" in row["reason"]


async def test_a_root_file_reanalyses_the_root_not_the_checkout(
    handing: Handing, shop: Path
) -> None:
    """I-8-B3.11: the component `.` is the root's files, never every path."""
    await understood(handing)
    await accepted_after(handing)
    (shop / "README.md").write_text("# The shop, which sells\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    doer = StandIn(handing.database)
    walked = await refresh_flow.advance(handing.database, run, doer)
    assert walked["state"] == "published", walked
    found = await runs.read(handing.database, run)
    assert found is not None and found["refresh"]["reanalysis"]["components"] == ["."]
    roots = refresh_flow.root_files(found)
    assert "README.md" in roots and all("/" not in each for each in roots)
    assert doer.calls and all(scopes == tuple(roots) for _, scopes in doer.calls)


async def test_a_snapshot_with_no_export_still_carries_what_it_knows(
    handing: Handing, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I-8-B3.12: verification unavailable at the new snapshot is said; the claims are
    carried all the same."""
    from relay.ingest import verify

    await understood(handing)
    await accepted_after(handing)
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)

    def refused(run: dict[str, Any]) -> Any:
        raise runs.Refused("there can be no export of this run: two paths are one name")

    monkeypatch.setattr(verify, "export_of", refused)
    done = await refreshed(handing, shop)
    found = await runs.read(handing.database, done["run"])
    assert found is not None and found["refresh_state"] == "carried"
    commands = found["refresh"]["carried"]["commands"]
    assert "one name" in commands["unavailable"] and commands["detected_anew"] == 0
    shown = await shown_of(handing, done["run"])
    assert shown["app"]["lifecycle"] == "current"


async def test_a_claim_the_product_owner_rejected_is_given_to_be_replaced(
    handing: Handing, shop: Path, means: calls.Means
) -> None:
    """I-9, C-6: a rejected claim, carried current, is a target of the next reanalysis of
    its component, marked rejected; its challenge stays with its lineage."""
    from relay.ingest import challenges

    await standing.allowed(handing.database, handing.identity)
    first = await calls.discover(
        handing.database, standing.StandIn(answering([cited("adds", CODE)], [])), means,
        project="shop", run=handing.identity, again=True,
    )  # fmt: skip
    assert first["state"] == "applied", first
    [adds] = [each["claim"] for each in first["receipt"]["recorded"]]
    await accepted_after(handing)
    async with handing.database.connection() as connection, connection.transaction():
        await runs._lock(connection, "shop")
        made = await challenges.make(
            connection, "shop",
            {"claim": adds, "run": handing.identity, "because": "It is wrong.",
             "cites": [f"{CODE}:1-1"], "investigate": "Look.", "settled_by": "A test.",
             "provider": None},
            "product-owner", "r1",
        )  # fmt: skip
        row = await challenges.row_of(connection, "shop", made["challenge"])
        assert await challenges.resolve(
            connection, "shop", made["challenge"], "uphold", None, challenges.as_shown(row),
            "product-owner",
        )  # fmt: skip
    # A file no author was given: the claim is current and of no unknown impact, so it is
    # given only because it was rejected.
    (shop / "NOTES.md").write_text("A new file no author was given.\n")
    commit(shop)
    run = (await refreshed(handing, shop))["run"]
    await standing.allowed(handing.database, run)
    copy = (await shown_of(handing, run))["adds"]
    assert copy["lifecycle"] == "current" and copy["rejected"] is True and not copy["impact"]
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        given = await resolutions.targets_for(connection, found, ("billing",), "claude", ())
    [target] = given["claims"]
    assert target["state"] == "rejected by the Product Owner"

    # The replacement it asks for is staged and applied, not refused as "current"
    # (I-9-B1.9): the successor is current, and the challenge stays with the predecessor.
    found_run = await runs.read(handing.database, run)
    assert found_run is not None
    on_new = Handing(handing.database, run, found_run["commit_hash"],
                     {each["path"]: each["content"] for each in found_run["rows"]})  # fmt: skip
    receipt = await on_new.hand_in([on_new.claim("better", CODE, [1, 2], scope="billing")], [])
    assert receipt["refused"] == [], receipt["refused"]
    recorded = {each["key"]: each["claim"] for each in receipt["recorded"]}
    async with handing.database.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        call = {"call_id": uuid.uuid7(), "stage": "architecture", "scopes": ["billing"],
                "targets": {"given": [], "claims": [target]}}  # fmt: skip
        reply = {"claims": [{"key": "better", "addresses": target["claim"]}], "resolutions": []}
        assert await resolutions.record(connection, found, call, reply, recorded) == {
            "staged": 1, "rejected": 0,
        }  # fmt: skip
        await resolutions.end_stage(connection, found, "architecture")
    now = await shown_of(handing, run)
    assert now["better"]["lifecycle"] == "current" and not now["better"]["rejected"]
    assert now["adds"]["lifecycle"] == "stale" and now["adds"]["rejected"] is True
    assert now["adds"]["impact"]["state"] == "superseded"
    published = await theory.publish(handing.database, "shop", run)
    assert published["state"] == "accepted", published


async def test_a_carry_supersedes_only_the_work_it_displaces(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-10, C-4, I-10-B1.5: a refresh of the accepted version supersedes what that
    version's run still owed of what the refresh reanalyses, and nothing outside it; a
    comparison with an older publication supersedes nothing."""
    from relay.ingest import calls
    from tests.integration.person import with_no_terminal

    await understood(handing)
    await accepted_after(handing)

    async def owed(run: str, component: str) -> None:
        async with handing.database.connection() as connection:
            await connection.execute(
                "INSERT INTO ingest_operations (operation_id, run_id, project_id, kind, key, state, "
                "why, selection) VALUES (%s, %s, 'shop', 'discovery', %s, 'requested', "
                "'no allowance', %s)",
                (uuid.uuid7(), uuid.UUID(run), f"behaviour:{component}", json.dumps([component])),
            )

    async def state_of(run: str, component: str = "billing") -> dict[str, Any]:
        async with handing.database.connection() as connection:
            row = await (
                await connection.execute(
                    "SELECT * FROM ingest_operations WHERE run_id = %s AND key = %s",
                    (uuid.UUID(run), f"behaviour:{component}"),
                )
            ).fetchone()
        assert row is not None
        return dict(row)

    await owed(handing.identity, "billing")
    # Version 2 is of a later commit, so that `--since` can name version 1's alone.
    (shop / "NOTES.txt").write_text("notes\n")
    commit(shop)
    other = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    assert (await theory.publish(handing.database, "shop", other))["version"] == 2
    await owed(other, "billing")
    await owed(other, "deploy")
    (shop / "billing" / "vat.py").write_text("def vat(net):\n    return net * 1.25\n")
    commit(shop)
    # From version 1, no longer the accepted one: a comparison, which displaces nothing.
    await refreshed(handing, shop, since=handing.commit[:12])
    assert (await state_of(handing.identity))["state"] == "requested"
    assert (await state_of(other))["state"] == "requested"
    # From version 2, the accepted one: its run's owed work of billing is this
    # refresh's now; its work of a component the refresh does not reanalyse is not.
    done = await refreshed(handing, shop)
    displaced = await state_of(other)
    assert displaced["state"] == "superseded" and str(displaced["superseded_by"]) == done["run"]
    assert (await state_of(other, "deploy"))["state"] == "requested"
    assert (await state_of(handing.identity))["state"] == "requested"
    with pytest.raises(runs.Refused, match="superseded"):
        calls._may_attempt(displaced, None)


def test_a_carry_displaces_only_what_its_plan_asks_a_model_for() -> None:
    """I-10-B2.11: the root component is the root's files, not every directory without
    a slash; and a discovery of the whole run is displaced only by a refresh of it."""
    from relay.ingest import refresh, refresh_flow

    roots = ["README.md"]
    root = refresh_flow.as_selectors(["."], roots)
    assert not refresh.displaces(root, False, ["web"])
    assert refresh.displaces(root, False, ["README.md"])
    assert refresh.displaces(refresh_flow.as_selectors([".", "web"], roots), False, ["web/app"])
    assert not refresh.displaces(("billing",), False, [])
    assert refresh.displaces(("billing",), True, [])

    # I-10-B3.11: a refresh of the whole run displaces every discovery, a glob among
    # them; a bounded one displaces a glob where every file it selects is reanalysed.
    paths = ("billing/app.py", "web/app.py", "web/index.html")
    assert refresh.displaces(("billing", "web"), True, ["*/app.py"], paths)
    assert refresh.displaces(("billing", "web"), False, ["*/app.py"], paths)
    assert not refresh.displaces(("billing",), False, ["*/app.py"], paths)
    assert refresh.displaces(("web",), False, ["web/*.html"], paths)
