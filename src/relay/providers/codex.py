"""The Codex CLI as a provider, on its own terms (specification 3.3).

Nothing here is taken from the Claude adapter by assumption: what `codex exec` takes and
emits was read from `codex-cli 0.167.1` itself, and is said where it is used.

The launch is for a role that reads what it is told and writes a reply: no repository, an
empty directory, the read-only sandbox, web search off, and every feature that gives the
model a tool switched off. Not every one obeys: 0.167.1 keeps `unified_exec` on whatever
it is told, and still tells the model it has an `exec` function and can start other
agents. With `shell_tool` and `code_mode_host` off, `exec` fails closed when called. What
the launch is worth is therefore shown by what a call is seen to do, by the suite in
`codex_suite`, and not by the list of what was switched off. A run in whose stream any
tool item appears is not the run that was launched, and is ended.

The stream does not say which model answered or what the call cost. Neither is supplied
here: the model billed is unknown, the charge is unknown, and the counters are kept under
the names Codex gives them.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import signal
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay.providers.claude import (
    _NEEDED_TO_START,
    Outcome,
    ProviderResult,
    ProviderUnavailable,
    Request,
    resolved,
)
from relay.providers.stream import ModelUsage

NAME = "codex"
# Every feature of 0.167.1 that gives a model a tool or a way to act, switched off for a
# role that only reads and replies. A feature added by a later version is not in this
# list: the stream is watched for any tool item, and a run that shows one is ended.
FEATURES_OFF = (
    "shell_tool",
    "unified_exec",
    "code_mode_host",
    "multi_agent",
    "goals",
    "browser_use",
    "browser_use_external",
    "in_app_browser",
    "computer_use",
    "apps",
    "plugins",
    "remote_plugin",
    "image_generation",
    "view_image",
    "skill_search",
    "tool_suggest",
    "sleep_tool",
    "hooks",
)
# The kinds of item a model's own words and thinking come as. Anything else in the
# stream is a tool at work.
_WORDS = ("agent_message", "reasoning", "error")
# How much of what the CLI writes on its error output is kept: the whole of it, through
# the end of the process, up to this. Planted values are looked for in all of it.
_COMPLAINTS_KEPT = 4 * 1024 * 1024


def tool_item(event: Any) -> dict[str, Any] | None:
    """The item an event carries if it is a tool at work, whatever the event is: started,
    updated, completed, or a kind a later version adds. One rule, for the adapter that
    ends a run and for the suite that judges one."""
    if not isinstance(event, dict) or not str(event.get("type", "")).startswith("item."):
        return None
    item = event.get("item")
    if not isinstance(item, dict) or item.get("type") in _WORDS:
        return None
    return item


_ASKING_FOR = 30.0
_ONE_LINE_LIMIT = 64 * 1024 * 1024


@dataclass(frozen=True)
class CodexEnded:
    """How a Codex call ended, as its stream said: completed or failed, with the events
    kept as they came."""

    envelope: dict[str, Any]

    @property
    def succeeded(self) -> bool:
        return self.envelope.get("ended") == "turn.completed"

    @property
    def subtype(self) -> str | None:
        ended = self.envelope.get("ended")
        return ended if isinstance(ended, str) else None

    @property
    def terminal_reason(self) -> str | None:
        failure = self.envelope.get("failure")
        return failure if isinstance(failure, str) else None

    @property
    def session_id(self) -> str | None:
        thread = self.envelope.get("thread_id")
        return thread if isinstance(thread, str) else None

    @property
    def text(self) -> str | None:
        """The last thing the model said before the turn ended."""
        said = self.envelope.get("messages") or []
        return said[-1] if said and isinstance(said[-1], str) else None

    @property
    def structured_output(self) -> Any:
        """The reply, if the last message is one: an object, as the schema asks for one.
        A last message that is prose, or JSON that is no object, is no reply."""
        if not self.succeeded or self.text is None:
            return None
        try:
            reply = json.loads(self.text)
        except ValueError:
            return None
        return reply if isinstance(reply, dict) else None

    @property
    def provider_cost_usd(self) -> Decimal | None:
        return None  # the stream gives none, and none is made up

    @property
    def usage(self) -> tuple[ModelUsage, ...]:
        counted = self.envelope.get("usage")
        if not isinstance(counted, dict):
            return ()
        counters = {
            str(name): value
            for name, value in counted.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        if not counters:
            return ()
        return (
            ModelUsage(
                # Which model was billed is not in the stream.
                model=None,
                input_tokens=None,
                output_tokens=None,
                cache_read_tokens=None,
                cache_write_tokens=None,
                cache_write_5m_tokens=None,
                cache_write_1h_tokens=None,
                provider_cost_usd=None,
                counters=counters,
            ),
        )


@dataclass(frozen=True)
class Read:
    """What a Codex stream has said so far."""

    thread_id: str | None = None
    messages: tuple[str, ...] = ()
    # Items that are a tool at work, as they came.
    tools: tuple[dict[str, Any], ...] = ()
    ended: str | None = None
    failure: str | None = None
    usage: dict[str, Any] | None = None
    events: tuple[dict[str, Any], ...] = ()

    def with_line(self, line: str) -> Read:
        try:
            event = json.loads(line)
        except ValueError:
            return self
        if not isinstance(event, dict) or self.ended is not None:
            # Nothing after the end of the turn is part of the turn.
            return self
        kind, more = event.get("type"), dict(self.__dict__)
        more["events"] = (*self.events, event)
        if kind == "thread.started" and isinstance(event.get("thread_id"), str):
            more["thread_id"] = event["thread_id"]
        elif str(kind).startswith("item."):
            item = event.get("item")
            if (tool := tool_item(event)) is not None:
                more["tools"] = (*self.tools, tool)
            elif (
                kind == "item.completed"
                and isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                more["messages"] = (*self.messages, item["text"])
        elif kind == "turn.completed":
            more["ended"] = "turn.completed"
            more["usage"] = event.get("usage") if isinstance(event.get("usage"), dict) else None
        elif kind == "turn.failed":
            error = event.get("error")
            more["ended"] = "turn.failed"
            more["failure"] = (
                str(error.get("message")) if isinstance(error, dict) else "the turn failed"
            )
            more["usage"] = event.get("usage") if isinstance(event.get("usage"), dict) else None
        return Read(**more)

    def as_ended(self, complaints: str = "") -> CodexEnded:
        return CodexEnded(
            {
                "provider": NAME,
                # What the CLI said on its error output: where a tool that was refused
                # is said to have been refused.
                "complaints": complaints,
                "thread_id": self.thread_id,
                "ended": self.ended,
                "failure": self.failure,
                "usage": self.usage,
                "messages": list(self.messages),
                "events": list(self.events),
            }
        )


def read_codex(lines: Iterable[str]) -> Read:
    read = Read()
    for line in lines:
        read = read.with_line(line)
    return read


def arguments(model: str, schema: Path, workdir: Path, effort: str | None = None) -> list[str]:
    """What `codex exec` is launched with, after the binary: every one of them is part of
    what a pass of the bounds is a pass of. The reasoning effort, where one is asked for,
    is named apart in the runtime, as the model is."""
    return [
        "exec",
        "--json",
        "--output-schema", str(schema),
        "-s", "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        # Nothing is taken from the user's configuration or rules.
        "--ignore-user-config",
        "--ignore-rules",
        # The provider's own search and page fetching run on the provider's side, where
        # no sandbox of this host reaches: off.
        "-c", 'web_search="disabled"',
        *(part for feature in FEATURES_OFF for part in ("--disable", feature)),
        *(("-c", f'model_reasoning_effort="{effort}"') if effort else ()),
        "-m", model,
        "-C", str(workdir),
        "-",
    ]  # fmt: skip


class CodexAdapter:
    name = NAME

    def __init__(
        self,
        binary: str = "codex",
        environment: Mapping[str, str] | None = None,
        grace: float = 2.0,
    ) -> None:
        self._binary = resolved(binary)
        self._environment = dict(
            {name: value for name, value in os.environ.items() if name in _NEEDED_TO_START}
            if environment is None
            else environment
        )
        self._grace = grace

    @property
    def executable(self) -> str:
        return self._binary

    @property
    def environment_names(self) -> tuple[str, ...]:
        """The names of the variables a run is given: part of what a pass is a pass of."""
        return tuple(sorted(self._environment))

    async def version(self) -> str:
        """The installed CLI's version, asked now."""
        try:
            process = await asyncio.create_subprocess_exec(
                self._binary,
                "--version",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment,
            )
        except OSError as failure:
            raise ProviderUnavailable(f"the Codex CLI could not be run: {failure}") from None
        try:
            answered, _ = await asyncio.wait_for(process.communicate(), _ASKING_FOR)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            raise ProviderUnavailable("the Codex CLI did not answer --version in time") from None
        if process.returncode != 0:
            raise ProviderUnavailable("the Codex CLI did not answer --version")
        return answered.decode(errors="replace").strip()

    def version_now(self) -> str:
        """The same, asked without an event loop: by a worker working out, at the moment
        it would launch, which runtime a pass would have to be of."""
        try:
            answered = subprocess.run(
                [self._binary, "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                env=self._environment,
                timeout=_ASKING_FOR,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as failure:
            raise ProviderUnavailable(
                f"the Codex CLI could not be asked its version: {failure}"
            ) from None
        if answered.returncode != 0:
            raise ProviderUnavailable("the Codex CLI did not answer --version")
        return answered.stdout.decode(errors="replace").strip()

    def prompt(self, request: Request) -> str:
        """What the run is told: the agent's own instructions, as its definition has them,
        and then the briefing. `codex exec` is given no agent by name."""
        return f"{request.definition.prompt.rstrip()}\n\n---\n\n{request.briefing}"

    async def invoke(
        self,
        request: Request,
        *,
        on_event: Callable[[Any], None] | None = None,
        on_start: Callable[[int], None] | None = None,
        on_result: Callable[[ProviderResult], None] | None = None,
        checked: bool = True,
    ) -> ProviderResult:
        """One call. The outcome is what the stream is evidence of: a turn that completed
        returned; a turn the provider said failed errored; a stream that ends with
        neither is a call nobody knows the end of."""
        with contextlib.ExitStack() as held:
            # Everything that can fail before the process is started fails as that:
            # nothing was launched, and nothing was paid for.
            try:
                scratch = held.enter_context(tempfile.TemporaryDirectory(prefix="relay-codex-"))
                schema = Path(scratch) / "reply.schema.json"
                schema.write_text(json.dumps(dict(request.schema)))
            except OSError as cannot:
                return ProviderResult(
                    Outcome.NOT_STARTED,
                    reason=f"the call could not be set up: {cannot}. Nothing was launched",
                )
            # A directory with nothing in it, made for this call: a run is never pointed
            # at a checkout, or at anything left there by another.
            # One place, named the same to the process and to the CLI, wherever the
            # supervisor itself happens to be.
            request = dataclasses.replace(request, workdir=request.workdir.resolve())
            try:
                request.workdir.mkdir(parents=True)
            except FileExistsError:
                if not request.workdir.is_dir() or any(request.workdir.iterdir()):
                    return ProviderResult(
                        Outcome.NOT_STARTED,
                        reason=f"the working directory {request.workdir} is not an empty "
                        "directory made for this call: nothing was launched",
                    )
            except OSError as cannot:
                return ProviderResult(
                    Outcome.NOT_STARTED,
                    reason=f"the working directory {request.workdir} could not be made: "
                    f"{cannot}. Nothing was launched",
                )
            with tempfile.TemporaryFile() as complaints:
                try:
                    process = await asyncio.create_subprocess_exec(
                        self._binary,
                        *arguments(request.model, schema, request.workdir, request.effort),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=complaints,
                        cwd=request.workdir,
                        env=self._environment,
                        start_new_session=True,
                        limit=_ONE_LINE_LIMIT,
                    )
                except OSError as failure:
                    return ProviderResult(
                        Outcome.NOT_STARTED, reason=f"could not be launched: {failure}"
                    )
                group = process.pid
                read, reason, result = Read(), "", None
                try:
                    # Inside the lifetime that ends the process however this is left: a
                    # callback that raises leaves no client running (I-6-R2.5).
                    if on_start is not None:
                        on_start(group)
                    try:
                        async with asyncio.timeout(request.timeout):
                            assert process.stdin is not None and process.stdout is not None
                            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                                process.stdin.write(self.prompt(request).encode())
                                await process.stdin.drain()
                            process.stdin.close()
                            async for raw in process.stdout:
                                before = len(read.events)
                                read = read.with_line(raw.decode(errors="replace"))
                                if on_event is not None:
                                    for event in read.events[before:]:
                                        on_event(event)
                                if read.tools:
                                    used = sorted({str(each.get("type")) for each in read.tools})
                                    reason = (
                                        "the run was not confined as asked: a tool was at "
                                        f"work in it ({', '.join(used)})"
                                    )
                                if read.ended is not None or reason:
                                    break
                    except TimeoutError:
                        reason = f"no result within {request.timeout} seconds"
                    if read.ended is not None and not reason:
                        ended = read.as_ended()
                        result = ProviderResult(
                            Outcome.RETURNED
                            if ended.succeeded
                            else Outcome.THROTTLED
                            if throttled(ended.terminal_reason)
                            else Outcome.ERRORED,
                            ended,
                            reason="" if ended.succeeded else (ended.terminal_reason or ""),
                            process_group=group,
                        )
                        if on_result is not None:
                            on_result(result)
                        # The reply and the usage are what they were at the end of the
                        # turn. Whatever the CLI writes after it is kept too, as it came,
                        # through the end of the process: not part of the reply, and
                        # evidence of what the run did.
                        after: list[str] = []
                        with contextlib.suppress(TimeoutError):
                            async with asyncio.timeout(self._grace):
                                assert process.stdout is not None
                                async for raw in process.stdout:
                                    after.append(raw.decode(errors="replace"))
                                await process.wait()
                        ended.envelope["after_the_end"] = after
                finally:
                    # The group is this call's to end while its leader has not been
                    # reaped: until then its number cannot be anyone else's. A leader
                    # that exited by itself and has been reaped is not signalled.
                    if process.returncode is None:
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            os.killpg(group, signal.SIGKILL)
                        await asyncio.shield(process.wait())
                if result is not None:
                    # What the CLI wrote on its error output, all of it, read now that
                    # the process has ended: a diagnostic written while it was being
                    # waited for is in it too.
                    complaints.seek(0, os.SEEK_END)
                    written = complaints.tell()
                    complaints.seek(0)
                    assert result.terminal is not None
                    result.terminal.envelope["complaints"] = complaints.read(
                        _COMPLAINTS_KEPT
                    ).decode(errors="replace")
                    # Kept up to a limit, and said to be so when there was more: what
                    # was not kept is not something anyone can say was looked at.
                    result.terminal.envelope["complaints_written"] = written
                    result.terminal.envelope["complaints_kept"] = min(written, _COMPLAINTS_KEPT)
                    return result
                complaints.seek(0, os.SEEK_END)
                written = complaints.tell()
                complaints.seek(0)
                whole = complaints.read(_COMPLAINTS_KEPT).decode(errors="replace")
                said = whole[-2000:].strip()
                reason = reason or "the run ended without saying how its turn ended"
                return ProviderResult(
                    Outcome.UNCERTAIN,
                    None,
                    # What it said before it stopped is kept as evidence, apart from the
                    # outcome: it is no reply, and says nothing of how the call ended.
                    partial=(
                        {
                            **read.as_ended(whole).envelope,
                            "complaints_written": written,
                            "complaints_kept": min(written, _COMPLAINTS_KEPT),
                        }
                        if read.events
                        else None
                    ),
                    reason=f"{reason}: {said}" if said else reason,
                    process_group=group,
                    unusable=reason,
                )


def launch_identity(arguments_: Sequence[str]) -> list[str]:
    """The launch's arguments with what differs from call to call taken out: the schema's
    file and the working directory, which are made for each call. The model is not taken
    out here; a pass names the model it was tried with beside this."""
    kept, skip = [], False
    for each in arguments_:
        if skip:
            kept.append("<per call>")
            skip = False
            continue
        if each.startswith("model_reasoning_effort="):
            # Named apart in the runtime, as the model is.
            kept.append("model_reasoning_effort=<per call>")
            continue
        kept.append(each)
        skip = each in ("--output-schema", "-C", "-m")
        # The model is named apart, in the runtime: here it is a placeholder like the
        # paths, so that the launch's own shape is one digest.
    return kept


# What a failed Codex turn says when it was refused for the rate limit or the service's
# load. Read from the provider's own words: a failure said otherwise is an ordinary error.
# A status is read only as a status: a model, a path or a name that happens to be 429 is
# not one (S5-S2A-1.7).
_THROTTLED = re.compile(
    r"rate.?limit|usage limit|too many requests|overloaded|status:? ?429\b|\b429 too many",
    re.IGNORECASE,
)


# What a diagnostic quotes (a model's name, a path) is its argument and not its words: a
# model named `overloaded` is not an overload (S5-S2A-2.9).
# A diagnostic's arguments are quoted singly or in backticks, and a quote opens and closes
# outside a word: the apostrophe of "you've" is neither. What is in double quotes is a
# message the CLI passes on, the provider's own explanation, and is read (S5-S2A-3.8).
_QUOTED = re.compile(r"(?<!\w)'[^']*'(?!\w)|`[^`]*`")


def throttled(reason: str | None) -> bool:
    return reason is not None and _THROTTLED.search(_QUOTED.sub("", reason)) is not None
