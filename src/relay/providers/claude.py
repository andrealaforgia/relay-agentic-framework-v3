"""Calling Claude Code headless, once, and saying truthfully how the call ended.

There are four endings, and the difference between them is whether money may have been
spent and whether the result is known:

- returned: a terminal event that says success. Known, paid for.
- errored: a terminal event that says error. Known, paid for, and not a reply.
- not started: the process could not be launched. Nothing was spent.
- uncertain: it was launched and no terminal event was read. It may have completed.

The briefing goes in on standard input, the run gets an environment chosen for it and a
process group of its own, and what it was actually given (its tools, its servers) is
checked against what was asked for as soon as it says.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from relay.providers.definitions import AgentDefinition
from relay.providers.stream import Ended, Event, Limit, Started, Terminal, read_line

# The tool the CLI adds for itself when a reply has to satisfy a schema.
STRUCTURED_OUTPUT = "StructuredOutput"
_STRUCTURED_OUTPUT = STRUCTURED_OUTPUT
_ALWAYS_PASSED = (
    "--print",
    "--output-format",
    "--verbose",
    "--agents",
    "--agent",
    "--model",
    "--json-schema",
    "--session-id",
    "--tools",
    "--settings",
    "--setting-sources",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--permission-prompts",
    "--no-session-persistence",
)
_NEEDED_TO_START = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR")
_ONE_LINE_LIMIT = 64 * 1024 * 1024


class ProviderUnavailable(Exception):
    """The installed CLI cannot do what Relay would ask of it. Nothing was called."""


class Outcome(StrEnum):
    RETURNED = "returned"
    ERRORED = "errored"
    # The provider ended the run refusing it for its rate limit or its load: nothing was
    # got. Only a definite failure that says so; a notice of limits in a run that
    # succeeded or was cut off is evidence, and changes nothing (S5-1.5).
    THROTTLED = "throttled"
    NOT_STARTED = "not_started"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class Confinement:
    """What a run may do: the built-in tools that exist for it at all, and the settings
    that bound them. Decided by Relay for the role, never by the agent definition."""

    tools: tuple[str, ...]
    settings: Mapping[str, Any]


@dataclass(frozen=True)
class Request:
    # Chosen by Relay before the call, and used as the provider's session id.
    invocation_id: uuid.UUID
    definition: AgentDefinition
    model: str
    briefing: str
    schema: Mapping[str, Any]
    workdir: Path
    confinement: Confinement
    timeout: float
    effort: str | None = None
    budget_usd: Decimal | None = None
    # The CLI the run's bounds were shown to hold for, as that CLI says of itself. A run
    # that starts and reports another is not the run that was admitted.
    cli_version: str | None = None


@dataclass(frozen=True)
class ProviderResult:
    outcome: Outcome
    terminal: Ended | None = None
    reason: str = ""
    process_group: int | None = None
    started: Started | None = None
    # For a result that arrived: why it must not be used all the same.
    unusable: str = ""
    # What a run said before nobody knew how it ended: kept as evidence, and no part of
    # an outcome. A result with this and no terminal is still a call whose end is not
    # known, whoever brings it and however late.
    partial: Mapping[str, Any] | None = None
    # What the provider said of its limits during the run, in order (S5-S2A-1.5).
    limits: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Capabilities:
    version: str
    flags: frozenset[str] = field(default_factory=frozenset)


# How long the CLI is given to say its version or its help.
_ASKING_FOR = 30.0


def resolved(binary: str) -> str:
    """The file a name leads to now, every link followed; the name itself if it leads
    nowhere, which then fails where it is launched."""
    found = shutil.which(binary)
    return os.path.realpath(found) if found else binary


class ClaudeAdapter:
    name = "claude"

    def __init__(
        self,
        binary: str = "claude",
        environment: Mapping[str, str] | None = None,
        grace: float = 2.0,
    ) -> None:
        # The installation itself, found once: where the name leads when this adapter is
        # made, with every link followed. An update that points the name at another
        # version does not change what this adapter launches, and the version asked, the
        # pass recorded and the run launched are all of this one file.
        self._binary = resolved(binary)
        # Given nothing, a run gets nothing of the supervisor's but what it needs to start.
        self._environment = dict(
            {name: value for name, value in os.environ.items() if name in _NEEDED_TO_START}
            if environment is None
            else environment
        )
        # How long a run that has reported its result is given to exit by itself.
        self._grace = grace
        self._capabilities: Capabilities | None = None

    @property
    def executable(self) -> str:
        """The file this adapter launches and asks."""
        return self._binary

    async def capabilities(self) -> Capabilities:
        """What the installed CLI says of itself. Asked once."""
        if self._capabilities is None:
            version = await self._ask("--version")
            flags = frozenset(re.findall(r"--[a-z][a-z-]*", await self._ask("--help")))
            self._capabilities = Capabilities(version.strip(), flags)
        return self._capabilities

    async def version(self) -> str:
        """The installed CLI's version, asked now: it can be replaced while Relay runs."""
        return (await self._ask("--version")).strip()

    async def _ask(self, flag: str) -> str:
        try:
            process = await asyncio.create_subprocess_exec(
                self._binary,
                flag,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment,
            )
        except OSError as failure:
            raise ProviderUnavailable(f"the Claude CLI could not be run: {failure}") from None
        try:
            answered, _ = await asyncio.wait_for(process.communicate(), _ASKING_FOR)
        except TimeoutError:
            # It started and does not answer. It is not waited for for ever, and not
            # left behind either.
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            raise ProviderUnavailable(f"the Claude CLI did not answer {flag} in time") from None
        if process.returncode != 0:
            raise ProviderUnavailable(f"the Claude CLI did not answer {flag}")
        return answered.decode(errors="replace")

    def command(self, request: Request) -> list[str]:
        tools = list(request.confinement.tools)
        definition = {
            request.definition.name: {
                "description": request.definition.description,
                "prompt": request.definition.prompt,
                # The role's tools, whatever the definition's own file asked for, and the
                # one by which a reply is given in the form its schema asks for. An agent
                # whose own list leaves that one out cannot give a structured answer at
                # all: the real CLI then returns prose, and every reply is refused.
                "tools": [*tools, _STRUCTURED_OUTPUT],
            }
        }
        return [
            self._binary,
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--agents", json.dumps(definition),
            "--agent", request.definition.name,
            "--model", request.model,
            "--json-schema", json.dumps(dict(request.schema)),
            "--session-id", str(request.invocation_id),
            "--tools", ",".join(tools),
            "--settings", json.dumps(dict(request.confinement.settings)),
            # Nothing is taken from the user's, the project's or the working directory's
            # settings, servers, skills or commands.
            "--setting-sources", "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--permission-prompts", "none",
            "--no-session-persistence",
            *(["--effort", request.effort] if request.effort is not None else []),
            *(["--max-budget-usd", str(request.budget_usd)] if request.budget_usd is not None else []),
        ]  # fmt: skip

    async def invoke(
        self,
        request: Request,
        *,
        on_event: Callable[[Event], None] | None = None,
        on_start: Callable[[int], None] | None = None,
        on_result: Callable[[ProviderResult], None] | None = None,
        checked: bool = True,
    ) -> ProviderResult:
        if checked:
            await self._require_flags(request)
        with tempfile.TemporaryFile() as complaints:
            try:
                process = await asyncio.create_subprocess_exec(
                    *self.command(request),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=complaints,
                    cwd=request.workdir,
                    env=self._environment,
                    # A group of its own: whatever it starts is ended with it.
                    start_new_session=True,
                    limit=_ONE_LINE_LIMIT,
                )
            except OSError as failure:
                return ProviderResult(
                    Outcome.NOT_STARTED, reason=f"could not be launched: {failure}"
                )
            group = process.pid
            started: Started | None = None
            terminal: Terminal | None = None
            result: ProviderResult | None = None
            reason = ""
            limits: list[dict[str, Any]] = []
            try:
                # Told that there is a process inside what ends it: whatever the caller
                # does on hearing, and however that fails, nothing of this run is left
                # running (I-3-B2.1).
                if on_start is not None:
                    on_start(group)
                try:
                    async with asyncio.timeout(request.timeout):
                        await _say(process, request.briefing)
                        assert process.stdout is not None
                        try:
                            async for raw in process.stdout:
                                for event in read_line(raw.decode(errors="replace")):
                                    if on_event is not None:
                                        on_event(event)
                                    if isinstance(event, Started):
                                        started = event
                                        reason = _beyond(event, request)
                                    elif isinstance(event, Terminal):
                                        terminal = event
                                    elif isinstance(event, Limit):
                                        limits.append(event.info)
                                if terminal is not None or reason:
                                    break
                        except OSError as unreadable:
                            # Its output could not be read on: how it ended is not known,
                            # and what it said of its limits so far is kept (S5-S2A-3.7).
                            reason = f"its output could not be read: {unreadable}"
                except TimeoutError:
                    reason = f"no result within {request.timeout} seconds"
                if terminal is not None:
                    # Said before the process is waited for: a caller that is cut short
                    # while waiting has the result as it was classified, not the raw event.
                    result = _classified(terminal, group, started, tuple(limits))
                    if on_result is not None:
                        on_result(result)
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(self._grace):
                            await process.wait()
            finally:
                # Whatever happened, including the caller being cancelled: nothing of
                # this run is left running.
                await _end(process, group)
            if result is not None:
                return result
            complaints.seek(0)
            said = complaints.read()[-2000:].decode(errors="replace").strip()
            reason = reason or "the run ended without reporting a result"
            return ProviderResult(
                Outcome.UNCERTAIN,
                reason=f"{reason}: {said}" if said else reason,
                process_group=group,
                started=started,
                limits=tuple(limits),
            )

    async def _require_flags(self, request: Request) -> None:
        offered = (await self.capabilities()).flags
        wanted = [
            *_ALWAYS_PASSED,
            *(["--effort"] if request.effort is not None else []),
            *(["--max-budget-usd"] if request.budget_usd is not None else []),
        ]
        missing = [flag for flag in wanted if flag not in offered]
        if missing:
            # A flag that is not there is not left out quietly: what Relay records as
            # asked for must be what was asked for.
            raise ProviderUnavailable(
                f"the installed Claude CLI does not offer {', '.join(missing)}"
            )


# The API statuses the Claude CLI reports for a request refused for the rate limit (429)
# or because the service is overloaded (529).
THROTTLING_STATUSES = (429, 529)


def _classified(
    terminal: Terminal,
    group: int,
    started: Started | None,
    limits: tuple[Mapping[str, Any], ...] = (),
) -> ProviderResult:
    return ProviderResult(
        Outcome.RETURNED
        if terminal.succeeded
        else Outcome.THROTTLED
        if terminal.envelope.get("is_error") is True
        and terminal.envelope.get("api_error_status") in THROTTLING_STATUSES
        else Outcome.ERRORED,
        terminal,
        process_group=group,
        started=started,
        limits=limits,
        # A result from a run that never said what it had is kept, with what it used, and
        # is not a reply.
        unusable=""
        if started is not None
        else "the run reported a result without first saying what it had",
    )


async def _say(process: asyncio.subprocess.Process, briefing: str) -> None:
    assert process.stdin is not None
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        process.stdin.write(briefing.encode())
        await process.stdin.drain()
    process.stdin.close()


def _beyond(started: Started, request: Request) -> str:
    """What the run has that it was not given, as a reason to end it; empty if nothing.
    This is a check on a run that has already been handed its briefing: what bounds the
    run is what it was launched with, and this verifies that it took."""
    confinement = request.confinement
    if request.cli_version is not None and started.version not in request.cli_version.split():
        # Replaced between the pass being asked for and the launch: the bounds were
        # shown to hold on another CLI than the one that is running.
        return (
            f"the run is of CLI {started.version}, and its bounds were shown to hold for "
            f"{request.cli_version}"
        )
    if started.session_id != str(request.invocation_id):
        return "the run was not confined as asked: it is not the session Relay started"
    if started.tools is None or started.mcp_servers is None:
        return "the run was not confined as asked: it did not say what tools and servers it has"
    allowed = {*confinement.tools, _STRUCTURED_OUTPUT}
    tools = sorted(set(started.tools) - allowed)
    if not tools and not started.mcp_servers:
        return ""
    return (
        "the run was not confined as asked: it has "
        f"tools {tools} and servers {sorted(started.mcp_servers)} it was not given"
    )


async def _end(process: asyncio.subprocess.Process, group: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGKILL)
    # Shielded: a caller cancelled twice must still not leave the process unreaped.
    await asyncio.shield(process.wait())
