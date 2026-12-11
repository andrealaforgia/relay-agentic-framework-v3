"""relay: idea, roadmap, and iterations of tests and code, each approved by you."""

from __future__ import annotations

import argparse
import fcntl
import shutil
import sys
from pathlib import Path
from typing import Any, TextIO

from relay import gitops
from relay.config import FILE, Config, propose
from relay.flow import NOTES, WORKING, Relay

DEFINITIONS = ("alf-user-story-writer", "alf-atdd-developer")

HELP = """\
Relay turns an idea into tested changes on your trunk, one iteration at a time.

  relay init                  set Relay up in this repository
  relay start "IDEA"          plan a feature; stops at the roadmap for you
  relay status                where things stand, and what is waiting for you
  relay approve               approve what is waiting, and carry on
  relay reject "FEEDBACK"     send it back with your feedback, and carry on
  relay resume                carry on after an interruption

You approve the roadmap, the acceptance tests of each iteration, and each
finished iteration. Relay checks the tests fail before the work, pass after
it, and were not changed to pass.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="relay", description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    init = commands.add_parser("init", help="set Relay up in this repository")
    init.add_argument("--test", help="the command that runs every test (proposed if omitted)")
    init.add_argument("--setup", help="a command to run before the tests, such as a build")
    init.add_argument("--trunk", help="the branch iterations are merged into (default: current)")
    start = commands.add_parser("start", help="plan a feature from an idea")
    start.add_argument("idea", metavar="IDEA", help="what you want, in your own words")
    commands.add_parser("status", help="where things stand, and what is waiting for you")
    commands.add_parser("approve", help="approve what is waiting, and carry on")
    reject = commands.add_parser("reject", help="send what is waiting back, with feedback")
    reject.add_argument("feedback", metavar="FEEDBACK", help="what should change")
    commands.add_parser("resume", help="carry on after an interruption")
    return parser


def main(argv: list[str] | None = None) -> None:
    arguments = build_parser().parse_args(argv)
    if arguments.command is None:
        print(HELP, end="")
        return
    root = gitops.root_of(Path.cwd())
    if arguments.command == "init":
        init(root, arguments)
        return
    if arguments.command == "status":
        status_main(root)
        return
    with locked(root):
        relay = Relay(root)
        if arguments.command == "start":
            relay.start(arguments.idea)
        elif arguments.command == "approve":
            relay.approve()
        elif arguments.command == "reject":
            relay.reject(arguments.feedback)
        elif arguments.command == "resume":
            relay.resume()
        show(relay, running=False)


class locked:
    """One command at a time in a repository: a second waits for nothing and says so."""

    def __init__(self, root: Path) -> None:
        (root / ".relay").mkdir(exist_ok=True)
        self.path = root / ".relay" / "lock"
        self.file: TextIO | None = None

    def __enter__(self) -> None:
        self.file = self.path.open("w")
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("another relay command is running in this repository") from None

    def __exit__(self, *_: object) -> None:
        assert self.file is not None
        self.file.close()


def running(root: Path) -> bool:
    path = root / ".relay" / "lock"
    if not path.exists():
        return False
    with path.open("w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def init(root: Path, arguments: argparse.Namespace) -> None:
    if shutil.which("claude") is None:
        print("warning: the `claude` CLI is not on the PATH; agents cannot run without it")
    agents_dir = Path.home() / ".claude" / "agents"
    missing = [d for d in DEFINITIONS if not (agents_dir / f"{d}.md").exists()]
    if missing:
        print(f"warning: missing agent definitions in {agents_dir}: {', '.join(missing)}")
        print("  install them from https://github.com/andrealaforgia/claude-code-agents")
    trunk = arguments.trunk or gitops.current_branch(root)
    if not trunk:
        raise SystemExit("no branch is checked out: give the trunk with --trunk")
    recognised, setup, test = propose(root)
    if arguments.test is not None:
        test, setup = arguments.test, arguments.setup or ""
    elif arguments.setup is not None:
        setup = arguments.setup
    elif sys.stdin.isatty():
        print(f"Recognised: {recognised}")
        test = ask("Command that runs every test", test)
        setup = ask("Command to run before the tests (empty for none)", setup)
    if not test:
        raise SystemExit("Relay needs a command that runs the tests: give it with --test")
    config = Config(test=test, setup=setup, trunk=trunk)
    if (root / FILE).exists():
        old = Config.load(root)
        config.timeout, config.model, config.push, config.remote = (
            old.timeout, old.model, old.push, old.remote,
        )  # fmt: skip
    config.save(root)
    gitops.exclude(root, "/.relay/")
    print(f"wrote {FILE}: trunk {trunk}, test `{test}`" + (f", setup `{setup}`" if setup else ""))
    print(f'Commit {FILE} with the project, then: relay start "your idea"')


def ask(question: str, default: str) -> str:
    answer = input(f"{question} [{default}]: ").strip()
    return answer or default


def show(relay: Relay, running: bool) -> None:
    feature = relay.state.get("feature")
    if not feature:
        print('No feature yet. Start one with: relay start "IDEA"')
        return
    status, roadmap = feature["status"], feature["roadmap"]
    print(f"{feature['id']}: {feature['idea']}")
    if roadmap:
        total = len(roadmap["iterations"])
        print(f"Iteration {min(feature['current'] + 1, total)} of {total}. "
              f"Estimated cost so far: ${feature['cost_usd']:.2f} at API prices.")  # fmt: skip
    print()
    if status in WORKING:
        doing = {
            "planning": "The Analyst is writing the roadmap",
            "writing_tests": "The Verifier is writing the acceptance tests",
            "building": "The Builder is working",
            "merging": "Relay is merging the iteration",
        }[status]
        print(f"{doing}." if running else f"{doing}, and was interrupted: run `relay resume`.")
        return
    if status == "done":
        print(f"Done: every iteration is on {relay.config.trunk}.")
        return
    if status == "roadmap_review":
        print(f"WAITING FOR YOU: the roadmap.\n\n{roadmap['summary']}\n")
        for number, item in enumerate(roadmap["iterations"], 1):
            print(f"{number}. {item['title']}\n   {item['outcome']}")
            for criterion in item["acceptance_criteria"]:
                print(f"   - {criterion}")
        print()
        if roadmap.get("notes"):
            new = not relay.notes(relay.config.trunk)
            print(f"{'New' if new else 'Revised'} notes on the project, which every agent "
                  f"reads. Approving the roadmap approves them too; they are committed as "
                  f"{NOTES} with the first iteration:\n")  # fmt: skip
            print(roadmap["notes"].strip() + "\n")
    elif status == "tests_review":
        iteration = relay.iteration
        print(f"WAITING FOR YOU: the acceptance tests of iteration {feature['current'] + 1}, "
              f"{current_title(feature)}.\n")  # fmt: skip
        if iteration["red"]:
            print("Relay ran the tests: they fail, as they must before the work.\n")
        else:
            print("Relay ran the tests: THEY DO NOT FAIL, so they cannot be approved.\n")
        print(iteration.get("verifier_summary", "").strip() + "\n")
        print(gitops.diff(relay.worktree(), iteration["tests_base"], "HEAD", *iteration["tests"]))
        print(f"\nThe failing run, last lines:\n{tail(iteration['output'])}\n")
    elif status == "iteration_review":
        iteration = relay.iteration
        print(f"WAITING FOR YOU: iteration {feature['current'] + 1}, {current_title(feature)}, "
              "is built.\n")  # fmt: skip
        if feature["note"]:
            print(f"Note: {feature['note']}\n")
        print("Relay ran the tests: they pass, and the approved tests are unchanged.\n")
        print(iteration.get("builder_summary", "").strip() + "\n")
        print(gitops.diff(relay.worktree(), iteration["base"], "HEAD", stat=True))
        print(f"\nEvery change: git diff {iteration['base'][:12]} {iteration['branch']}")
        print(f"Try it:       cd {relay.worktree()}\n")
    elif status == "stuck":
        print(
            f"WAITING FOR YOU: the Builder could not make the tests of iteration "
            f"{feature['current'] + 1} pass in {relay.iteration.get('attempts')} attempts.\n"
        )
        print(tail(feature["note"]))
        print('\nGive it guidance: relay reject "what to try"')
        return
    elif status == "blocked":
        print(f"BLOCKED: {feature['note']}\n\nFix that, then: relay resume")
        return
    print('Approve: relay approve\nSend back: relay reject "what should change"')


def current_title(feature: dict[str, Any]) -> str:
    return str(feature["roadmap"]["iterations"][feature["current"]]["title"])


def tail(text: str, lines: int = 30) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def status_main(root: Path) -> None:
    show(Relay(root), running=running(root))
