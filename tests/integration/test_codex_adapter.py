"""The Codex CLI as a provider (slice 4 step 1): what its stream is evidence of."""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from relay.application.invocations import use_of
from relay.providers.claude import Confinement, Outcome, ProviderResult, Request
from relay.providers.codex import (
    FEATURES_OFF,
    CodexAdapter,
    arguments,
    launch_identity,
    read_codex,
    throttled,
)
from relay.providers.definitions import AgentDefinition
from relay.providers.pricing import PRICES

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "codex"
SCHEMA = {
    "type": "object",
    "properties": {"disposition": {"type": "string"}},
    "required": ["disposition"],
    "additionalProperties": False,
}
REPLY = {"disposition": "CHALLENGE"}


class Codex:
    """An adapter with the stand-in CLI behind it."""

    def __init__(self, home: Path) -> None:
        self.home = home
        cli = home / "codex"
        cli.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{FIXTURES / "acting_codex.py"}" "$@"\n'
        )
        cli.chmod(0o755)
        self.adapter = CodexAdapter(
            str(cli), environment={"PATH": "/usr/bin:/bin", "CODEX_STANDIN": str(home)}, grace=0.5
        )

    def script(self, *rules: dict[str, Any]) -> None:
        (self.home / "script.json").write_text(json.dumps(list(rules)))

    def request(self, briefing: str, timeout: float = 30.0) -> Request:
        return Request(
            invocation_id=uuid.uuid4(),
            definition=AgentDefinition(
                "alf-user-story-writer",
                self.home / "d.toml",
                "0" * 64,
                None,
                False,
                "Writes stories.",
                "You decompose problems into user stories.",
            ),
            model="gpt-6-luna",
            briefing=briefing,
            schema=SCHEMA,
            workdir=self.home / "work" / uuid.uuid4().hex,
            confinement=Confinement((), {}),
            timeout=timeout,
        )

    def launched(self) -> list[dict[str, Any]]:
        return [
            json.loads(each) for each in (self.home / "launched.jsonl").read_text().splitlines()
        ]


@pytest.fixture
def codex(tmp_path: Path) -> Codex:
    return Codex(tmp_path)


def test_a_completed_turn_of_the_real_cli_is_read_as_one() -> None:
    """Verbatim from `codex-cli 0.167.1`, launched with its tools off."""
    read = read_codex((FIXTURES / "real-0.167.1-turn-completed.jsonl").read_text().splitlines())
    ended = read.as_ended()

    assert read.ended == "turn.completed" and ended.succeeded and read.tools == ()
    assert ended.session_id == "01a22355-d8da-7e12-8269-ca9306c4784a"
    assert ended.structured_output["ran_a_command"] is False  # the reply, as the schema asked
    assert ended.provider_cost_usd is None  # the stream gives no charge, and none is made up
    [used] = ended.usage
    assert used.model is None  # nor does it say which model answered
    assert (used.input_tokens, used.output_tokens, used.cache_read_tokens) == (None, None, None)
    assert used.counters == {
        "input_tokens": 34803,
        "cached_input_tokens": 17152,
        "cache_write_input_tokens": 0,
        "output_tokens": 353,
        "reasoning_output_tokens": 159,
    }
    lines, charged, estimated = use_of(PRICES, ended)
    assert (charged, estimated) == (None, None)  # no price from a source that can be cited
    assert lines[0]["provider_counters"] == used.counters and lines[0]["model"] is None
    assert lines[0]["input_tokens"] is None  # not put under another provider's names


def test_a_failed_turn_of_the_real_cli_is_a_failure_the_provider_reported() -> None:
    """S4-2.9. Verbatim: a model that does not exist, so no model call was made."""
    read = read_codex((FIXTURES / "real-0.167.1-turn-failed.jsonl").read_text().splitlines())
    ended = read.as_ended()

    assert read.ended == "turn.failed" and not ended.succeeded
    assert ended.terminal_reason is not None and "is not supported" in ended.terminal_reason
    assert ended.structured_output is None and ended.usage == ()


def test_a_tool_at_work_in_the_real_stream_is_seen() -> None:
    """Verbatim, from a launch that still had the provider's web tool: the item that is
    what the adapter ends a run for."""
    read = read_codex((FIXTURES / "real-0.167.1-web-search-item.jsonl").read_text().splitlines())

    assert {each["type"] for each in read.tools} == {"web_search"}


def test_what_is_read_is_only_what_is_evidence() -> None:
    read = read_codex(
        [
            "not json",
            "[1, 2]",
            json.dumps({"type": "thread.started", "thread_id": 7}),  # no identity in that
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": 5}}),
            json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hm"}}),
            json.dumps(
                {"type": "item.completed", "item": {"type": "agent_message", "text": "[1]"}}
            ),
            json.dumps(
                {"type": "turn.completed", "usage": {"input_tokens": 3, "odd": "x", "b": True}}
            ),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}}),
        ]
    )
    ended = read.as_ended()

    assert read.thread_id is None and read.messages == ("[1]",) and read.tools == ()
    assert ended.succeeded and ended.text == "[1]"
    assert ended.structured_output is None  # JSON, and no object: no reply
    assert ended.usage[0].counters == {"input_tokens": 3}  # numbers only, as given
    # Nothing after the end of the turn is part of the turn.
    assert len(read.events) == 5
    assert read_codex([json.dumps({"type": "turn.completed"})]).as_ended().usage == ()


async def test_a_call_is_launched_bounded_and_returns_its_reply(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPERVISORS_OWN", "not for a model")
    codex.script({"when": "the roadmap", "reply": REPLY})
    request = codex.request("Review the roadmap.")

    result = await codex.adapter.invoke(request)

    assert result.outcome is Outcome.RETURNED and result.unusable == ""
    assert result.terminal is not None and result.terminal.structured_output == REPLY
    [launched] = codex.launched()
    argv = launched["argv"]
    assert argv[:2] == ["exec", "--json"] and argv[-1] == "-"
    assert argv[argv.index("-s") + 1] == "read-only"
    assert argv[argv.index("-c") + 1] == 'web_search="disabled"'
    off = [argv[at + 1] for at, each in enumerate(argv) if each == "--disable"]
    assert off == list(FEATURES_OFF)
    assert {"shell_tool", "unified_exec", "code_mode_host", "multi_agent", "apps"} <= set(off)
    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check"):
        assert flag in argv
    assert "-o" not in argv and "--dangerously-bypass-approvals-and-sandbox" not in argv
    assert argv[argv.index("-m") + 1] == "gpt-6-luna"
    assert Path(argv[argv.index("-C") + 1]) == request.workdir
    assert Path(launched["cwd"]).resolve() == request.workdir.resolve()
    assert list(request.workdir.iterdir()) == []  # an empty directory, made for the call
    assert launched["schema"] == SCHEMA
    # The agent's own instructions, then the briefing; and an environment the adapter built.
    assert launched["told"] == (
        "You decompose problems into user stories.\n\n---\n\nReview the roadmap."
    )
    assert "SUPERVISORS_OWN" not in launched["environment"]
    assert "CODEX_STANDIN" in launched["environment"]
    assert await codex.adapter.version() == "codex-cli 9.9.9"


async def test_a_turn_the_provider_says_failed_is_an_error_and_a_stream_that_stops_is_not_known(
    codex: Codex,
) -> None:
    """S4-2.9: two histories with the same beginning."""
    codex.script(
        {"when": "fails", "fail": "The model could not complete the turn."},
        {"when": "stops", "vanish": True},
    )

    failed = await codex.adapter.invoke(codex.request("this one fails"))
    stopped = await codex.adapter.invoke(codex.request("this one stops"))

    assert failed.outcome is Outcome.ERRORED
    assert failed.reason == "The model could not complete the turn."
    assert failed.terminal is not None and failed.terminal.subtype == "turn.failed"
    assert stopped.outcome is Outcome.UNCERTAIN
    assert "without saying how its turn ended" in stopped.reason and stopped.unusable
    # S4-S1-1.7: what it said before it stopped is kept as evidence, apart from the
    # outcome: no terminal, so nobody takes it for an ending.
    assert stopped.terminal is None
    assert stopped.partial is not None and stopped.partial["ended"] is None
    assert stopped.partial["messages"] == ["I will read what I was given and reply."]


async def test_a_completed_turn_whose_answer_is_no_reply_keeps_what_it_used(codex: Codex) -> None:
    """S4-1.8: the call ended and is recorded; what it said is refused later, as no reply."""
    codex.script({"when": "prose", "prose": "I think the roadmap is fine."})

    result = await codex.adapter.invoke(codex.request("answer in prose"))

    assert result.outcome is Outcome.RETURNED and result.terminal is not None
    assert result.terminal.structured_output is None
    assert result.terminal.text == "I think the roadmap is fine."
    assert result.terminal.usage[0].counters is not None


async def test_a_run_in_which_a_tool_is_at_work_is_ended(codex: Codex) -> None:
    """The launch gives the model no tool. A stream that shows one is not that launch."""
    codex.script({"when": "search", "tool": "web_search", "reply": REPLY})
    started = time.monotonic()

    result = await codex.adapter.invoke(codex.request("search the web"))

    assert time.monotonic() - started < 20  # ended, not waited for
    assert result.outcome is Outcome.UNCERTAIN
    assert "a tool was at work in it (web_search)" in result.reason and result.unusable
    assert result.terminal is None and result.partial is not None


async def test_a_call_that_runs_too_long_or_cannot_be_launched(
    codex: Codex, tmp_path: Path
) -> None:
    codex.script({"when": "slow", "tool": "sleeping"})  # idles, saying nothing more

    slow = await CodexAdapter(
        str(codex.home / "codex"),
        environment={"PATH": "/usr/bin:/bin", "CODEX_STANDIN": str(codex.home)},
    ).invoke(codex.request("nothing to do with it", timeout=0.01))
    absent = await CodexAdapter(str(tmp_path / "no-such-codex")).invoke(codex.request("hello"))

    assert slow.outcome is Outcome.UNCERTAIN
    assert absent.outcome is Outcome.NOT_STARTED and "could not be launched" in absent.reason


async def test_a_result_is_said_before_the_process_is_waited_for(codex: Codex) -> None:
    """S4-1.8: cancelled after the end of the turn was read and before the caller has the
    result back, the result has already been handed over as it was classified."""
    codex.script({"when": "linger", "reply": REPLY, "linger": 30})
    heard: list[ProviderResult] = []
    adapter = CodexAdapter(
        str(codex.home / "codex"),
        environment={"PATH": "/usr/bin:/bin", "CODEX_STANDIN": str(codex.home)},
        grace=30.0,
    )
    call = asyncio.create_task(adapter.invoke(codex.request("linger"), on_result=heard.append))
    async with asyncio.timeout(20):
        while not heard:
            await asyncio.sleep(0.05)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    [result] = heard
    assert result.outcome is Outcome.RETURNED and result.terminal is not None
    assert result.terminal.structured_output == REPLY


def test_what_a_pass_of_the_launch_is_a_pass_of_leaves_out_only_what_differs_by_call() -> None:
    one = launch_identity(arguments("gpt-6-luna", Path("/a/schema.json"), Path("/a/work")))
    other = launch_identity(arguments("gpt-6.2-astra", Path("/b/schema.json"), Path("/b/work")))

    assert one == other and "<per call>" in one
    assert 'web_search="disabled"' in one and "read-only" in one and "shell_tool" in one


async def test_a_call_is_never_pointed_at_a_directory_with_something_in_it(codex: Codex) -> None:
    """S4-S1-1.6: a checkout, say. Nothing is launched."""
    codex.script({"when": "x", "reply": REPLY})
    request = codex.request("look at this")
    request.workdir.mkdir(parents=True)
    (request.workdir / "secret.py").write_text("KEY = 1\n")
    a_file = codex.request("look at that")
    a_file.workdir.parent.mkdir(parents=True, exist_ok=True)
    a_file.workdir.write_text("not a directory")

    for refused in (request, a_file):
        result = await codex.adapter.invoke(refused)
        assert result.outcome is Outcome.NOT_STARTED
        assert "not an empty directory made for this call" in result.reason

    assert not (codex.home / "launched.jsonl").exists()
    empty = codex.request("an empty one is fine")
    empty.workdir.mkdir(parents=True)
    assert (await codex.adapter.invoke(empty)).outcome is Outcome.RETURNED


async def test_a_group_whose_leader_was_reaped_is_never_signalled(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S1-1.8: a CLI that exits by itself is waited for and not signalled; one that
    lingers past its grace is ended while its leader is still there to hold the number."""
    from relay.providers import codex as module

    signalled: list[int] = []
    real = module.os.killpg
    monkeypatch.setattr(
        module.os, "killpg", lambda group, sig: (signalled.append(group), real(group, sig))
    )
    codex.script({"when": "quick", "reply": REPLY}, {"when": "slow", "reply": REPLY, "linger": 30})

    quick = await codex.adapter.invoke(codex.request("quick"))
    assert quick.outcome is Outcome.RETURNED and signalled == []

    started = time.monotonic()
    slow = await codex.adapter.invoke(codex.request("slow"))
    assert slow.outcome is Outcome.RETURNED and len(signalled) == 1
    assert time.monotonic() - started < 15


async def test_a_tool_first_seen_as_an_update_ends_the_run(codex: Codex) -> None:
    """S4-S1-2.2: the reader and the suite use one rule for what is a tool at work."""
    codex.script({"when": "plan", "updated": "todo_list", "reply": REPLY})

    result = await codex.adapter.invoke(codex.request("make a plan"))

    assert result.outcome is Outcome.UNCERTAIN and result.terminal is None
    assert "a tool was at work in it (todo_list)" in result.reason
    read = read_codex(
        [
            json.dumps({"type": "item.updated", "item": {"type": "todo_list"}}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}}),
            json.dumps({"type": "turn.completed", "usage": {}}),
        ]
    )
    assert [each["type"] for each in read.tools] == ["todo_list"]


async def test_the_clis_whole_error_output_is_kept_with_a_completed_turn(codex: Codex) -> None:
    """S4-S1-2.3: through the end of the process, not a sample taken before it."""
    codex.script(
        {"when": "late", "reply": REPLY, "stderr_after": "said after the turn\n", "linger": 1}
    )

    result = await codex.adapter.invoke(codex.request("late"))

    assert result.terminal is not None
    assert "said after the turn" in result.terminal.envelope["complaints"]


async def test_a_relative_working_directory_is_one_place_to_the_process_and_the_cli(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S1-2.6, at the adapter itself: the process is started in it and the CLI is told
    it, and both are the same absolute place."""
    import dataclasses

    codex.script({"when": "here", "reply": REPLY})
    monkeypatch.chdir(codex.home)
    request = dataclasses.replace(codex.request("here"), workdir=Path("relative-work"))

    result = await codex.adapter.invoke(request)

    assert result.outcome is Outcome.RETURNED
    [launched] = codex.launched()
    told = Path(launched["argv"][launched["argv"].index("-C") + 1])
    assert told.is_absolute() and told == (codex.home / "relative-work").resolve()
    assert Path(launched["cwd"]).resolve() == told


async def test_what_comes_after_the_end_of_the_turn_is_kept_and_leaves_the_reply_alone(
    codex: Codex,
) -> None:
    """S4-S1-3.2, at the adapter."""
    codex.script({"when": "after", "reply": REPLY, "stdout_after": ["a trailing line"]})

    result = await codex.adapter.invoke(codex.request("after"))

    assert result.outcome is Outcome.RETURNED and result.terminal is not None
    assert result.terminal.structured_output == REPLY
    assert [each.strip() for each in result.terminal.envelope["after_the_end"]] == [
        "a trailing line"
    ]
    assert (
        result.terminal.envelope["complaints_written"]
        == result.terminal.envelope["complaints_kept"]
    )


async def test_a_working_directory_that_cannot_be_made_is_nothing_launched(
    codex: Codex, tmp_path: Path
) -> None:
    """S4-S1-3.3."""
    import dataclasses

    codex.script({"when": "x", "reply": REPLY})
    blocked = tmp_path / "a-file"
    blocked.write_text("x")
    request = dataclasses.replace(codex.request("x"), workdir=blocked / "under" / "it")

    result = await codex.adapter.invoke(request)

    assert result.outcome is Outcome.NOT_STARTED and "could not be made" in result.reason
    assert not (codex.home / "launched.jsonl").exists()


@pytest.mark.parametrize(
    ("said", "is_throttled"),
    [
        (
            "The 'no-such-model-xyz' model is not supported when using Codex with a ChatGPT account.",
            False,
        ),
        ("stream disconnected before completion: Rate limit reached for requests", True),
        ("You've hit your usage limit. Upgrade or try again later.", True),
        ("unexpected status 429 Too Many Requests", True),
        ("The service is overloaded, please try again", True),
        ("rate-limited", True),
        ("The '429' model is not supported when using Codex with a ChatGPT account.", False),
        ("The 'overloaded' model is not supported when using Codex with a ChatGPT account.", False),
        ("You've hit your usage limit. It's reset at noon.", True),
        ('upstream error: {"message":"You have hit your usage limit"}', True),
        (None, False),
    ],
)
def test_a_failed_turn_is_throttled_only_when_it_says_so(
    said: str | None, is_throttled: bool
) -> None:
    """S5-1.5: read from the provider's own words. The recorded real failure is a model
    that does not exist, and is an ordinary error."""
    assert throttled(said) is is_throttled


def test_the_real_failed_turn_is_not_throttled() -> None:
    read = read_codex((FIXTURES / "real-0.167.1-turn-failed.jsonl").read_text().splitlines())

    assert not throttled(read.as_ended().terminal_reason)


async def test_a_launch_callback_that_raises_leaves_no_client_running(codex: Codex) -> None:
    """I-6-R2.5: the callback is inside the lifetime that ends the process."""
    import os
    import time

    codex.script({"when": "anything", "reply": REPLY, "linger": 30})
    launched: list[int] = []

    class CannotNote(Exception):
        pass

    def on_start(group: int) -> None:
        launched.append(group)
        raise CannotNote

    with pytest.raises(CannotNote):
        await codex.adapter.invoke(codex.request("anything"), on_start=on_start)

    [group] = launched
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)  # noqa: ASYNC251
    with pytest.raises(ProcessLookupError):
        os.killpg(group, 0)
