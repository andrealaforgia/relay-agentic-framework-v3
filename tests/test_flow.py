"""The flow, on a project whose tests are shell scripts: no toolchain is assumed."""

from __future__ import annotations

import json

from conftest import Project, builder, git, roadmap, verifier

RUNNER = 'set -e\nfor t in tests/*.sh; do sh "$t"; done\n'
ADD_TEST = {"tests/add.sh": '[ "$(sh add.sh 2 3)" = 5 ]\n'}
ADD = {"add.sh": "echo $(($1 + $2))\n"}
MUL_TEST = {"tests/mul.sh": '[ "$(sh mul.sh 2 3)" = 6 ]\n'}
MUL = {"mul.sh": "echo $(($1 * $2))\n"}


def ready(project: Project) -> None:
    project.commit({"run_tests.sh": RUNNER, "tests/true.sh": "true\n"}, "start")
    project.ok("init", "--test", "sh run_tests.sh")
    git(project.root, "add", "relay.toml")
    git(project.root, "commit", "-q", "-m", "relay")


def test_an_idea_goes_through_every_gate_to_the_trunk(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add", "Multiply"))
    out = project.ok("start", "a calculator")
    assert "WAITING FOR YOU: the roadmap" in out and "1. Add" in out and "2. Multiply" in out

    project.script(verifier(ADD_TEST))
    out = project.ok("approve")
    assert project.status() == "tests_review"
    assert "they fail, as they must" in out and "tests/add.sh" in out

    project.script(builder(ADD))
    out = project.ok("approve")
    assert project.status() == "iteration_review"
    assert "they pass, and the approved tests are unchanged" in out

    project.script(verifier(MUL_TEST))
    project.ok("approve")
    assert (project.root / "add.sh").exists(), "iteration 1 is on the trunk"
    assert project.state()["feature"]["current"] == 1

    project.script(builder(MUL))
    project.ok("approve")
    out = project.ok("approve")
    assert project.status() == "done" and "Done" in out
    assert (project.root / "mul.sh").exists()
    assert git(project.root, "status", "--porcelain") == ""
    assert "relay/" not in git(project.root, "branch")


def test_what_the_build_produces_is_not_taken_for_a_test(project: Project) -> None:
    project.commit({"run_tests.sh": RUNNER, "tests/true.sh": "true\n"}, "start")
    project.ok("init", "--test", "sh run_tests.sh", "--setup", "echo 1 > build.lock")
    git(project.root, "add", "relay.toml")
    git(project.root, "commit", "-q", "-m", "relay")
    project.script(roadmap("Add"), verifier(ADD_TEST))
    project.ok("start", "add")
    out = project.ok("approve")
    assert project.state()["feature"]["iterations"][0]["tests"] == ["tests/add.sh"]
    assert "build.lock" not in out


def test_the_person_can_send_the_roadmap_back(project: Project) -> None:
    ready(project)
    project.script(roadmap("Everything"), roadmap("Add", "Multiply"))
    project.ok("start", "a calculator")
    out = project.ok("reject", "split it in two")
    assert "1. Add" in out
    revising = project.calls()[-1]["prompt"]
    assert "split it in two" in revising and "Everything" in revising


def test_tests_that_already_pass_cannot_be_approved(project: Project) -> None:
    ready(project)
    passing = {"tests/add.sh": "true\n"}
    project.script(roadmap("Add"), verifier(passing), verifier(passing))
    project.ok("start", "add")
    out = project.ok("approve")
    assert "THEY DO NOT FAIL" in out
    assert "do not show that the behaviour is missing" in project.calls()[-1]["prompt"]
    code, out = project.relay("approve")
    assert code != 0 and "prove nothing" in out


def test_the_builder_cannot_pass_by_changing_the_approved_tests(project: Project) -> None:
    ready(project)
    cheat = builder({"tests/add.sh": "true\n"})
    project.script(roadmap("Add"), verifier(ADD_TEST), cheat, builder(ADD))
    project.ok("start", "add")
    project.ok("approve")
    out = project.ok("approve")
    assert project.status() == "iteration_review"
    assert "changed approved test files (tests/add.sh)" in project.calls()[-1]["prompt"]
    work = project.root / ".relay" / "work" / "F1-1"
    assert (work / "tests" / "add.sh").read_text() == ADD_TEST["tests/add.sh"]
    assert "approved tests are unchanged" in out


def test_a_builder_that_cannot_get_there_stops_and_takes_guidance(project: Project) -> None:
    ready(project)
    wrong = builder({"add.sh": "echo 4\n"})
    project.script(roadmap("Add"), verifier(ADD_TEST), wrong, wrong, wrong)
    project.ok("start", "add")
    project.ok("approve")
    out = project.ok("approve")
    assert project.status() == "stuck" and "could not make the tests" in out
    code, _ = project.relay("approve")
    assert code != 0

    project.script(builder(ADD))
    project.ok("reject", "use shell arithmetic")
    assert project.status() == "iteration_review"
    assert "use shell arithmetic" in project.calls()[-1]["prompt"]


def test_the_person_can_send_a_finished_iteration_back(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add"), verifier(ADD_TEST), builder(ADD), builder(ADD, "Tidied."))
    project.ok("start", "add")
    project.ok("approve")
    project.ok("approve")
    out = project.ok("reject", "add a comment")
    assert "Tidied." in out and "add a comment" in project.calls()[-1]["prompt"]


def test_a_red_trunk_blocks_until_it_is_fixed(project: Project) -> None:
    ready(project)
    project.commit({"tests/broken.sh": "false\n"}, "broken")
    project.script(roadmap("Add"))
    project.ok("start", "add")
    out = project.ok("approve")
    assert project.status() == "blocked" and "BLOCKED" in out
    project.commit({"tests/broken.sh": "true\n"}, "fixed")
    project.script(verifier(ADD_TEST))
    project.ok("resume")
    assert project.status() == "tests_review"


def test_a_trunk_that_moved_on_is_caught_up_with_before_merging(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add"), verifier(ADD_TEST), builder(ADD))
    project.ok("start", "add")
    project.ok("approve")
    project.ok("approve")
    project.commit({"README": "someone else's work\n"}, "meanwhile")
    project.ok("approve")
    assert project.status() == "done"
    assert (project.root / "README").exists() and (project.root / "add.sh").exists()
    assert "meanwhile" in git(project.root, "log", "--format=%s")


def test_an_interrupted_call_is_resumed(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add"))
    project.ok("start", "add")
    code, out = project.relay("approve")  # no scripted step: the call fails
    assert code != 0 and "relay resume" in out
    assert project.status() == "writing_tests"
    assert "interrupted" in project.ok("status")
    project.script(verifier(ADD_TEST))
    project.ok("resume")
    assert project.status() == "tests_review"


def test_no_model_is_called_while_an_api_key_is_set(project: Project, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    ready(project)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    project.script(roadmap("Add"))
    code, out = project.relay("start", "add")
    assert code != 0 and "ANTHROPIC_API_KEY" in out and project.calls() == []


def test_one_feature_at_a_time(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add"))
    project.ok("start", "add")
    code, out = project.relay("start", "something else")
    assert code != 0 and "still in progress" in out


def test_the_roles_are_confined_as_designed(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add"), verifier(ADD_TEST))
    project.ok("start", "add")
    project.ok("approve")
    analyst, verifying = project.calls()
    tools = analyst["arguments"][analyst["arguments"].index("--allowedTools") + 1]
    assert tools == "Read,Glob,Grep"
    assert verifying["cwd"].endswith(".relay/work/F1-1")
    for call in (analyst, verifying):
        assert "nobody will answer a question" in call["prompt"]


def test_the_first_roadmap_comes_with_notes_on_the_project(project: Project) -> None:
    ready(project)
    project.script(roadmap("Add", notes="# Calculator\nShell scripts, one per operation."))
    out = project.ok("start", "add")
    planning = project.calls()[-1]
    assert "no notes yet" in planning["prompt"]
    schema = json.loads(planning["arguments"][planning["arguments"].index("--json-schema") + 1])
    assert "notes" in schema["required"]
    assert "New notes on the project" in out and "one per operation" in out

    project.script(verifier(ADD_TEST))
    project.ok("approve")
    assert "one per operation" in project.calls()[-1]["prompt"], "the Verifier reads them"
    assert project.state()["feature"]["iterations"][0]["tests"] == ["tests/add.sh"]

    project.script(builder(ADD))
    project.ok("approve")
    assert "one per operation" in project.calls()[-1]["prompt"], "the Builder reads them"
    project.ok("approve")
    assert "one per operation" in (project.root / "RELAY.md").read_text()


def test_notes_are_kept_from_one_feature_to_the_next(project: Project) -> None:
    ready(project)
    project.commit({"RELAY.md": "# Calculator\nAnswers go to stdout.\n"}, "notes")
    project.script(roadmap("Add"))
    out = project.ok("start", "add")
    planning = project.calls()[-1]
    assert "Answers go to stdout" in planning["prompt"] and "no notes yet" not in planning["prompt"]
    schema = json.loads(planning["arguments"][planning["arguments"].index("--json-schema") + 1])
    assert "notes" not in schema["required"]
    assert "notes on the project" not in out

    revised = "# Calculator\nAnswers go to stdout, with no trailing spaces.\n"
    project.script(verifier(ADD_TEST), builder({**ADD, "RELAY.md": revised}))
    project.ok("approve")
    project.ok("approve")
    project.ok("approve")
    assert (project.root / "RELAY.md").read_text() == revised


def test_the_verifier_cannot_change_the_notes(project: Project) -> None:
    ready(project)
    project.commit({"RELAY.md": "# Calculator\n"}, "notes")
    project.script(roadmap("Add"), verifier({**ADD_TEST, "RELAY.md": "# Rewritten\n"}))
    project.ok("start", "add")
    project.ok("approve")
    assert project.state()["feature"]["iterations"][0]["tests"] == ["tests/add.sh"]
    work = project.root / ".relay" / "work" / "F1-1"
    assert (work / "RELAY.md").read_text() == "# Calculator\n"


def test_a_revised_roadmap_can_revise_the_notes(project: Project) -> None:
    ready(project)
    project.commit({"RELAY.md": "# Calculator\n"}, "notes")
    project.script(roadmap("Add"), roadmap("Add", notes="# Calculator\nIntegers only.\n"))
    project.ok("start", "add")
    out = project.ok("reject", "integers only, always")
    assert "Revised notes on the project" in out and "Integers only." in out
    project.script(verifier(ADD_TEST))
    project.ok("approve")
    work = project.root / ".relay" / "work" / "F1-1"
    assert "Integers only." in (work / "RELAY.md").read_text()
