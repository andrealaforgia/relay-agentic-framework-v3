"""The flow: idea, roadmap, and for each iteration its tests, its development and its merge.

Every step that needs a model is followed by a check Relay makes itself, and every point
that needs the person is a status the flow stops at:

    roadmap_review  -> approve: the first iteration starts   reject: the Analyst revises
    tests_review    -> approve: the Builder starts            reject: the Verifier revises
    iteration_review-> approve: merged; the next iteration   reject: the Builder revises
    stuck           -> reject with guidance: the Builder tries again
    blocked         -> fix what is said, then `relay resume`

The working statuses (planning, writing_tests, building, merging) are what a command was
doing when it stopped; `relay resume` carries on from there.

What Relay knows of a project between features is in one committed file, RELAY.md: the
Analyst writes it with the first roadmap, the person approves it with that roadmap, every
agent reads it, and changes to it go through the same reviews as the code.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relay import agents, gitops
from relay.config import Config

BUILD_ATTEMPTS = 3
# The definitions are written for a conversation; under Relay nobody answers mid-task.
ALONE = (
    "You are working on your own: nobody will answer a question until you have finished. "
    "Do not ask for confirmation or permission. Where something is not specified, make the "
    "simplest reasonable choice and say so in your summary.\n\n"
)
OUTPUT_TAIL = 4000
NOTES = "RELAY.md"
NOTES_GUIDE = (
    "The notes are Markdown for the agents who will work on this project after you, and "
    "for the Product Owner: what the project is and does, how it is laid out, how it is "
    "built and tested, the conventions to follow, and decisions the Product Owner has made "
    "that the code does not show. Only what you found or were told; say what you could not "
    "tell. Keep them short: under 150 lines."
)

WAITING = ("roadmap_review", "tests_review", "iteration_review", "stuck", "blocked")
WORKING = ("planning", "writing_tests", "building", "merging")

ROADMAP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "notes": {"type": "string"},
        "iterations": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "outcome": {"type": "string"},
                    "acceptance_criteria": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                },
                "required": ["title", "outcome", "acceptance_criteria"],
            },
        },
    },
    "required": ["summary", "iterations"],
}


@dataclass
class Checked:
    passed: bool
    output: str


class Relay:
    def __init__(self, root: Path, say: Callable[[str], None] = print) -> None:
        self.root = root
        self.home = root / ".relay"
        self.say = say
        self.config = Config.load(root)
        self.state: dict[str, Any] = (
            json.loads((self.home / "state.json").read_text())
            if (self.home / "state.json").exists()
            else {"features": 0, "feature": None}
        )

    # The record

    @property
    def feature(self) -> dict[str, Any]:
        feature = self.state.get("feature")
        if not feature:
            raise SystemExit('no feature in progress: start one with `relay start "IDEA"`')
        return feature  # type: ignore[no-any-return]

    def save(self) -> None:
        self.home.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.home, delete=False) as file:
            json.dump(self.state, file, indent=2)
        os.replace(file.name, self.home / "state.json")

    def log(self, event: str, **detail: Any) -> None:
        self.home.mkdir(exist_ok=True)
        record = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **detail}
        with (self.home / "log.jsonl").open("a") as file:
            file.write(json.dumps(record) + "\n")

    def status(self, value: str, note: str = "") -> None:
        self.feature["status"] = value
        self.feature["note"] = note
        self.save()
        self.log("status", feature=self.feature["id"], status=value, note=note)

    @property
    def iteration(self) -> dict[str, Any]:
        feature = self.feature
        return feature["iterations"][feature["current"]]  # type: ignore[no-any-return]

    def worktree(self) -> Path:
        return self.home / "work" / f"{self.feature['id']}-{self.feature['current'] + 1}"

    # The person's commands

    def start(self, idea: str) -> None:
        current = self.state.get("feature")
        if current and current["status"] != "done":
            raise SystemExit(
                f"{current['id']} is still in progress ({current['status']}): finish it first"
            )
        self.state["features"] += 1
        self.state["feature"] = {
            "id": f"F{self.state['features']}",
            "idea": idea,
            "status": "planning",
            "note": "",
            "roadmap": None,
            "iterations": [],
            "current": 0,
            "feedback": "",
            "cost_usd": 0.0,
        }
        self.save()
        self.log("started", feature=self.feature["id"], idea=idea)
        self.plan()

    def approve(self) -> None:
        status = self.feature["status"]
        if status == "roadmap_review":
            self.log("approved", what="roadmap", feature=self.feature["id"])
            self.begin_iteration()
        elif status == "tests_review":
            if not self.iteration["red"]:
                raise SystemExit(
                    "these tests already pass, so they prove nothing: send them back with "
                    '`relay reject "what to change"`'
                )
            self.log("approved", what="tests", iteration=self.feature["current"] + 1)
            self.iteration["approved_tests"] = gitops.head(self.worktree())
            self.save()
            self.build("")
        elif status == "iteration_review":
            self.log("approved", what="iteration", iteration=self.feature["current"] + 1)
            self.merge()
        elif status == "stuck":
            raise SystemExit(
                "the Builder could not make the tests pass: give it guidance with "
                '`relay reject "what to try"`'
            )
        elif status == "blocked":
            raise SystemExit(f"blocked: {self.feature['note']}\nFix that, then `relay resume`.")
        else:
            raise SystemExit(f"nothing is waiting for approval ({status})")

    def reject(self, feedback: str) -> None:
        status = self.feature["status"]
        if not feedback.strip():
            raise SystemExit("say what should change: the agent works from your words")
        self.log("rejected", status=status, feedback=feedback)
        if status == "roadmap_review":
            self.plan(feedback)
        elif status == "tests_review":
            self.write_tests(feedback)
        elif status == "iteration_review":
            self.build(feedback)
        elif status == "stuck":
            self.build(f"{feedback}\n\nThe last attempt ended with:\n{self.feature['note']}")
        else:
            raise SystemExit(f"nothing is waiting for you to send back ({status})")

    def resume(self) -> None:
        status, feedback = self.feature["status"], self.feature.get("feedback", "")
        if status == "planning":
            self.plan(feedback)
        elif status == "writing_tests":
            self.write_tests(feedback)
        elif status == "building":
            self.build(feedback)
        elif status == "blocked":
            self.begin_iteration()
        elif status == "merging":
            self.merge()
        else:
            raise SystemExit(f"nothing to resume: {status}. See `relay status`.")

    # The steps

    def plan(self, feedback: str = "") -> None:
        feature = self.feature
        feature["feedback"] = feedback
        self.status("planning")
        self.say("The Analyst is writing the roadmap...")
        prompt = ALONE + (
            "You are planning a feature for the software project in the current directory.\n\n"
            f"The idea, in the Product Owner's words:\n{feature['idea']}\n\n"
            "Read the code first, enough to understand the project and its conventions. Then "
            "split the idea into a short sequence of iterations. Each iteration is a thin, "
            "valuable, demonstrable increment that builds on the ones before it: the first is "
            "the smallest useful slice. For each, give a title, its outcome (what someone can "
            "do once it is done, in a sentence or two), and its acceptance criteria: concrete, "
            "observable behaviours, each checkable by an automated test through the product's "
            "public interface. Prefer few iterations and few criteria. Do not write code."
        )
        notes = self.notes(self.config.trunk)
        schema = ROADMAP_SCHEMA
        if notes:
            prompt += (
                f"\n\nThe project's notes ({NOTES}), approved by the Product Owner:\n{notes}\n\n"
                "Leave `notes` out of your answer unless they need to change: if they are "
                "wrong or out of date, or the Product Owner's feedback states something "
                "lasting about the project, give the whole revised notes in `notes`. " + NOTES_GUIDE
            )
        else:
            schema = {**ROADMAP_SCHEMA, "required": [*ROADMAP_SCHEMA["required"], "notes"]}
            prompt += (
                f"\n\nThe project has no notes yet. Write them in `notes`; they will be "
                f"committed as {NOTES}. " + NOTES_GUIDE
            )
        if feedback and feature["roadmap"]:
            prompt += (
                "\n\nYou proposed this roadmap:\n"
                + json.dumps(feature["roadmap"], indent=2)
                + f"\n\nThe Product Owner sent it back with this feedback:\n{feedback}\n"
                "Revise the roadmap accordingly."
            )
        reply = self.call("analyst", prompt, self.root, schema=schema)
        assert reply.data is not None
        feature["roadmap"] = reply.data
        feature["iterations"] = [{} for _ in reply.data["iterations"]]
        feature["current"] = 0
        self.status("roadmap_review")

    def begin_iteration(self) -> None:
        feature = self.feature
        number = feature["current"] + 1
        branch = f"relay/{feature['id']}-{number}"
        base = gitops.head(self.root, self.config.trunk)
        gitops.new_worktree(self.root, self.worktree(), branch, base)
        feature["iterations"][feature["current"]] = {"branch": branch, "base": base}
        self.save()
        self.say(f"Iteration {number}: checking the trunk's tests pass first...")
        checked = self.check(self.worktree())
        if not checked.passed:
            self.status(
                "blocked",
                f"the tests of {self.config.trunk} do not pass, so a new test failing would "
                f"prove nothing. Make `{self.config.test}` pass on {self.config.trunk}.\n"
                + checked.output,
            )
            return
        # What the project's own setup and tests produced on a clean copy (a lock file, say)
        # is the trunk's, not the Verifier's: it is committed apart, so it is not taken for
        # a test file and protected.
        gitops.commit_all(self.worktree(), "Files produced by the project's setup and tests")
        if feature["current"] == 0 and feature["roadmap"].get("notes"):
            # Approved with the roadmap, so on the trunk with the first iteration.
            (self.worktree() / NOTES).write_text(feature["roadmap"]["notes"].strip() + "\n")
            gitops.commit_all(self.worktree(), f"{feature['id']}: the project's notes")
        self.iteration["tests_base"] = gitops.head(self.worktree())
        self.save()
        self.write_tests("")

    def write_tests(self, feedback: str) -> None:
        feature, iteration = self.feature, self.iteration
        feature["feedback"] = feedback
        self.status("writing_tests")
        work = self.worktree()
        item = feature["roadmap"]["iterations"][feature["current"]]
        for attempt in (1, 2):
            self.say("The Verifier is writing the acceptance tests...")
            prompt = (
                self.context()
                + "Write the automated acceptance tests for this iteration, and only them.\n"
                "Each criterion gets at least one test that checks it through the product's "
                "public interface (its command line, API, or public functions), using the "
                "project's existing test framework and conventions. If the project has no "
                "tests yet, set up the standard minimal test framework for its language so "
                f"that `{self.config.test}` runs them.\n"
                "Change only test files and test configuration: do NOT implement the "
                f"behaviour, and do not change existing tests or {NOTES}. The new tests "
                "must fail now because the behaviour is missing. Run the test command and confirm they "
                "fail. Do not commit. Finish with a short summary of the tests."
            )
            if feedback:
                prompt += (
                    "\n\nYou already wrote tests for this iteration (they are in the working "
                    f"copy). They were sent back with this feedback:\n{feedback}\nRevise them."
                )
            reply = self.call("verifier", prompt, work)
            # The notes change only with an approved roadmap or iteration.
            if gitops.git(work, "ls-tree", "--name-only", "HEAD", NOTES):
                gitops.git(work, "checkout", "HEAD", "--", NOTES)
            else:
                (work / NOTES).unlink(missing_ok=True)
            gitops.commit_all(
                work,
                f"{feature['id']} iteration {feature['current'] + 1}: "
                f"acceptance tests for {item['title']}",
            )
            files = gitops.changed_files(work, iteration["tests_base"])
            checked = self.check(work)
            iteration.update(
                tests=files, red=bool(files) and not checked.passed,
                verifier_summary=reply.text, output=checked.output,
            )  # fmt: skip
            self.save()
            if iteration["red"]:
                break
            feedback = (
                "No test files were written."
                if not files
                else "The test command passes with your tests, so they do not show that the "
                "behaviour is missing. Make them check the criteria so they fail now.\n"
                + checked.output
            )
            self.log("not_red", attempt=attempt, files=files)
        self.status(
            "tests_review",
            "" if iteration["red"] else "the tests do not fail: they cannot be approved",
        )

    def build(self, feedback: str) -> None:
        feature, iteration = self.feature, self.iteration
        feature["feedback"] = feedback
        self.status("building")
        work = self.worktree()
        self.restore_tests()
        protected = gitops.digests(work, iteration["tests"])
        iteration["protected"] = protected
        for attempt in range(1, BUILD_ATTEMPTS + 1):
            self.say(f"The Builder is working (attempt {attempt} of {BUILD_ATTEMPTS})...")
            prompt = (
                self.context()
                + "The acceptance tests for this iteration are written and approved. Make "
                "them pass by implementing the behaviour, keeping the whole test suite "
                "passing. These files hold the approved tests and must not be changed:\n"
                + "\n".join(f"- {path}" for path in iteration["tests"])
                + "\nWrite simple, clean code in the project's style, test first for any "
                "further detail you need, and refactor while the tests are green. Run the "
                f"tests with `{self.config.test}` until they pass. If your work changes "
                f"anything {NOTES} says, or the feedback below states something lasting about "
                f"the project, update {NOTES} to match, briefly. Do not commit. Finish with "
                "a short summary of what you changed."
            )
            if feedback:
                prompt += f"\n\nFeedback to act on:\n{feedback}"
            reply = self.call("builder", prompt, work)
            tampered = [p for p, d in gitops.digests(work, iteration["tests"]).items()
                        if d != protected.get(p)]  # fmt: skip
            if tampered:
                self.restore_tests()
            gitops.commit_all(
                work,
                f"{feature['id']} iteration {feature['current'] + 1}: "
                f"{feature['roadmap']['iterations'][feature['current']]['title']}",
            )
            checked = self.check(work)
            iteration.update(builder_summary=reply.text, output=checked.output, attempts=attempt)
            self.save()
            if checked.passed and not tampered:
                self.status("iteration_review")
                return
            feedback = (
                f"You changed approved test files ({', '.join(tampered)}). They have been "
                "put back as approved. Make the tests pass without changing them.\n"
                if tampered
                else ""
            ) + ("The tests fail:\n" + checked.output if not checked.passed else "")
            self.log("not_green", attempt=attempt, tampered=tampered)
        self.status("stuck", feedback)

    def merge(self) -> None:
        feature, iteration = self.feature, self.iteration
        self.status("merging")
        work, trunk = self.worktree(), self.config.trunk
        tip = gitops.head(work)
        if not gitops.is_ancestor(self.root, gitops.head(self.root, trunk), tip):
            self.say(f"{trunk} has moved on: bringing the iteration up to date...")
            try:
                gitops.git(work, "rebase", "-q", trunk)
            except gitops.GitError as error:
                gitops.git(work, "rebase", "--abort", check=False)
                self.status("iteration_review", f"it does not rebase onto {trunk}: {error}")
                return
            checked = self.check(work)
            if not checked.passed:
                self.build(
                    f"{trunk} moved on, and after rebasing onto it the tests fail:\n"
                    + checked.output
                )
                return
            tip = gitops.head(work)
        try:
            gitops.fast_forward(self.root, trunk, tip)
        except gitops.GitError as error:
            self.status("iteration_review", f"could not update {trunk}: {error}")
            return
        self.log("merged", iteration=feature["current"] + 1, commit=tip)
        if self.config.push:
            try:
                gitops.git(self.root, "push", self.config.remote, trunk)
            except gitops.GitError as error:
                self.say(f"merged, but the push failed: {error}")
        gitops.remove_worktree(self.root, self.worktree(), iteration["branch"])
        iteration["merged"] = tip
        if feature["current"] + 1 < len(feature["iterations"]):
            feature["current"] += 1
            self.save()
            self.begin_iteration()
        else:
            self.status("done")

    # What every step uses

    def context(self) -> str:
        feature = self.feature
        roadmap = feature["roadmap"]
        number = feature["current"] + 1
        item = roadmap["iterations"][feature["current"]]
        done = "".join(f"- {each['title']}\n" for each in roadmap["iterations"][: number - 1])
        return ALONE + (
            f"You are working on the software project in the current directory.\n\n"
            f"The feature: {feature['idea']}\n{roadmap['summary']}\n\n"
            + (f"Iterations already done and merged:\n{done}\n" if done else "")
            + f"This is iteration {number} of {len(roadmap['iterations'])}: {item['title']}\n"
            f"Outcome: {item['outcome']}\nAcceptance criteria:\n"
            + "".join(f"- {c}\n" for c in item["acceptance_criteria"])
            + f"\nThe project's tests run with `{self.config.test}`"
            + (f", after `{self.config.setup}`" if self.config.setup else "")
            + ".\n\n"
            + (
                f"The project's notes ({NOTES}), approved by the Product Owner:\n{notes}\n\n"
                if (notes := self.notes("HEAD"))
                else ""
            )
        )

    def notes(self, ref: str) -> str:
        """The project's notes as committed at `ref`, in the trunk or the worktree."""
        cwd = self.root if ref == self.config.trunk else self.worktree()
        return gitops.git(cwd, "show", f"{ref}:{NOTES}", check=False)

    def call(self, role: str, prompt: str, cwd: Path, **options: Any) -> agents.Reply:
        try:
            reply = agents.call(role, prompt, cwd, model=self.config.model, timeout=7200, **options)
        except agents.AgentFailed as error:
            self.log("call_failed", role=role, error=str(error))
            raise SystemExit(f"{error}\nNothing is lost: `relay resume` tries again.") from None
        self.feature["cost_usd"] = round(self.feature["cost_usd"] + reply.cost_usd, 4)
        self.save()
        self.log("call", role=role, cost_usd=reply.cost_usd, seconds=round(reply.seconds))
        return reply

    def check(self, cwd: Path) -> Checked:
        """Runs the project's own setup and tests, as the person would."""
        commands = [c for c in (self.config.setup, self.config.test) if c]
        output = ""
        deadline = time.monotonic() + self.config.timeout
        for command in commands:
            try:
                done = subprocess.run(
                    command, shell=True, check=False, cwd=cwd, capture_output=True, text=True,
                    timeout=max(1.0, deadline - time.monotonic()),
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                return Checked(False, f"`{command}` did not finish within the timeout")
            output = f"$ {command}\n{done.stdout}{done.stderr}"
            if done.returncode != 0:
                self.log("checked", command=command, passed=False)
                return Checked(False, output[-OUTPUT_TAIL:])
        self.log("checked", command=self.config.test, passed=True)
        return Checked(True, output[-OUTPUT_TAIL:])

    def restore_tests(self) -> None:
        """Puts the approved test files back exactly as they were approved."""
        work, iteration = self.worktree(), self.iteration
        approved = iteration["approved_tests"]
        listed = gitops.git(work, "ls-tree", "-r", "--name-only", approved, "--",
                            *iteration["tests"]).splitlines()  # fmt: skip
        if listed:
            gitops.git(work, "checkout", approved, "--", *listed)
        for path in set(iteration["tests"]) - set(listed):
            (work / path).unlink(missing_ok=True)
