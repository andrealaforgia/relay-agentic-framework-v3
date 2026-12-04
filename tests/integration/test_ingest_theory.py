"""Ingest, slice I-7, steps 1 to 3: the published theory, readiness by component, and the
handoff check. No model is called, and no command of the project's is run here: the
executions these tests reason about are recorded as I-5 records them."""

# ruff: noqa: F811 - the fixtures of the behaviour tests are used here, by their names
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay.ingest import claims, projections, questions, readiness, runs, theory, verify
from relay.persistence.ledger import append_event, read_events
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

PO = "product-owner"


async def publish(handing: Handing, **more: Any) -> dict[str, Any]:
    return await theory.publish(handing.database, "shop", handing.identity, **more)


async def accepted(handing: Handing) -> dict[str, Any] | None:
    async with handing.database.connection() as connection:
        return await theory.accepted_of(connection, "shop")


async def understood(handing: Handing) -> dict[str, str]:
    """A component with an interface, a dependency and a behaviour, each resting on source."""
    receipt = await handing.hand_in(
        [
            handing.claim("entry", CODE, [1, 1], kind="interface", scope="billing"),
            handing.claim("needs", CODE, [2, 2], kind="dependency", scope="billing"),
            handing.claim("adds", CODE, [1, 2], scope="billing"),
        ],
        [behaviour("vat", [part("VAT is added.", "adds")])],
    )
    return {each["key"]: each["claim"] for each in receipt["recorded"]}


def said(ran: int, **more: int) -> dict[str, Any]:
    counts = {"ran": ran, "failures": 0, "errors": 0, "skipped": 0, "expected_failures": 0,
              "unexpected_successes": 0, **more}  # fmt: skip
    return {
        "by": "unittest's own summary",
        "verdict": "FAILED" if counts["failures"] else "OK",
        "counts": counts,
    }


async def ran(
    handing: Handing, directory: str = "billing", *, exit_code: int | None = 0, report: Any = None,
    ended: str = "exited", capture: str = "complete", argv: tuple[str, ...] = ("python", "-m", "unittest"),
) -> str:  # fmt: skip
    """An execution as I-5 records one, of a command run in a directory."""
    found = await runs.read(handing.database, handing.identity)
    assert found is not None
    export = verify.export_of(found)
    execution = uuid.uuid7()
    stream = {
        "capture": capture,
        "bytes_received": 1,
        "sha256_of_bytes_received": "d",
        "text": "",
        "text_note": None,
    }
    async with handing.database.connection() as connection, connection.transaction():
        proposal, _ = await verify.propose_in(
            connection, found, export, list(argv), directory, "operator"
        )
        await connection.execute(
            "INSERT INTO ingest_verify_exports VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (
                found["run_id"],
                export.identity,
                Jsonb({each.path: each.oid for each in export.files}),
            ),
        )
        await connection.execute(
            "INSERT INTO ingest_verifications (execution_id, run_id, project_id, proposal_id, "
            "grant_revision, state, owner_host, owner_pid, owner_started, workspace, timer_container, "
            "subject_container, image, timeout_seconds, export_identity, argv, directory, policy, "
            "ended_as, facts, stdout, stderr, report, diagnostics, ended_at) VALUES (%s, %s, 'shop', %s, "
            "1, 'ended', 'h', 1, 's', 'w', 't', 's', 'image', 30, %s, %s, %s, %s, %s, %s, %s, %s, %s, '[]', "
            "clock_timestamp())",
            (execution, found["run_id"], proposal["proposal_id"], export.identity, Jsonb(list(argv)),
             directory, Jsonb({"image": "sha256:image"}), ended,
             Jsonb({"subject": {"exit_code": exit_code}, "launched": True}), Jsonb(stream), Jsonb(stream),
             None if report is None else Jsonb(report)),
        )  # fmt: skip
    return str(execution)


def of(content: dict[str, Any], component: str) -> dict[str, Any]:
    return next(
        each for each in content["readiness"]["components"] if each["component"] == component
    )


def gates(level: dict[str, Any]) -> dict[str, bool]:
    return {each["gate"]: each["holds"] for each in level["gates"]}


async def test_a_theory_is_published_whole_or_the_accepted_one_stands(
    handing: Handing, shop: Path
) -> None:
    """AC-03 through publication, failure condition 15, I-7.1, I-7-R2.3."""
    receipt = await handing.hand_in(
        [
            handing.claim("code", CODE, [2, 2], statement="VAT is 20 per cent.", scope="billing"),
            handing.claim("doc", DOC, [3, 3], statement="VAT is 25 per cent.", scope="billing",
                          relations=[{"type": "contradicts", "key": "code"}]),
        ],
        [behaviour("vat", [part("VAT is added at the rate.", "code", "doc"), part("Nothing under this.")])],
    )  # fmt: skip
    by_key = {each["key"]: each["claim"] for each in receipt["recorded"]}
    async with handing.database.connection() as connection, connection.transaction():
        found = await claims._read(connection, uuid.UUID(handing.identity))
        from relay.ingest import behaviours

        [(question, _)] = await questions.derive(
            connection, found, behaviours.shown(found, claims.shown(found))
        )
        decision = await questions.answer(
            connection, found, str(question["question_id"]), kind="answered", text="The document.",
            intended=by_key["doc"], held_to="no decision", by=PO,
        )  # fmt: skip
    assert decision is not None

    first = await publish(handing)
    assert (first["state"], first["version"], first["reasons"]) == ("accepted", 1, [])
    assert first["trunk"]["commit"] == handing.commit
    stored = await accepted(handing)
    assert stored is not None
    content = stored["content"]
    # The confirmed rule, the contrary implementation and the marker, with both claims
    # and their distinct evidence, in the stored version.
    outcome = content["behaviours"][0]["parts"][1]
    assert outcome["differs_from_a_confirmed_rule"] is True
    assert (
        outcome["intent"]["decision"] == str(decision["decision_id"])
        and outcome["intent"]["claim"] == by_key["doc"]
    )
    [pair] = outcome["a_document_says_otherwise"]
    assert pair["inferred"]["citations"] != pair["document"]["citations"]
    assert {each["claim"] for each in content["claims"]} == set(by_key.values())
    # Partial is not a failure: what is missing is said.
    identity = content["behaviours"][0]["behaviour"]
    assert content["not_known"]["parts_with_nothing_under_them"] == [
        f"{identity} stimulus 1", f"{identity} outcome 2",
    ]  # fmt: skip
    assert content["not_known"]["observed"].startswith("nothing")

    files = await theory.project_files(handing.database, "shop")
    assert files["files"] == {"theory.json": "at this version", "overview.md": "at this version"}
    written = json.loads((shop / ".relay/knowledge/theory.json").read_text())
    overview = (shop / ".relay/knowledge/overview.md").read_text()
    assert written["version"] == 1 and written["schema"] == theory.SCHEMA
    assert "the implementation differs from a rule the Product Owner confirmed" in overview
    # What each side says, and which is the rule confirmed (I-7-B1.14).
    assert 'says "VAT is 20 per cent."' in overview and 'says "VAT is 25 per cent."' in overview
    assert f"document (the rule confirmed): claim `{by_key['doc']}`" in overview
    assert (
        str(decision["decision_id"]) in overview
        and by_key["code"] in overview
        and by_key["doc"] in overview
    )
    before = (shop / ".relay/knowledge/theory.json").read_bytes()
    (shop / ".relay/knowledge/overview.md").unlink()
    assert (await theory.project_files(handing.database, "shop"))["files"][
        "overview.md"
    ] == "at this version"
    assert (shop / ".relay/knowledge/theory.json").read_bytes() == before

    # The same inputs are the same version; something of them changed is another.
    assert (await publish(handing))["theory"] == first["theory"]
    assert await count(handing.database, "ingest_theories") == 1
    await ran(handing, report=said(2))
    second = await publish(handing)
    assert (second["state"], second["version"]) == ("accepted", 2)
    await ran(handing, report=said(2))
    third = await publish(handing)
    assert third["version"] == 3 and (await publish(handing))["theory"] == third["theory"]

    # A person's edit of a projection is kept, and fails nothing.
    (shop / ".relay/knowledge/overview.md").write_text("my notes\n")
    left = await theory.project_files(handing.database, "shop")
    assert (
        "not as Relay wrote it" in left["files"]["overview.md"]
        and left["files"]["theory.json"] == "at this version"
    )
    assert (shop / ".relay/knowledge/overview.md").read_text() == "my notes\n"

    # A candidate that cannot be a theory is kept as a failed attempt, with why; the
    # accepted theory is as it was.
    await handing.hand_in([handing.claim("more", TEST, scope="billing")], [])
    failed = await publish(handing, secrets=("VAT is 25 per cent.",))
    assert (
        failed["state"] == "failed"
        and "known to be secret" in failed["reasons"][0]
        and failed["version"] is None
    )
    still = await accepted(handing)
    assert (
        still is not None
        and still["version"] == 3
        and still["theory_id"] == uuid.UUID(third["theory"])
    )
    events = [each.event_type for each in await read_events(handing.database, "shop")]
    assert (
        events.count("ingest.theory.published"),
        events.count("ingest.theory.not_accepted"),
    ) == (3, 1)


async def test_what_may_become_the_projects_accepted_theory(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-7.2, I-7-R2.3, I-7-R3.2, I-7-R3.3."""
    await understood(handing)

    async def elsewhere(project: dict[str, Any], root: str) -> dict[str, Any]:
        return {"repository": "r", "ref": "refs/heads/main", "commit": "b" * 40, "why": None}

    async def unreadable(project: dict[str, Any], root: str) -> dict[str, Any]:
        return {"repository": "r", "ref": "refs/heads/main", "commit": None, "why": "no route"}

    # The remote's trunk is elsewhere, or cannot be read: nothing is said of the trunk.
    moved = await publish(handing, observe=elsewhere)
    assert (
        moved["state"] == "trunk_not_established"
        and "and not at this run's commit" in moved["reasons"][0]
    )
    assert (await publish(handing, observe=unreadable))["state"] == "trunk_not_established"
    assert await accepted(handing) is None

    # What it was built from changes between the read and the acceptance.
    async def changed(point: str) -> None:
        if point == "built":
            await ran(handing, exit_code=1, report=said(2, failures=1))

    late = await publish(handing, hold=changed)
    assert late["state"] == "superseded" and "changed before it was accepted" in late["reasons"][0]
    assert await accepted(handing) is None
    first = await publish(handing)
    assert first["state"] == "accepted"

    # A run that is not of the trunk is a theory of its own snapshot.
    async with handing.database.connection() as connection:
        await connection.execute("UPDATE ingestion_runs SET on_trunk = false")
    await handing.hand_in([handing.claim("later", TEST, scope="billing")], [])
    off = await publish(handing)
    assert off["state"] == "not_of_the_trunk"
    assert (await accepted(handing))["theory_id"] == uuid.UUID(first["theory"])  # type: ignore[index]

    # Another theory is accepted while this one is being built.
    async with handing.database.connection() as connection:
        await connection.execute("UPDATE ingestion_runs SET on_trunk = true")

    from tests.integration.person import with_no_terminal

    later = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]

    async def overtaken(point: str) -> None:
        # Before its acceptance's lock: the remote is read under that lock.
        if point == "built":
            other = await theory.publish(handing.database, "shop", later)
            assert (other["state"], other["version"]) == ("accepted", 2)

    slow = await publish(handing, hold=overtaken)
    assert slow["state"] == "superseded" and slow["reasons"] == [
        "another theory was accepted while this was built"
    ]
    latest = await accepted(handing)
    assert latest is not None and (latest["version"], str(latest["run_id"])) == (2, later)
    # Two runs of one commit, published in the other order: the later run's stands.
    behind = await publish(handing)
    assert behind["state"] == "superseded" and behind["reasons"] == [
        "a later run of this commit is already accepted"
    ]
    assert (await accepted(handing))["version"] == 2  # type: ignore[index]


async def test_readiness_is_by_component_and_each_gate_says_what_it_rests_on(
    handing: Handing,
) -> None:
    """AC-07, I-7.4, I-7-R2.4, I-7-R2.5, I-7-R3.4, I-7-R3.5, I-7-R3.6."""
    by_key = await understood(handing)
    # Claims that earn nothing: uncited; source cited only as context; a document that supports.
    earned_nothing = await handing.hand_in(
        [
            handing.claim("guess", kind="dependency", scope="web", status="unknown"),
            {**handing.claim("aside", kind="interface", scope="web"), "status": "inferred",
             "evidence": [{"path": CODE, "lines": [1, 1], "content": handing.content[CODE],
                           "relationship": "context", "rationale": "background"}]},
            handing.claim("readme", DOC, [1, 1], kind="dependency", scope="web"),
        ],
        [],
    )  # fmt: skip
    assert earned_nothing["refused"] == [] and len(earned_nothing["recorded"]) == 3
    first = await ran(handing, report=said(2))
    content = (await accepted_after(handing))["content"]
    billing, web = of(content, "billing"), of(content, "web")
    assert billing["discovered"]["holds"] is True and web["discovered"]["holds"] is False
    assert gates(web["discovered"])["an interface of it is mapped"] is False
    assert gates(web["discovered"])["a dependency of it is mapped"] is False
    # One execution is not a baseline; and nothing says the repository is ready.
    assert (
        billing["verified"]["holds"] is False
        and "two are needed" in billing["verified"]["gates"][0]["why_not"]
    )
    assert "ready" not in {name for name in content["readiness"] if name != "components"}
    assert billing["capabilities"]["can_write_acceptance_test"] == readiness.NOT_ESTABLISHED

    second = await ran(handing, report=said(2))
    content = (await accepted_after(handing))["content"]
    billing, web = of(content, "billing"), of(content, "web")
    assert billing["verified"]["holds"] is True, billing["verified"]["gates"]
    assert billing["baseline"]["executions"] == [first, second]
    assert (
        billing["capabilities"]["can_reproduce_tests"] is True
        and web["capabilities"]["can_reproduce_tests"] is False
    )
    assert (billing["verified"]["holds"], web["verified"]["holds"]) == (True, False)
    assert gates(billing["verified"])[
        "the lines its outcomes cite were in what the baseline was run against"
    ]
    # Verified, and not maintenance-ready: no handoff check, no acknowledged integration.
    assert billing["maintenance_ready"]["holds"] is False
    assert [each["holds"] for each in billing["maintenance_ready"]["gates"]] == [False, False, True]
    assert by_key["entry"] in billing["discovered"]["gates"][1]["rests_on"]

    # Reproducible is a matter of record; whether it still runs is another.
    await ran(handing, ended="its time ran out", exit_code=None)
    content = (await accepted_after(handing))["content"]
    billing = of(content, "billing")
    assert gates(billing["verified"])["a baseline of it is reproducible"] is True
    assert gates(billing["verified"])["that baseline still runs"] is False
    assert (
        billing["verified"]["holds"] is False
        and billing["capabilities"]["can_reproduce_tests"] is False
    )


async def accepted_after(handing: Handing) -> dict[str, Any]:
    made = await publish(handing)
    assert made["state"] == "accepted", made
    stored = await accepted(handing)
    assert stored is not None
    return stored


def test_what_qualifies_as_a_baseline_and_what_does_not() -> None:
    """I-7-R2.4, I-7-R3.4: zero tests, all skipped, an unparsed exit, a timeout, and three
    that do not agree."""

    def one(number: int, report: Any, **more: Any) -> dict[str, Any]:
        return {"execution": str(number), "state": "ended", "ended": "exited", "outcome": "passed",
                "exit_code": 0, "export": "e", "image": "i", "timeout_seconds": 30, "proposal": "p",
                "enforced_policy": {"image": "sha"}, "stdout": {"capture": "complete"},
                "stderr": {"capture": "complete"}, "runner_report": report, **more}  # fmt: skip

    def history(*executions: dict[str, Any]) -> dict[str, Any]:
        return readiness.history_of({"command": "c", "executions": list(executions)})

    assert history(one(1, said(0)), one(2, said(0)))["history"] == "incomplete"
    skipped = history(one(1, said(1, skipped=1)), one(2, said(1, skipped=1)))
    assert (
        skipped["history"] == "incomplete"
        and skipped["others"][0]["why"] == "no test of it exercised code"
    )
    assert (
        readiness.exercised(
            {
                "counts": {
                    "passed": 0,
                    "failed": 0,
                    "error": 0,
                    "skipped": 3,
                    "xfailed": 1,
                    "xpassed": 0,
                }
            }
        )
        == 1
    )
    unparsed = history(one(1, said(2)), one(2, "not established"))
    assert unparsed["history"] == "incomplete" and unparsed["operable_now"] is False
    timed_out = history(
        one(1, said(2)),
        one(2, said(2), ended="its time ran out", outcome="stopped at its deadline"),
    )
    assert timed_out["history"] == "incomplete"
    differing = history(one(1, said(2)), one(2, said(2)), one(3, said(2, failures=1), exit_code=1))
    assert differing["history"] == "inconsistent"
    failing = history(
        one(1, said(2, failures=1), exit_code=1), one(2, said(2, failures=1), exit_code=1)
    )
    assert (failing["history"], failing["failing"], failing["operable_now"]) == (
        "reproducible",
        True,
        True,
    )
    other = history(
        one(1, said(2, failures=2), exit_code=1), one(2, said(2, failures=2), exit_code=1)
    )
    assert failing["key"] != other["key"]  # a different failure is another question
    assert readiness.affects("billing", "billing/vat") and readiness.affects(
        "billing/vat", "billing"
    )
    assert not readiness.affects("billing", "web") and readiness.affects(".", "web")


async def test_a_failing_baseline_counts_only_once_it_is_accepted_as_shown(
    handing: Handing,
) -> None:
    """I-7-R3.5: an answer that says it blocks; an explicit acceptance; a different failure."""
    await understood(handing)
    for _ in range(2):
        await ran(handing, exit_code=1, report=said(3, failures=1))
    content = (await accepted_after(handing))["content"]
    billing = of(content, "billing")
    assert (
        gates(billing["verified"])["a failing baseline is accepted as a known limitation"] is False
    )
    [question] = [each for each in content["questions"] if each["about"] == "baseline"]
    assert (
        question["subject"]["report"]["counts"]["failures"] == 1
        and billing["capabilities"]["requires_human_decision"]
    )

    async def answer(held_to: str, **more: Any) -> None:
        async with handing.database.connection() as connection, connection.transaction():
            found = await claims._read(connection, uuid.UUID(handing.identity))
            assert await questions.answer(
                connection, found, question["question"], held_to=held_to, by=PO,
                **{"kind": "answered", "text": None, "intended": None, **more},
            ) is not None  # fmt: skip

    await answer("no decision", text="This failure blocks maintenance.")
    billing = of((await accepted_after(handing))["content"], "billing")
    assert billing["verified"]["holds"] is False
    await answer("decision revision 1", text="Known, and tolerable.", accepts_limitation=True)
    billing = of((await accepted_after(handing))["content"], "billing")
    assert billing["verified"]["holds"] is True and billing["baseline"]["failing"] is True
    with pytest.raises(runs.Refused, match="for a question about a baseline"):
        async with handing.database.connection() as connection, connection.transaction():
            found = await claims._read(connection, uuid.UUID(handing.identity))
            other = await questions._make(
                connection, found, kind="claim", key="claim:x", subject={"claim": "x"}, prompt="p",
                reason="r", consequence="c", scopes=["web"], priority=4, by="operator",
            )  # fmt: skip
            await questions.answer(
                connection, found, str(other[0]["question_id"]), kind="answered", text="t", intended=None,
                held_to="no decision", by=PO, accepts_limitation=True,
            )  # fmt: skip
    # The failure changes: what was accepted was the other one.
    for _ in range(2):
        await ran(handing, exit_code=1, report=said(3, failures=2))
    content = (await accepted_after(handing))["content"]
    billing = of(content, "billing")
    assert billing["verified"]["holds"] is False
    # Its history now disagrees with itself: there is no baseline to accept.
    assert gates(billing["verified"])["a baseline of it is reproducible"] is False
    assert "two executions that qualify differ" in billing["verified"]["gates"][0]["why_not"]


@dataclass
class Found:
    what: str
    ok: bool
    saw: str = "seen"
    do: str = ""


def doctor_says(**failing: bool) -> list[Found]:
    names = ["the installation's settings", "Git", "Docker", "the oracle's image", "the Claude CLI",
             "the repository of shop"]  # fmt: skip
    for role in (*theory.ROLES_OF_THE_PATH, *theory.GATE_ROLES):
        names += [f"a worker for the {role}", f"the bounds of a {role}", f"the {role}'s definition"]
    return [Found(each, not failing.get(each, False)) for each in names]


async def test_maintenance_ready_needs_a_handoff_check_and_an_acknowledged_integration(
    handing: Handing,
) -> None:
    """I-7.6, I-7-R2.1, I-7-R2.2, I-7-R3.1, I-7-R3.2."""
    await understood(handing)
    for _ in range(2):
        await ran(handing, report=said(2))
    settings = {"workspaces": "/w", "image": "i"}
    # A pass with no eligible worker: a prerequisite met, and a route not established.
    without = await theory.handoff_check(
        handing.database,
        "shop",
        handing.identity,
        doctor_says(**{"a worker for the builder": True}),
        settings,
    )
    assert without["established"]["worker_route"]["established"] is False
    assert (
        without["established"]["workspace"]["established"] is True
        and "only an acknowledged push" in without["integration"]
    )
    billing = of((await accepted_after(handing))["content"], "billing")
    assert (
        billing["maintenance_ready"]["holds"] is False
        and billing["capabilities"]["can_build"] is False
    )
    assert "worker route" in billing["maintenance_ready"]["gates"][0]["why_not"]

    check = await theory.handoff_check(
        handing.database, "shop", handing.identity, doctor_says(), settings
    )
    assert all(each["established"] for each in check["established"].values())
    assert check["remote_commit"] == handing.commit
    # The trunk can be read, and nothing says this installation may push to it: a
    # revision that was only found on the trunk after a refusal shows no permission.
    async with handing.database.connection() as connection, connection.transaction():
        await append_event(connection, "shop", "behaviour.integrated", subject_id="B1",
                           payload={"revision": "r", "trunk": "main", "push_acknowledged": False})  # fmt: skip
    billing = of((await accepted_after(handing))["content"], "billing")
    assert billing["verified"]["holds"] is True and billing["capabilities"]["can_build"] is True
    assert (
        billing["capabilities"]["can_integrate"] is False
        and billing["maintenance_ready"]["holds"] is False
    )
    assert (
        "the first feature's integration will establish it"
        in billing["maintenance_ready"]["gates"][1]["why_not"]
    )
    # A push the remote acknowledged does.
    async with handing.database.connection() as connection, connection.transaction():
        await append_event(connection, "shop", "behaviour.integrated", subject_id="B2",
                           payload={"revision": "r2", "trunk": "main", "push_acknowledged": True})  # fmt: skip
    stored = await accepted_after(handing)
    billing, web = of(stored["content"], "billing"), of(stored["content"], "web")
    assert (
        billing["maintenance_ready"]["holds"] is True
        and billing["capabilities"]["can_integrate"] is True
    )
    assert web["maintenance_ready"]["holds"] is False  # by component, never the repository

    # As assessed, and whether that still applies: read now, written nowhere.
    observed = {"repository": "r", "ref": "refs/heads/main", "commit": handing.commit, "why": None}
    now = await theory.applies_now(
        handing.database, stored, observed=observed, configuration=settings, worker_route_now=True
    )
    assert now["applies"] == "yes"
    rows = await count(handing.database, "ingest_theories")
    changed = await theory.applies_now(
        handing.database,
        stored,
        observed=observed,
        configuration={**settings, "image": "j"},
        worker_route_now=True,
    )
    assert (changed["applies"], changed["the_configuration_is_unchanged"]) == ("no", "no")
    moved = await theory.applies_now(
        handing.database,
        stored,
        observed={**observed, "commit": "b" * 40},
        configuration=settings,
        worker_route_now=True,
    )
    assert (moved["applies"], moved["the_trunk_is_at_its_commit"]) == ("no", "no")
    unknown = await theory.applies_now(
        handing.database,
        stored,
        observed={**observed, "commit": None},
        configuration=settings,
        worker_route_now=True,
    )
    assert unknown["applies"] == "not known"
    assert (
        await theory.applies_now(
            handing.database,
            stored,
            observed=observed,
            configuration=settings,
            worker_route_now=False,
        )
    )["applies"] == "no"
    # A day and a minute later, with nothing written in between.
    from datetime import datetime, timedelta

    good_until = stored["content"]["readiness"]["handoff_check"]["valid_until"]
    late = await theory.applies_now(
        handing.database, stored, observed=observed, configuration=settings, worker_route_now=True,
        at=datetime.fromisoformat(good_until) + timedelta(minutes=1),
    )  # fmt: skip
    assert (late["applies"], late["its_handoff_check_is_in_time"]) == ("no", "no")
    # The stored assessment says what it said; nothing was written to find that out.
    assert of(stored["content"], "billing")["maintenance_ready"]["holds"] is True
    assert await count(handing.database, "ingest_theories") == rows
    # A later check that failed: the earlier assessment no longer applies either.
    await theory.handoff_check(
        handing.database, "shop", handing.identity, doctor_says(Docker=True), settings
    )
    newer = await theory.applies_now(
        handing.database, stored, observed=observed, configuration=settings, worker_route_now=True
    )
    assert newer["its_handoff_check_is_the_latest"] == "no"


async def test_publishing_readiness_and_the_handoff_check_through_the_commands(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """As an operator runs them, each a process of its own."""
    from tests.ingest_repository import make_repository
    from tests.ingest_repository import run as git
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
        {each["path"]: each["content"] for each in found["rows"]},
    )
    await understood(mine)

    assert (
        with_no_terminal(["ingest", "readiness"], shell, root).code == 2
    )  # nothing is accepted yet
    assert with_no_terminal(["ingest", "publish", "extra"], shell, root).code == 2
    published = with_no_terminal(["ingest", "publish"], shell, root)
    assert published.code == 0, published.printed
    assert "theory version 1 of shop is accepted" in published.printed
    assert ".relay/knowledge/theory.json: at this version" in published.printed
    assert json.loads((root / ".relay/knowledge/theory.json").read_text())["version"] == 1
    again = json.loads(with_no_terminal(["ingest", "publish", "--json"], shell, root).out)
    assert (again["state"], again["version"]) == ("accepted", 1)

    shown = with_no_terminal(["ingest", "readiness"], shell, root)
    assert shown.code == 0 and "Nothing here says the repository is ready" in shown.printed
    assert (
        "billing:" in shown.printed
        and "DOES NOT HOLD: a baseline of it is reproducible" in shown.printed
    )
    assert "Does that assessment still apply?" in shown.printed
    one = json.loads(
        with_no_terminal(
            ["ingest", "readiness", "--component", "billing", "--json"], shell, root
        ).out
    )
    assert [each["component"] for each in one["components"]] == ["billing"]
    assert (
        one["components"][0]["discovered"]["holds"] is True
        and one["applies_now"]["the_trunk_is_at_its_commit"] == "yes"
    )
    assert (
        with_no_terminal(["ingest", "readiness", "--component", "nowhere"], shell, root).code == 2
    )

    # The handoff check changes nothing, and says what it could not establish.
    before = git(root, "rev-parse", "HEAD")
    checked = with_no_terminal(["ingest", "handoff-check"], shell, root)
    assert checked.code == 0, checked.printed
    assert (
        "NOT established" in checked.printed
        and "Nothing was committed, pushed or started" in checked.printed
    )
    assert "integration: not established by this check" in checked.printed
    assert (
        git(root, "rev-parse", "HEAD") == before
        and git(root, "status", "--porcelain", "--untracked-files=no") == ""
    )
    assert await count(database, "ingest_handoff_checks") == 1
    # It is one of what a theory rests on: published again, it is another version.
    newer = json.loads(with_no_terminal(["ingest", "publish", "--json"], shell, root).out)
    assert (newer["state"], newer["version"]) == ("accepted", 2)


async def test_what_the_first_review_of_the_built_slice_found(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-7-B1.3 to I-7-B1.6, I-7-B1.8 to I-7-B1.10, I-7-B1.12, I-7-B1.14."""
    from tests.integration.person import with_no_terminal

    by_key = await understood(handing)
    first = await accepted_after(handing)

    # B1.3: the files go to the accepted run's checkout, wherever the command is run.
    (shop / "billing" / "deeper").mkdir()
    published = with_no_terminal(
        ["ingest", "publish", "--run", handing.identity], shell, shop / "billing"
    )
    assert published.code == 0, published.printed
    assert (shop / ".relay/knowledge/theory.json").exists()
    assert not (shop / "billing" / ".relay").exists()
    elsewhere = await theory.project_files(handing.database, "shop")
    assert elsewhere["in"] == str(shop) and elsewhere["files"]["theory.json"] == "at this version"

    # B1.4: a slower writer reads the pointer under the lock it writes under: version 2
    # accepted and written meanwhile is what stays.
    await ran(handing, report=said(2))

    async def overtaken(point: str) -> None:
        await publish(handing)  # accepts version 2; its own files are written next
        assert (await theory.project_files(handing.database, "shop"))["version"] == 2

    slow = await theory.project_files(handing.database, "shop", hold=overtaken)
    assert slow["version"] == 2
    assert json.loads((shop / ".relay/knowledge/theory.json").read_text())["version"] == 2

    # B1.5: what validation refuses now is not written, and the failed attempt keeps none of it.
    statement = "Statement of adds."
    refused = await publish(handing, secrets=(statement,))
    assert refused["state"] == "failed" and "known to be secret" in refused["reasons"][0]
    (shop / ".relay/knowledge/theory.json").unlink()
    kept = await theory.project_files(handing.database, "shop", (statement,))
    assert kept["files"] == {} and "known to be secret" in kept["note"]
    assert not (shop / ".relay/knowledge/theory.json").exists()
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT content::text AS said FROM ingest_theories WHERE theory_id = %s",
                (uuid.UUID(refused["theory"]),),
            )
        ).fetchone()
    assert row is not None and statement not in row["said"]
    still = await accepted(handing)
    assert still is not None and still["version"] == 2

    # B1.6, B2.7: what changes under no lock a publication holds is not in the theory:
    # whether cleanup is owed changes nothing; an execution that ends makes a new version.
    async with handing.database.connection() as connection:
        await connection.execute("UPDATE ingest_verifications SET cleanup_owed = NOT cleanup_owed")
    assert (await publish(handing))["version"] == 2
    stored = await accepted(handing)
    assert stored is not None and "cleanup_owed" not in json.dumps(
        stored["content"]["verification"]
    )
    await ran(handing, report=said(2))
    assert (await publish(handing))["version"] == 3

    # B1.12: a handoff check that saw the remote's trunk elsewhere is not evidence.
    async def moved(project: dict[str, Any], root: str) -> dict[str, Any]:
        return {"repository": "r", "ref": "refs/heads/main", "commit": "b" * 40, "why": None}

    await theory.handoff_check(
        handing.database, "shop", handing.identity, doctor_says(), {}, observe=moved
    )
    billing = of((await accepted_after(handing))["content"], "billing")
    assert (
        gates(billing["maintenance_ready"])["a handoff check established every prerequisite"]
        is False
    )

    # B1.14: the overview says what each side of a conflict says.
    assert first["version"] == 1 and by_key


def test_a_root_only_project_has_a_component_and_a_conceded_claim_is_still_disputed() -> None:
    """I-7-B1.8, I-7-B1.9, I-7-B1.10."""
    assert readiness.components_of(["app.py", "test_app.py"], [{"component": "."}], []) == ["."]
    assert readiness.components_of(["app.py"], [], ["app.py"]) == ["."]
    assert readiness.components_of(["app.py", "web/x.py"], [], []) == ["web"]
    assert "challenged, and conceded by another provider (codex)".startswith(readiness.DISPUTED)

    def one(number: int, timeout: int, **more: Any) -> dict[str, Any]:
        return {"execution": str(number), "state": "ended", "ended": "exited", "outcome": "failed",
                "exit_code": 1, "export": "e", "image": "i", "timeout_seconds": timeout, "proposal": "p",
                "enforced_policy": {"image": "sha"}, "stdout": {"capture": "complete"},
                "stderr": {"capture": "complete"}, "runner_report": said(2, failures=1), **more}  # fmt: skip

    quick = readiness.history_of({"command": "c", "executions": [one(1, 5), one(2, 5)]})
    slow = readiness.history_of({"command": "c", "executions": [one(1, 300), one(2, 300)]})
    assert quick["key"] != slow["key"]


async def test_the_baseline_is_one_that_holds_whatever_order_commands_were_proposed_in(
    handing: Handing,
) -> None:
    """I-7-B1.10, I-7-B1.9: the first command's latest execution timed out, the second runs."""
    await understood(handing)
    for _ in range(2):
        await ran(handing, report=said(2))
    await ran(handing, ended="its time ran out", exit_code=None)
    for _ in range(2):
        await ran(handing, report=said(3), argv=("python", "-m", "unittest", "-v"))
    billing = of((await accepted_after(handing))["content"], "billing")
    assert gates(billing["verified"])["that baseline still runs"] is True
    assert billing["baseline"]["report"]["counts"]["ran"] == 3

    # A conceded challenge of the claim under the outcome keeps the gate from holding.
    async with handing.database.connection() as connection:
        inputs = await theory._inputs(connection, uuid.UUID(handing.identity))
    content = theory.built(inputs, datetime.now(UTC))
    under = content["behaviours"][0]["parts"][1]["claims"][0]["claim"]
    assessed = readiness.assess(
        run=inputs["run"], claims_shown=content["claims"], shown_behaviours=content["behaviours"],
        questions_shown=content["questions"],
        standing={under: [{"review": "r", "standing": "challenged, and conceded by another provider (codex)", "by": "x"}]},
        commands=inputs["commands"], exports=inputs["exports"], handoff=None, acknowledged_integration=None,
    )  # fmt: skip
    billing = next(each for each in assessed["components"] if each["component"] == "billing")
    assert gates(billing["verified"])["no claim under its outcomes is in dispute"] is False


async def test_what_the_second_review_of_the_built_slice_found(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-7-B2.4 to I-7-B2.7, I-7-B2.9 to I-7-B2.11."""
    from tests.integration.person import with_no_terminal

    await understood(handing)
    first = await accepted_after(handing)

    # B2.11: a run that is not there is refused, and nothing is recorded.
    rows = await count(handing.database, "ingest_theories")
    with pytest.raises(runs.Refused, match="has no ingestion run"):
        await theory.publish(handing.database, "shop", str(uuid.uuid7()))
    assert await count(handing.database, "ingest_theories") == rows

    # B2.4: the files are of the run whose pointer was read under the lock.
    later = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]

    async def another_accepted(point: str) -> None:
        assert (await theory.publish(handing.database, "shop", later))["state"] == "accepted"

    bound = await theory.project_files(handing.database, "shop", hold=another_accepted)
    assert bound["files"] == {} and "another run was accepted meanwhile" in bound["note"]

    # B2.5: what the rules and the rendering are is part of what a version is of; and a
    # file Relay wrote for a version in another rendering is still Relay's.
    async with handing.database.connection() as connection:
        inputs = await theory._inputs(connection, uuid.UUID(handing.identity))
    before = theory.identity_of(inputs)
    original = theory.RENDERING
    try:
        theory.RENDERING = "relay.theory-files/1"
        assert theory.identity_of(inputs) != before
    finally:
        theory.RENDERING = original
    await theory.project_files(handing.database, "shop")
    rendered_before = b"# an overview, as an earlier Relay rendered it\n"
    (shop / ".relay/knowledge/overview.md").write_bytes(rendered_before)
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_theories SET files = jsonb_set(files, '{overview.md}', to_jsonb(%s::text)) "
            "WHERE theory_id = (SELECT theory_id FROM ingest_accepted_theory WHERE project_id = 'shop')",
            (projections.digest(rendered_before),),
        )
    rendered = await theory.project_files(handing.database, "shop")
    assert rendered["files"]["overview.md"] == "at this version"
    assert (shop / ".relay/knowledge/overview.md").read_bytes() != rendered_before
    again = await theory.project_files(handing.database, "shop")
    assert again["files"]["overview.md"] == "at this version"

    # B2.6: a refusal is kept as codes; the details, which may name paths, are not kept.
    statement = "Statement of adds."
    refused = await theory.publish(handing.database, "shop", handing.identity, secrets=(statement,))
    assert (
        refused["reasons"] == ["it holds a value that is known to be secret"] and refused["details"]
    )
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT content, reasons FROM ingest_theories WHERE theory_id = %s",
                (uuid.UUID(refused["theory"]),),
            )
        ).fetchone()
    assert row is not None and set(row["content"]) == {"schema", "project", "run", "withheld"}
    events = [
        each
        for each in await read_events(handing.database, "shop")
        if each.subject_id == refused["theory"]
    ]
    assert events[0].payload["reasons"] == ["it holds a value that is known to be secret"]

    # B2.10: the same inputs read in another time zone are the same version; an instant
    # compared in another zone is the same instant.
    async with handing.database.connection() as connection:
        await connection.execute("SET TIME ZONE 'Asia/Tokyo'")
        async with connection.transaction():
            elsewhere = await theory._inputs(connection, uuid.UUID(handing.identity))
    assert theory.identity_of(elsewhere) == before
    from datetime import timedelta, timezone

    # The later run's theory is the accepted one now: its check is the one that counts.
    await theory.handoff_check(handing.database, "shop", later, doctor_says(), {})
    assert (await theory.publish(handing.database, "shop", later))["state"] == "accepted"
    stored = await accepted(handing)
    assert stored is not None
    check = stored["content"]["readiness"]["handoff_check"]
    good_until = datetime.fromisoformat(check["valid_until"])
    half_an_hour_before = (good_until - timedelta(minutes=30)).astimezone(
        timezone(timedelta(hours=1))
    )
    observed = {"repository": "r", "ref": "refs/heads/main", "commit": handing.commit, "why": None}
    timely = await theory.applies_now(
        handing.database, stored, observed=observed, configuration={}, worker_route_now=True,
        at=half_an_hour_before,
    )  # fmt: skip
    assert timely["its_handoff_check_is_in_time"] == "yes"
    assert first["version"] == 1


async def test_a_withdrawn_command_holds_nothing_up(handing: Handing) -> None:
    """I-7-B2.9: its history is kept; it is not a contrary result, and cannot be run."""
    await understood(handing)
    for _ in range(2):
        await ran(handing, report=said(2))
    await ran(handing, report=said(2), argv=("python", "-m", "pytest"))
    await ran(handing, report=said(2, failures=1), exit_code=1, argv=("python", "-m", "pytest"))
    async with handing.database.connection() as connection:
        inputs = await theory._inputs(connection, uuid.UUID(handing.identity))
    content = theory.built(inputs, datetime.now(UTC))
    assert of(content, "billing")["contrary_results"] != []

    def assessed(commands: list[dict[str, Any]]) -> dict[str, Any]:
        found = readiness.assess(
            run=inputs["run"], claims_shown=content["claims"], shown_behaviours=content["behaviours"],
            questions_shown=content["questions"], standing={}, commands=commands,
            exports=inputs["exports"], handoff=None, acknowledged_integration=None,
        )  # fmt: skip
        return next(each for each in found["components"] if each["component"] == "billing")

    withdrawn = [
        {**each, "grant": {**(each["grant"] or {}), "standing": "withdrawn", "in_force": False}}
        if each["argv"][-1] == "pytest" else each
        for each in inputs["commands"]
    ]  # fmt: skip
    billing = assessed(withdrawn)
    assert billing["contrary_results"] == []
    assert gates(billing["verified"])["no command of it gives a contrary result"] is True
    assert gates(billing["verified"])["a baseline of it is reproducible"] is True


async def test_what_the_last_review_of_the_built_slice_found(
    handing: Handing, shop: Path, shell: dict[str, str]
) -> None:
    """I-7-B3.5 to I-7-B3.8."""
    import asyncio

    from tests.integration.person import with_no_terminal

    await understood(handing)
    first = await accepted_after(handing)

    # B3.6: the digest of a new rendering is recorded before the file is replaced.
    rendered_before = b"# an overview, as an earlier Relay rendered it\n"
    (shop / ".relay/knowledge").mkdir(parents=True, exist_ok=True)
    (shop / ".relay/knowledge/overview.md").write_bytes(rendered_before)
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_theories SET files = jsonb_set(files, '{overview.md}', to_jsonb(%s::text)) "
            "WHERE theory_id = %s",
            (projections.digest(rendered_before), first["theory_id"]),
        )
    original = projections.advance

    def dies(held: int, name: str, *rest: Any) -> Any:
        if name == "overview.md":
            raise SystemExit("the process died before the file was replaced")
        return original(held, name, *rest)

    projections.advance = dies  # type: ignore[assignment]
    try:
        with pytest.raises(SystemExit):
            await theory.project_files(handing.database, "shop")
    finally:
        projections.advance = original  # type: ignore[assignment]
    async with handing.database.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT files FROM ingest_theories WHERE theory_id = %s", (first["theory_id"],)
            )
        ).fetchone()
    assert row is not None and any(key.startswith("overview.md#") for key in row["files"])

    # B3.8: an older publication replayed says which version it made, and which is accepted now.
    later = json.loads(with_no_terminal(["ingest", ".", "--json"], shell, shop).out)["run"]
    assert (await theory.publish(handing.database, "shop", later))["state"] == "accepted"
    replayed = await publish(handing)
    assert replayed["version"] == 1 and replayed["accepted_now"]["run"] == later
    told = with_no_terminal(["ingest", "publish", "--run", handing.identity], shell, shop)
    assert told.code == 8 and "the version accepted now is" in told.printed, told.printed
    # B3.5: a proposal waits for the lock a publication's acceptance holds.
    found = await runs.read(handing.database, handing.identity)
    assert found is not None
    export = verify.export_of(found)
    async with handing.database.connection() as holding, holding.transaction():
        await runs._lock(holding, "shop")

        async def propose() -> None:
            async with handing.database.connection() as connection, connection.transaction():
                await verify.propose_in(
                    connection, found, export, ["python", "-m", "pytest"], "billing", "operator"
                )

        waiting = asyncio.ensure_future(propose())
        await asyncio.sleep(1.0)
        assert not waiting.done()  # held until the publication's transaction ends
    await asyncio.wait_for(waiting, 30)


async def test_a_withdrawn_failing_command_is_not_asked_about(handing: Handing) -> None:
    """I-7-B3.7: withdrawn before the question is derived, and after."""
    await understood(handing)
    for _ in range(2):
        await ran(handing, report=said(2))
    for _ in range(2):
        await ran(handing, report=said(2, failures=1), exit_code=1, argv=("python", "-m", "pytest"))
    async with handing.database.connection() as connection:
        inputs = await theory._inputs(connection, uuid.UUID(handing.identity))
    withdrawn = [
        {**each, "grant": {**(each["grant"] or {}), "standing": "withdrawn", "in_force": False}}
        if each["argv"][-1] == "pytest" else each
        for each in inputs["commands"]
    ]  # fmt: skip
    async with handing.database.connection() as connection, connection.transaction():
        assert await theory.derive_baselines(connection, {**inputs, "commands": withdrawn}) is False
        # Derived while it was in force, then withdrawn: it holds nothing up.
        assert await theory.derive_baselines(connection, inputs) is True
    async with handing.database.connection() as connection:
        inputs = await theory._inputs(connection, uuid.UUID(handing.identity))
    content = theory.built(inputs, datetime.now(UTC))
    assert [each["about"] for each in content["questions"]].count("baseline") == 1
    withdrawn = [
        {**each, "grant": {**(each["grant"] or {}), "standing": "withdrawn", "in_force": False}}
        if each["argv"][-1] == "pytest" else each
        for each in inputs["commands"]
    ]  # fmt: skip
    found = readiness.assess(
        run=inputs["run"], claims_shown=content["claims"], shown_behaviours=content["behaviours"],
        questions_shown=content["questions"], standing={}, commands=withdrawn,
        exports=inputs["exports"], handoff=None, acknowledged_integration=None,
    )  # fmt: skip
    billing = next(each for each in found["components"] if each["component"] == "billing")
    assert billing["held_up_by"] == []


async def test_what_is_unsettled_or_written_in_another_zone_is_not_another_version(
    handing: Handing,
) -> None:
    """I-7-B2.7, I-7-B2.10: an execution that has not ended is not part of a theory, and
    an ended one's times are read in UTC whatever the session's zone."""
    await understood(handing)
    await ran(handing, report=said(2))
    first = await accepted_after(handing)
    async with handing.database.connection() as connection:
        await connection.execute("SET TIME ZONE 'Asia/Tokyo'")
        async with connection.transaction():
            elsewhere = await theory._inputs(connection, uuid.UUID(handing.identity))
    async with handing.database.connection() as connection, connection.transaction():
        here = await theory._inputs(connection, uuid.UUID(handing.identity))
    assert theory.identity_of(elsewhere) == theory.identity_of(here)
    # Another execution reserved and started, and not ended: the same version.
    execution = await ran(handing, report=said(2))
    async with handing.database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_verifications SET state = 'started', ended_at = NULL, ended_as = NULL "
            "WHERE execution_id = %s",
            (uuid.UUID(execution),),
        )
    assert (await publish(handing))["version"] == first["version"]
