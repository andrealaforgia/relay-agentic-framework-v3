"""Ingest, slice I-9: what `relay ingest status` says, and the Understanding section of the
dashboard. No model is called here."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from psycopg_pool import AsyncConnectionPool

from relay.ingest import runs
from relay.ingest import status as standing
from tests.integration.test_ingest_behaviours import Handing
from tests.integration.test_ingest_theory import understood


async def checked_out(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> tuple[Path, Path, Handing]:
    """A project with a remote, ingested and understood, through the commands."""
    from tests.ingest_repository import make_repository
    from tests.ingest_repository import run as git
    from tests.integration.person import at_a_terminal, with_no_terminal
    from tests.integration.test_commands import init
    from tests.integration.test_enrolment import PASSPHRASE

    root = make_repository(tmp_path).resolve()
    remote = tmp_path / "shop.git"
    git(tmp_path, "clone", "-q", "--bare", str(root), str(remote))
    git(root, "remote", "add", "origin", str(remote))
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
    mine.claims = await understood(mine)  # type: ignore[attr-defined]
    return root, remote, mine


async def test_status_says_the_theory_readiness_blockers_spend_and_what_comes_next(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    from tests.ingest_repository import run as git
    from tests.integration.person import with_no_terminal

    root, _, mine = await checked_out(database, shell, tmp_path)

    def status() -> dict[str, Any]:
        said = with_no_terminal(["ingest", "status", "--json"], shell, root)
        assert said.code == 0, said.printed
        return dict(json.loads(said.out))

    before = status()
    assert before["theory"] == {"accepted_now": None, "of_this_run": None}
    assert before["readiness"] == "not assessed"
    assert before["next"] == "relay ingest publish --run " + mine.identity + " --project shop"

    assert with_no_terminal(["ingest", "publish"], shell, root).code == 0
    after = status()
    assert after["theory"]["accepted_now"]["version"] == 1
    assert after["theory"]["of_this_run"] == {
        "version": 1, "state": "accepted", "why_not": [], "inputs_changed": False,
    }  # fmt: skip
    billing = next(e for e in after["readiness"]["components"] if e["component"] == "billing")
    assert billing["level"] == "discovered" and billing["next_level"] == "verified"
    assert billing["first_gate_not_held"]["gate"]
    assert after["blockers"]["questions_open"] == 0
    assert after["trunk"] == {"head": mine.commit, "behind": False}
    assert after["next"] is None
    assert (
        after["observed_behaviours"] == 0
        and "not which behaviour" in after["observed_behaviours_why"]
    )
    printed = with_no_terminal(["ingest", "status"], shell, root).printed
    assert "theory accepted now: version 1" in printed and "next: nothing is owed" in printed
    assert "billing: discovered; not verified:" in printed

    # At the same commit, a handoff check past its time: the assessment no longer
    # applies, and status says so (I-9-B3.10).
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE ingest_theories SET content = jsonb_set(content, '{readiness,handoff_check}', "
            "%s::jsonb) WHERE run_id = %s AND version = 1",
            (json.dumps({"check": str(uuid.uuid4()), "valid_until": "2000-01-01T00:00:00+00:00"}),
             mine.identity),
        )  # fmt: skip
    expired = status()
    assert expired["readiness"]["applies_now"].startswith("no: its handoff check was good until")

    # A command run since: the baseline is as the run's executions stand now, and
    # publishing them is what comes next (I-9-B2.13).
    from tests.integration.test_ingest_theory import ran

    await ran(mine)
    ran_since = status()
    assert len(ran_since["baseline"]) == len(after["baseline"]) + 1
    assert ran_since["theory"]["of_this_run"]["inputs_changed"] is True
    assert ran_since["next"] == f"relay ingest publish --run {mine.identity} --project shop"
    assert with_no_terminal(["ingest", "publish"], shell, root).code == 0
    republished = status()
    assert republished["theory"]["accepted_now"]["version"] == 2
    assert republished["next"] is None
    # Links keep the publication a page resolved to: a version selected stays selected
    # whatever is accepted since (I-9-B2.10).
    async with database.connection() as connection:
        first = await (
            await connection.execute(
                "SELECT theory_id FROM ingest_theories WHERE project_id = 'shop' AND version = 1"
            )
        ).fetchone()
    assert first is not None
    async with browser(database) as reader:
        listed = await reader.get("/understanding/claims?version=1")
    assert listed.status_code == 200 and f"publication={first['theory_id']}" in listed.text
    assert "?version=1" not in listed.text.replace("Choose another with <code>?version=N", "")

    # A question with no decision holds the run up, and is what comes next.
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_questions (question_id, run_id, project_id, subject_kind, "
            "subject_key, subject, prompt, reason, consequence, scopes, priority, asked_by) "
            "VALUES (%s, %s, 'shop', 'request', 'r', '{}', 'p', 'r', 'c', '[]', 1, 'operator')",
            (uuid.uuid7(), mine.identity),
        )
    asked = status()
    assert asked["blockers"]["questions_open"] == 1
    assert asked["next"] == f"relay ingest questions --run {mine.identity} --project shop"
    async with database.connection() as connection:
        await connection.execute("DELETE FROM ingest_questions WHERE run_id = %s", (mine.identity,))

    # A later publication of the run fails: it keeps only why. Status says so, and the
    # assessment it shows is the one kept; the page of the failure says what it withheld.
    failed = uuid.uuid7()
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO ingest_theories (theory_id, project_id, run_id, state, input_identity, "
            "content, reasons) VALUES (%s, 'shop', %s, 'failed', 'x', %s, %s)",
            (failed, mine.identity,
             json.dumps({"schema": "relay.theory/4", "project": "shop", "run": mine.identity,
                         "withheld": "this candidate failed validation, and its content is not kept"}),
             json.dumps([["VALIDATION", "it did not validate"]])),
        )  # fmt: skip
    failing = status()
    assert failing["theory"]["of_this_run"]["state"] == "failed"
    assert failing["readiness"]["of_version"] == 2
    assert failing["readiness"]["latest_publication_failed"] is True
    # Not what it was built from: to publish again is what comes next.
    assert failing["next"] == f"relay ingest publish --run {mine.identity} --project shop"
    async with browser(database) as reader:
        page = await reader.get(f"/understanding?publication={failed}")
        assert page.status_code == 200, page.text
        assert "failed validation, and its content is not kept" in page.text
        # Every section linked from it renders, and says it holds no theory (I-9-B2.9).
        for section in ("claims", "behaviours", "verification", "questions"):
            linked = await reader.get(f"/understanding/{section}?publication={failed}")
            assert linked.status_code == 200, (section, linked.text)
            assert "This publication holds no theory" in linked.text
        gone = await reader.get(f"/understanding/claim/{mine.claims['entry']}?publication={failed}")  # type: ignore[attr-defined]
        assert gone.status_code == 404
    async with database.connection() as connection:
        await connection.execute("DELETE FROM ingest_theories WHERE theory_id = %s", (failed,))

    # The trunk moves on: a refresh is what comes next.
    (root / "NEWS.md").write_text("news\n")
    git(root, "add", "NEWS.md")
    git(root, "commit", "-q", "-m", "news")
    git(root, "push", "-q", "origin", "HEAD")
    moved = status()
    assert moved["trunk"]["behind"] is True
    assert moved["next"] == "relay ingest refresh --project shop"
    assert moved["readiness"]["applies_now"].startswith(
        f"no: the trunk is at {moved['trunk']['head']}"
    )
    assert "the trunk has moved to" in with_no_terminal(["ingest", "status"], shell, root).printed


def test_spend_keeps_observed_estimated_and_unknown_apart() -> None:
    said = standing.spend_of(
        [
            {
                "state": "applied",
                "usage": {"input_tokens": 1},
                "provider_cost_usd": Decimal("0.5"),
                "estimated_cost_usd": Decimal("0.4"),
                "price_table": "2026-11",
            },
            {
                "state": "applied",
                "usage": {"input_tokens": 1},
                "provider_cost_usd": None,
                "estimated_cost_usd": Decimal("0.25"),
                "price_table": "2026-11",
            },
            {
                "state": "uncertain",
                "usage": None,
                "provider_cost_usd": None,
                "estimated_cost_usd": None,
                "price_table": None,
            },
        ]
    )
    assert said["observed_usd"] == "0.5" and said["estimated_usd"] == "0.25"
    assert said["estimated_from"] == ["2026-11"] and said["calls_of_unknown_cost"] == 1
    assert "neither is a bill" in said["note"]


def browser(database: AsyncConnectionPool) -> Any:
    from tests.integration.test_dashboard import local

    return local(database, "shop")


async def test_the_understanding_pages_show_a_version_and_where_its_evidence_is(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path, monkeypatch: Any
) -> None:
    """AC-10 through the dashboard: a claim's evidence as locations, never as source."""
    from tests.integration.person import with_no_terminal

    root, _, mine = await checked_out(database, shell, tmp_path)
    async with browser(database) as reader:
        nothing = await reader.get("/understanding")
        assert (
            nothing.status_code == 200 and "No theory of this project is accepted" in nothing.text
        )
    assert with_no_terminal(["ingest", "publish"], shell, root).code == 0
    adds = mine.claims["adds"]  # type: ignore[attr-defined]
    async with browser(database) as reader:
        overview = await reader.get("/understanding")
        assert overview.status_code == 200
        assert "theory version 1" in overview.text and "billing" in overview.text
        assert "relay ingest readiness" in overview.text and "not known here" in overview.text
        listed = await reader.get("/understanding/claims?component=billing")
        assert adds in listed.text
        page = await reader.get(f"/understanding/claim/{adds}?version=1")
        assert page.status_code == 200
        assert f"git show {mine.commit}:billing/vat.py" in page.text
        assert "lines 1-2" in page.text
        # Never the source.
        assert "net * 1.2" not in page.text and "def vat" not in page.text
        assert "does not establish which behaviour it exercised" in page.text
        assert "relay challenge" in page.text and "--project shop" in page.text
        # Of the occurrence shown: its run and version (I-9-B1.13).
        assert f"--run {mine.identity} --version 1" in page.text
        # A version that is not there, or a component the version does not have.
        unknown = await reader.get("/understanding?version=9")
        assert unknown.status_code == 404 and "there are: 1" in unknown.text
        assert (await reader.get("/understanding?component=nowhere")).status_code == 404
        # Every section, not only the overview, refuses a component the version has not,
        # and echoes nothing of it into its links (I-9-B1.8).
        for name in ("claims", "behaviours", "verification"):
            refused = await reader.get(f"/understanding/{name}?version=1&component=nowhere")
            assert refused.status_code == 404, name
        assert (await reader.get("/understanding/claim/nothing")).status_code == 404
        for name in ("behaviours", "verification", "questions", "runs"):
            shown = await reader.get(f"/understanding/{name}?version=1")
            assert shown.status_code == 200, name
        # A behaviour's parts in their published words (I-9-B1.12).
        assert "VAT is added." in (await reader.get("/understanding/behaviours?version=1")).text
        runs_page = await reader.get("/understanding/runs")
        assert (
            mine.identity in runs_page.text and "never of the codebase understood" in runs_page.text
        )

    # A known secret is masked wherever it would appear, an error page included (D-39).
    monkeypatch.setenv("SHOP_API_TOKEN", "a-distinctive-secret-0123456789")
    async with browser(database) as reader:
        echoed = await reader.get("/understanding?version=a-distinctive-secret-0123456789")
        assert echoed.status_code == 404
        assert "a-distinctive-secret-0123456789" not in echoed.text


def test_verification_is_shown_by_execution_with_its_outcome() -> None:
    """I-9-B1.12: each execution's identity and outcome, and the history they make."""
    from relay.dashboard.understanding import verification_of

    def ran(identity: str) -> dict[str, Any]:
        return {"execution": identity, "state": "ended", "outcome": "passed", "ended": "exited",
                "exit_code": 0, "export": "e", "image": "i", "timeout_seconds": 60,
                "enforced_policy": {"image": "i"}, "runner_report": {"counts": {"passed": 1}},
                "proposal": "c1",
                "stdout": {"capture": "complete", "text": "SECRET OUTPUT"},
                "stderr": {"capture": "complete"}}  # fmt: skip

    content = {"readiness": {"components": [{"component": "."}, {"component": "billing"}]}, "verification": [{
        "command": "c1", "argv": ["pytest", "-q", "it's"], "directory": "billing",
        "executions": [ran("x1"), ran("x2")], "across_executions": "consistent",
    }]}  # fmt: skip
    [shown] = verification_of({"theory": {"content": content}}, "billing")
    assert shown["argv"] == "pytest -q 'it'\"'\"'s'"
    assert [each["execution"] for each in shown["executions"]] == ["x1", "x2"]
    assert (
        shown["executions"][0]["outcome"] == "passed" and shown["executions"][0]["exit_code"] == 0
    )
    assert shown["history"]["history"] in ("reproducible", "inconsistent")
    assert "SECRET OUTPUT" not in json.dumps(shown)
    assert verification_of({"theory": {"content": content}}, "web") == []

    # A root command and one in billing/tests: each is of its own component, the most
    # specific that holds it; `billing` is not the root's (I-9-B3.12).
    from relay.dashboard.understanding import owner

    content["verification"] = [
        {**content["verification"][0], "command": "root", "directory": "."},
        {**content["verification"][0], "command": "tests", "directory": "billing/tests"},
    ]
    chosen = {"theory": {"content": content}}
    assert [each["command"] for each in verification_of(chosen, "billing")] == ["tests"]
    assert [each["command"] for each in verification_of(chosen, ".")] == ["root"]
    assert owner("billing", [".", "billing"]) == "billing"
    assert owner("README.md", [".", "billing"]) == "."
    assert owner("billing/vat", [".", "billing", "billing/vat"]) == "billing/vat"


def test_questions_are_held_to_the_component_asked_for() -> None:
    """I-9-B2.10: a question holds up the component of its claim, and not another."""
    from relay.dashboard.understanding import questions_of

    def asked(question: str, claim: str) -> dict[str, Any]:
        return {"question": question, "about": "claim", "subject": {"claim": claim},
                "holds_up": [], "decision": None, "priority": 1}  # fmt: skip

    content = {
        "readiness": {"components": []}, "behaviours": [], "verification": [],
        "claims": [{"claim": "a", "scope": "billing"}, {"claim": "b", "scope": "web"}],
        "questions": [asked("q1", "a"), asked("q2", "b")],
    }  # fmt: skip
    chosen = {"theory": {"content": content}}
    assert [each["question"] for each in questions_of(chosen, "shop", "billing")] == ["q1"]
    assert [each["question"] for each in questions_of(chosen, "shop", "web")] == ["q2"]
    assert len(questions_of(chosen, "shop")) == 2

    # Reopened by a refresh, with its earlier decision: still yours to answer, with the
    # commands that do it, and counted as awaiting (I-9-B3.11).
    from relay.dashboard.understanding import awaiting

    reopened = {
        **asked("q3", "a"),
        "state": "reopened",
        "decision": {"kind": "answer", "text": "x"},
    }
    content["questions"].append(reopened)
    [shown] = [each for each in questions_of(chosen, "shop", "billing") if each["question"] == "q3"]
    assert shown["commands"] is not None and awaiting(reopened)
    assert not awaiting({**reopened, "state": "answer"})


def test_an_allowance_is_what_comes_next_only_where_calls_are() -> None:
    """I-9-B2.13: `limit` names its run, and only where the next step makes calls."""
    said = {
        "state": "inventoried", "claims": 0, "trunk": {"behind": False},
        "theory": {"of_this_run": None},
        "blockers": {"calls_unsettled": 0, "executions_unfinished": 0, "questions_open": 0,
                     "calls_left": 0, "plan_operations_owed": 0},
    }  # fmt: skip
    assert standing.next_of("shop", "R", said) == "relay ingest limit R --calls N --project shop"
    # A refresh owing only its verification and publication needs no allowance (I-9-B3.10).
    verifying = {**said, "state": "published", "claims": 3,
                 "blockers": {**said["blockers"], "plan_operations_owed": 2, "plan_operation_next": "verify"}}  # fmt: skip
    assert (
        standing.next_of("shop", "R", verifying) == "relay ingest refresh --resume R --project shop"
    )
    reanalysing = {
        **verifying,
        "blockers": {**verifying["blockers"], "plan_operation_next": "reanalyse"},
    }
    assert (
        standing.next_of("shop", "R", reanalysing)
        == "relay ingest limit R --calls N --project shop"
    )
    published = {**said, "state": "published", "claims": 3}
    assert standing.next_of("shop", "R", published) == "relay ingest publish --run R --project shop"


def test_a_name_the_sensitive_file_rules_withhold_is_masked_wherever_it_is_written() -> None:
    """I-9-B1.8: in a rationale, a key, a list; the longer name first."""
    from relay.dashboard.understanding import SENSITIVE_NAME, mask

    names = ("deploy/prod.pem", "deploy/prod.pem.bak")
    shown = mask({"why": "read deploy/prod.pem.bak and deploy/prod.pem",
                  "deploy/prod.pem": ["deploy/prod.pem"]}, names)  # fmt: skip
    assert "prod.pem" not in json.dumps(shown)
    assert shown["why"] == f"read {SENSITIVE_NAME} and {SENSITIVE_NAME}"


def test_a_command_to_paste_quotes_what_it_names() -> None:
    from relay.dashboard.understanding import command

    said = command("relay", "ingest", "answer", "q1", "--text", "it's $HOME `x`", project="a b")
    import shlex

    assert shlex.split(said) == [
        "relay", "ingest", "answer", "q1", "--text", "it's $HOME `x`", "--project", "a b",
    ]  # fmt: skip
    assert "$HOME" in said and "'a b'" in said


def test_a_working_files_evidence_says_whether_its_bytes_are_kept() -> None:
    """C-2: working evidence is a digest; once its run is forgotten, the page says so."""
    from relay.dashboard.understanding import locator

    cited = {"path": "billing/notes.md", "lines": [1, 1], "version": "working",
             "content": "sha256:" + "0" * 64, "run": "r1", "commit": "c1"}  # fmt: skip
    kept = locator(cited, {"r1": False})
    assert kept["retention"] == "kept by the run that read it"
    assert "no command returns them" in kept["how"]
    gone = locator(cited, {"r1": True})
    assert "removed by `relay ingest forget`" in gone["retention"]
    committed = locator({**cited, "version": "commit", "content": "git:abc"}, {"r1": True})
    assert committed["how"] == "git show c1:billing/notes.md" and "retention" not in committed


async def test_a_challenge_through_the_commands_with_the_passphrase(
    database: AsyncConnectionPool, shell: dict[str, str], tmp_path: Path
) -> None:
    """I-9, C-6: `relay challenge`, `relay challenges` and `relay challenge resolve`, as the
    Product Owner types them."""
    from tests.integration.person import at_a_terminal, with_no_terminal
    from tests.integration.test_enrolment import PASSPHRASE

    root, _, mine = await checked_out(database, shell, tmp_path)
    assert with_no_terminal(["ingest", "publish"], shell, root).code == 0
    adds = mine.claims["adds"]  # type: ignore[attr-defined]
    # All four of the brief's elements are asked for, before anything else is.
    short = with_no_terminal(["challenge", adds, "--because", "x"], shell, root)
    assert short.code == 2 and "--investigate" in short.printed
    made = at_a_terminal(
        ["challenge", adds, "--because", "It adds VAT twice.", "--cite", "billing/vat.py:2-2",
         "--investigate", "Whether it is added twice.", "--settled-by", "A test that shows it."],
        [PASSPHRASE], shell, root,
    )  # fmt: skip
    assert made.code == 0, made.printed
    shown = " ".join(made.shown.split())
    assert "you are about to challenge claim" in shown
    assert "No counterpart is named: nothing is sent anywhere" in shown
    listed = json.loads(with_no_terminal(["challenges", "--json"], shell, root).out)
    [one] = listed["challenges"]
    assert (one["claim"], one["state"], one["version"]) == (adds, "open", 1)
    assert one["counterevidence"][0]["lines"] == [2, 2]
    said = json.loads(with_no_terminal(["ingest", "status", "--json"], shell, root).out)
    assert said["blockers"]["challenges_open"] == 1
    async with browser(database) as reader:
        overview = await reader.get("/understanding")
        assert one["challenge"] in overview.text  # since the version was built
    resolved = at_a_terminal(
        ["challenge", "resolve", one["challenge"], "--dismiss", "--text", "It is right."],
        [PASSPHRASE], shell, root,
    )  # fmt: skip
    assert resolved.code == 0, resolved.printed
    [after] = json.loads(with_no_terminal(["challenges", "--json"], shell, root).out)["challenges"]
    assert after["state"] == "dismissed" and after["resolution"]["text"] == "It is right."
    assert (
        json.loads(with_no_terminal(["challenges", "--open", "--json"], shell, root).out)[
            "challenges"
        ]
        == []
    )
