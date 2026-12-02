"""What a worker does with one piece of work: claim it, and then, as often as it is
allowed, call the provider, record what came back, and apply it.

The worker is trusted code. The model is not: it is handed a briefing, it replies, and
everything that happens to Relay's state happens here, from the reply. The model is
given no way to call Relay.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

import psycopg
from psycopg_pool import PoolTimeout

from relay.application.assignments import Assignments
from relay.application.dead_letters import DeadLetters
from relay.application.faults import MISSING, NO_PASS, Fault, Faults
from relay.application.invocations import (
    ADMISSION_UNHEARD,
    BOUNDS_NOT_SHOWN,
    CUT_SHORT_BEFORE_THE_CALL,
    STOPPED_BEFORE_THE_CALL,
    Invocations,
    Prepared,
    reply_problem,
)
from relay.application.workers import LostIdentity, WorkerSession
from relay.domain.review import SubmissionRefused
from relay.domain.story import ActionRefused
from relay.persistence.database import Connection
from relay.providers.boundary_suite import policy_stated
from relay.providers.claude import (
    Confinement,
    Outcome,
    ProviderResult,
    ProviderUnavailable,
    Request,
)
from relay.providers.confinement import boundary_digest
from relay.transport.envelope import SCHEMA_VERSION
from relay.transport.streams import Delivery, Streams, Unreadable

# How often a call is prepared again because what it was prepared from moved.
_PREPARATIONS = 3


@dataclass(frozen=True)
class Call:
    """A call a task wants made: what is recorded of it before it is admitted, and
    where and within what bounds it runs."""

    prepared: Prepared
    workdir: Path
    confinement: Confinement
    timeout: float
    budget_usd: Decimal | None = None


class Task(Protocol):
    """One kind of work, for one role."""

    async def prepare(
        self, assignment: Mapping[str, Any], grant: uuid.UUID, last_problem: str | None
    ) -> Call:
        """The call to make, under this grant. `last_problem` is why the last reply
        could not be used."""
        ...

    def problem_with(self, reply: Any) -> str | None:
        """Why a reply that arrived cannot be used, or None if it can."""
        ...

    async def retain(
        self, assignment: Mapping[str, Any], call: Call, invocation_id: uuid.UUID
    ) -> str | None:
        """Make durable whatever the call left outside its reply, before the reply is
        recorded as usable, and name it: for a build, the commit its workspace was kept
        as. None for work whose reply is all there is."""
        ...

    def discard(self, call: Call) -> None:
        """Let go of what was set up for a call that is finished with, whatever became
        of it: the tree it was to run in."""
        ...


class Provider(Protocol):
    async def invoke(
        self,
        request: Request,
        *,
        on_result: Callable[[ProviderResult], None] | None = None,
        on_start: Callable[[int], None] | None = None,
        on_event: Callable[[Any], None] | None = None,
    ) -> ProviderResult:
        """`on_start` is called when the provider has launched the call, and not before;
        `on_result` when it knows how the call ended, as it classified it; `on_event` for
        each event of its stream as it arrives, for a worker that watches for a tail."""
        ...


class Shown(Protocol):
    async def authorising(self, connection: Connection, digest: str) -> uuid.UUID | None:
        """The assessment that allows a launch within this boundary now, or None if it
        has not been shown to hold on this host, recently. Asked on the connection of
        the transaction that admits the call."""
        ...


class Worker:
    def __init__(
        self,
        session: WorkerSession,
        claims: Assignments,
        invocations: Invocations,
        provider: Provider,
        tasks: Mapping[str, Task],
        boundaries: Shown,
        runtime: Callable[[], Mapping[str, str]],
        then: Callable[[str], Awaitable[None]] | None = None,
        capture: Any = None,
        may_launch: Callable[[Connection | None], Awaitable[str | None]] | None = None,
        stated: Callable[[Connection], Awaitable[str | None]] | None = None,
        stopping: Callable[[], bool] | None = None,
        runtime_for: Callable[[Call], Mapping[str, str]] | None = None,
        digest_of: Callable[[Confinement, Mapping[str, str]], str] = boundary_digest,
        discover: Callable[[str | None, str | None], Awaitable[Mapping[str, str]]] | None = None,
    ) -> None:
        # For a provider whose bounds are a pass of the model asked for (Codex's): the
        # runtime of this call, and what a pass of it is a pass of.
        self._runtime_for = runtime_for
        self._digest_of = digest_of
        # How a later check works out a runtime as it is then: as this worker does for an
        # admission, by its own discovery and the policy stated now.
        self._discover = discover or self._discovered
        # Asked, without waiting on anything, at the moment the provider would be
        # called: every other check has waited on something, and a process told to stop
        # during the last of those waits makes no call.
        self._stopping = stopping
        # Asked before every call this worker would make, a retry included: why nothing
        # may be launched now, if anything. The process is stopping; the Redis it reads
        # is no longer the control plane's. Asked before the call is prepared, to spare
        # the preparing, and asked again in the transaction that admits the call, with
        # that transaction's connection: preparing can take long, and what is true
        # where the call becomes one is what counts.
        self._may_launch = may_launch
        # What the operator has stated of this host's remote policy, as the installation
        # has it in the transaction that admits a call.
        self._stated = stated
        # What the control plane does by itself once something has been applied: the
        # pass, which publishes a candidate, observes a red, takes up an integration.
        self._then = then
        # The log tail's capture, if this worker has one: it watches each call and can
        # never change it (slice 8).
        self._capture = capture
        self._session = session
        for task in tasks.values():
            # A task that says what this worker cannot do is told which worker it is.
            if (serving_as := getattr(task, "serving_as", None)) is not None:
                serving_as(session.worker_id)
        self._claims = claims
        # Through the session's pool: a worker always has one, whatever else it was given.
        self._letters = DeadLetters(session.pool)
        self._faults = Faults(session.pool)
        # Grants a failed handling could not give back yet, with the failure that held them.
        self._owed_back: dict[uuid.UUID, tuple[list[uuid.UUID], uuid.UUID]] = {}
        # Failures whose record was not seen to be written, kept as they were to be
        # written, to be written again as themselves.
        self._unrecorded: dict[uuid.UUID, dict[str, Any]] = {}
        # Handlings that succeeded and were not seen to be marked resolved.
        self._unresolved: set[uuid.UUID] = set()
        # Calls whose admission was asked for and whose answer was not heard.
        self._unheard: dict[uuid.UUID, uuid.UUID] = {}
        self._invocations = invocations
        self._provider = provider
        self._tasks = tasks
        self._boundaries = boundaries
        # What the provider's CLI and this host are, as a pass of a boundary names them.
        # Asked at every launch: a policy file that changed since the worker started is
        # another runtime, with no pass.
        self._runtime = runtime
        self._recording: set[asyncio.Task[str]] = set()
        self.recording_again_after = 0.5

    async def serve_once(
        self, streams: Streams, project_id: str, *, abandoned_after_ms: int = 300_000
    ) -> list[str]:
        """Read this role's commands for a project and carry out what they announce.
        Returns where each was left.

        The stream is only the announcement. What is owed is in PostgreSQL, and the pass
        announces again whatever is still wanted. So a command is acknowledged once this
        worker has dealt with it, whatever came of it; one whose worker failed part-way
        stays unacknowledged, and is taken over by whichever worker reads next after it
        has lain long enough."""
        await self.settle()
        stream = f"relay:{project_id}:cmd:{self._session.role}"
        group, consumer = self._session.role, str(self._session.worker_id)
        reclaimed = await streams.claim_abandoned(
            stream, group=group, consumer=consumer, idle_for_ms=abandoned_after_ms
        )
        for taken in reclaimed:
            await self._letters.reclaimed(
                project_id,
                streams.key(stream),
                group,
                taken.entry.entry_id,
                previous=taken.previous,
                previous_raw=taken.previous_raw,
                idle_ms=taken.idle_ms,
                consumer=consumer,
            )
        entries = [
            *(taken.entry for taken in reclaimed),
            *await streams.read(stream, group=group, consumer=consumer),
        ]
        left = []
        for entry in entries:
            if self._may_launch is not None and await self._may_launch(None) is not None:
                # Read, and not dealt with: left unacknowledged, for whichever worker
                # reads next after it has lain long enough. What it announces is owed
                # in PostgreSQL whatever becomes of the delivery.
                break
            # Before each entry: one handled earlier in the batch may have left something.
            await self.settle()
            left.append(await self._handle(streams, stream, project_id, entry))
        return left

    async def _discovered(self, model: str | None, effort: str | None) -> Mapping[str, str]:
        """The runtime a call of this model and effort would be admitted on now: worked out
        as admission works it out, for a counterpart its frozen profile among it."""
        if self._runtime_for is not None:
            probe: Any = SimpleNamespace(prepared=SimpleNamespace(model=model, effort=effort))
            return await asyncio.to_thread(self._runtime_for, probe)
        return await asyncio.to_thread(self._runtime)

    async def recheck(self) -> None:
        """Look again, with no model call, at what has stopped this worker launching."""

        async def passes(connection: Connection, boundary: str, runtime: Mapping[str, str]) -> bool:
            # The policy the runtime was worked out under must be the one stated now,
            # asked in the transaction that would clear the fault, as admission asks it
            # (S5-S2B-3.6).
            if self._stated is not None and await self._stated(connection) != runtime.get(
                "remote_policy"
            ):
                return False
            return await self._boundaries.authorising(connection, boundary) is not None

        await self._faults.recheck(self._session.worker_id, self._discover, self._digest_of, passes)

    async def settle(self) -> None:
        """Finish what failed handlings left undone in the database: grants not yet
        given back, and failures not yet seen recorded. Asked before any entry is taken
        up, and by the worker's loop whether or not its Redis may be read: none of it
        needs Redis, and until it is done the work may be held by a worker that is alive
        and not doing it, or an entry owed a burial may be handled again (S5-S1-2.1,
        S5-S1-2.2). Raises while the database does not take it."""
        for assignment_id, (held, failure_id) in list(self._owed_back.items()):
            found = await self._give_back(assignment_id, held, failure_id)
            if found is not None:
                # The grant the failure could not name when it was recorded (S5-S1-3.3).
                if failure_id in self._unrecorded:
                    self._unrecorded[failure_id]["grant_id"] = found
                else:
                    await self._letters.found(failure_id, found)
        for failure_id, failure in list(self._unrecorded.items()):
            await self._letters.failed(**failure)
            self._unrecorded.pop(failure_id)
        await self._settle_unheard()
        for attempt_id in list(self._unresolved):
            await self._letters.resolved(attempt_id)
            self._unresolved.discard(attempt_id)

    async def _settle_unheard(self) -> None:
        """Admissions whose answer was not heard: a call admitted by one was not launched,
        and is recorded so, saying nothing of the provider and counting for nothing."""
        for named, assignment_id in list(self._unheard.items()):
            # Asked under the work's lock, which an admission still committing holds: an
            # answer of "no such call" is then final (S5-S2B-1.2).
            if await self._invocations.exists(named, assignment_id):
                await self._invocations.record(
                    named, ProviderResult(Outcome.NOT_STARTED, reason=ADMISSION_UNHEARD)
                )
            self._unheard.pop(named, None)

    async def _handle(
        self, streams: Streams, stream: str, project_id: str, entry: Delivery | Unreadable
    ) -> str:
        """Deal with one entry, and acknowledge it once dealt with, whatever came of it.
        One whose handling raised is not acknowledged, so that it is handled again,
        until it has failed often enough to be buried. Acknowledging is outside what
        counts as handling: an acknowledgement lost is not the handling failing
        (S5-S1-1.5), and the next handling finds the entry dealt with."""
        group, key = self._session.role, streams.key(stream)
        known = await self._letters.disposed(key, group, entry.entry_id, self._session.worker_id)
        if known.buried:
            # Buried by a handling whose acknowledgement was lost (S5-1.1).
            await streams.acknowledge(stream, group, entry)
            return "dead-lettered already"
        if known.unresolved_by is not None:
            # A live worker's handling of it has not been resolved: its failure may be
            # waiting to be recorded, and may be the one that buries it (S5-S1-3.1).
            # Left unacknowledged, to that worker, and to whoever reads it after.
            return f"left to worker {known.unresolved_by}, whose handling of it is unresolved"
        owed = known.owed
        if owed is not None:
            # Failed often enough, and never buried: what a build before the failure and
            # its burial were one commit could leave (S5-S1-2.3). Buried now from the
            # fields Redis still holds; the work is left to its fresh announcement.
            return await self._bury(streams, stream, project_id, entry, owed)
        if isinstance(entry, Unreadable):
            return await self._bury(
                streams, stream, project_id, entry, f"it cannot be read: {entry.why}"
            )
        held: list[uuid.UUID] = []
        # Named before it starts, and its failure, if it fails, by the same name.
        attempt = uuid.uuid7()
        await self._letters.begin(key, group, entry.entry_id, attempt, self._session.worker_id)
        try:
            routed = await self._route(entry, project_id)
            if not isinstance(routed, str):
                left = (
                    await self.carry_out(routed, held)
                    if routed["kind"] in self._tasks
                    else "not work this worker does"
                )
        except LostIdentity:
            raise
        except Exception as failed:  # noqa: BLE001 - whatever it was, the entry is not dealt with
            return await self._failed(streams, stream, project_id, entry, held, failed, attempt)
        except BaseException:
            # Stopped, not failed: nothing is counted, and the entry is not kept from
            # whoever reads it next.
            with contextlib.suppress(Exception):
                await asyncio.shield(self._letters.resolved(attempt))
            raise
        await self._resolve(attempt)
        if isinstance(routed, str):
            return await self._bury(streams, stream, project_id, entry, routed)
        await streams.acknowledge(stream, group, entry)
        return left

    async def _resolve(self, attempt: uuid.UUID) -> None:
        try:
            await self._letters.resolved(attempt)
        except Exception:
            self._unresolved.add(attempt)
            raise

    async def _route(self, entry: Delivery, project_id: str) -> Mapping[str, Any] | str:
        """The work a command announces, or why it is not one this stream may carry: a
        stream is one project's and one role's, and carries only the commands that
        announced their work (S5-S1-1.4)."""
        command = entry.envelope
        version = command.get("schema_version")
        if type(version) is not int or version != SCHEMA_VERSION:
            # `true` equals 1 in Python, and is not a version (S5-S1-3.4).
            return (
                f"it is of schema version {command.get('schema_version')!r}, not {SCHEMA_VERSION}"
            )
        if command.get("message_id") != str(entry.message_id):
            # The outbox writes one identity in both places (S5-S1-2.4).
            return "its envelope names another message than its entry does"
        if command.get("message_kind") != "command":
            return "it is not a command for work"
        if command.get("project_id") != project_id:
            return "it is addressed to another project"
        if command.get("recipient") != self._session.role:
            return "it is addressed to another role"
        try:
            assignment_id = uuid.UUID(str((command.get("payload") or {}).get("assignment_id")))
        except ValueError, AttributeError:
            return "it is not a command for work"
        assignment = await self._claims.of(assignment_id)
        if assignment is None:
            return "it names no work"
        if assignment["project_id"] != project_id:
            return "it names work of another project"
        if assignment["role"] != self._session.role:
            return "it names work of another role"
        if assignment["command_message_id"] != entry.message_id:
            return "it is not the command that announced this work"
        return assignment

    async def _give_back(
        self, assignment_id: uuid.UUID, held: list[uuid.UUID], failure_id: uuid.UUID
    ) -> uuid.UUID | None:
        """Give back the grant a failed handling held, and no other, and say which grant
        that was. One whose claim was answered is named by the answer. One whose answer
        never came is named by the identity chosen for it, and by this worker: asking
        again would have answered with a grant this worker already held (S5-S1-1.2).
        Until the database takes it, this worker keeps it to give back, before it
        handles anything else."""
        answered = held[1] if len(held) > 1 else None
        try:
            found = await asyncio.shield(
                self._claims.give_back(
                    assignment_id,
                    answered or held[0],
                    held_by=None if answered else self._session.worker_id,
                )
            )
        except Exception:
            self._owed_back[assignment_id] = (held, failure_id)
            raise
        self._owed_back.pop(assignment_id, None)
        return found

    async def _failed(
        self,
        streams: Streams,
        stream: str,
        project_id: str,
        entry: Delivery,
        held: list[uuid.UUID],
        failed: Exception,
        failure_id: uuid.UUID,
    ) -> str:
        """Leave the work where something will take it up, at this failure and not the
        last (S5-2.1): the grant this handler held, and no other, is given back if it
        owns nothing. One that owns a known result keeps it, and the pass applies it;
        one whose call has an unknown end stays as the call left it. The failure is
        counted, and the third buried with it, in one commit (S5-S1-1.1)."""
        answered = held[1] if len(held) > 1 else None
        found = None
        if held:
            assignment_id = uuid.UUID(str(entry.envelope["payload"]["assignment_id"]))
            # A grant this worker could not give back is kept to give back later; the
            # failure is counted all the same.
            with contextlib.suppress(Exception):
                found = await self._give_back(assignment_id, held, failure_id)
        failure: dict[str, Any] = {
            "project_id": project_id,
            "stream": streams.key(stream),
            "group": self._session.role,
            "entry_id": entry.entry_id,
            "failure_id": failure_id,
            # The grant found, or the one the claim answered with; where neither is
            # known, only the identity proposed for it (S5-S1-2.6).
            "grant_id": found or answered,
            "grant_proposed": held[0] if held and answered is None else None,
            "worker_id": self._session.worker_id,
            "why": repr(failed),
            "fields": list(entry.fields),
            "message_id": entry.message_id,
        }
        try:
            buried = await self._letters.failed(**failure)
        except Exception:
            # Written again as itself before anything else is handled.
            self._unrecorded[failure["failure_id"]] = failure
            raise
        if buried is None:
            return f"failed: {failed!r}"
        await streams.acknowledge(stream, self._session.role, entry)
        return f"dead-lettered: {buried}"

    async def _bury(
        self,
        streams: Streams,
        stream: str,
        project_id: str,
        entry: Delivery | Unreadable,
        why: str,
    ) -> str:
        """Kept in PostgreSQL first, acknowledged after: a crash between the two leaves
        the burial on record, and the next handling of the entry only acknowledges it."""
        await self._letters.bury(
            project_id,
            streams.key(stream),
            self._session.role,
            entry.entry_id,
            fields=list(entry.fields),
            why=why,
            worker_id=self._session.worker_id,
            message_id=entry.message_id,
        )
        await streams.acknowledge(stream, self._session.role, entry)
        return f"dead-lettered: {why}"

    async def carry_out(
        self, assignment: Mapping[str, Any], held: list[uuid.UUID] | None = None
    ) -> str:
        """Do what can be done for this work now, and say where that left it: `applied`,
        or the state its last call ended in, or `refused: ...` if nothing could start.
        What was applied may leave something for the control plane to do by itself, and
        that is done before this returns."""
        left = await self._carry_out(assignment, [] if held is None else held)
        if self._then is not None and (
            left in ("applied", "finished", "handed_on")
            or left == "refused: this work is no longer wanted"
        ):
            # Something was applied, or the work was found already done: a worker cut
            # short after its result was applied never ran the pass that follows, and
            # the delivery that comes again is what runs it. A refusal for a reason
            # that still holds wakes nothing: the pass would announce the same work
            # again, to be refused again, for as long as the reason lasted.
            await self._then(str(assignment["project_id"]))
        return left

    async def _carry_out(self, assignment: Mapping[str, Any], held: list[uuid.UUID]) -> str:
        assignment_id: uuid.UUID = assignment["assignment_id"]
        task = self._tasks[assignment["kind"]]
        # Chosen before asking, so that a grant whose commit this worker never heard of
        # can still be named, and given back (S5-3.2).
        held.append(uuid.uuid7())
        try:
            grant = await self._claims.claim(
                self._session.principal, assignment_id, self._session.worker_id, held[-1]
            )
        except ActionRefused as refused:
            return f"refused: {refused}"
        held.append(grant)
        # A call for this work may already have given nothing, under this grant or an
        # earlier one: the next briefing says what was wrong with it.
        problem = await self._invocations.last_problem(assignment_id)
        stale = 0
        prepared: list[Call] = []
        try:
            while True:
                if self._may_launch is not None and (held_back := await self._may_launch(None)):
                    await self._claims.give_back(assignment_id, grant)
                    return f"refused: {held_back}"
                try:
                    call = await task.prepare(assignment, grant, problem)
                except BaseException as failed:
                    # Nothing will be done under this grant by a worker that could not
                    # so much as prepare the call, or was stopped while it did. The grant
                    # is handed back, if it owns nothing, so that the work is not left
                    # with a worker that is alive and not doing it.
                    await asyncio.shield(self._claims.give_back(assignment_id, grant))
                    if isinstance(failed, ActionRefused | SubmissionRefused):
                        return f"refused: {failed}"
                    raise
                prepared.append(call)
                try:
                    runtime = (
                        self._runtime_for(call)
                        if self._runtime_for is not None
                        else self._runtime()
                    )
                except OSError as unreadable:
                    # A policy file that cannot be read says nothing of what bounds a
                    # run here. Nothing is launched, and the grant is not left with a
                    # worker that will do nothing under it.
                    await self._claims.give_back(assignment_id, grant)
                    why = f"what bounds a run on this host cannot be read: {unreadable}"
                    await _cannot_serve(task, assignment, why)
                    return f"refused: {why}"
                if not policy_stated(runtime.get("remote_policy")):
                    # Part of what bounds a run is policy this host may be given from
                    # elsewhere, which Relay cannot read. Until the operator has stated
                    # what it is, nothing is launched.
                    await self._claims.give_back(assignment_id, grant)
                    if self._stated is not None and policy_stated(await self._stated_now()):
                        # Stated, and not yet read here: nothing is said of this host
                        # (S4-S3A-3.4).
                        return "refused: the statement of policy has not been read here yet"
                    why = "nobody has stated what policy this host is given from elsewhere"
                    await _cannot_serve(task, assignment, why)
                    return f"refused: {why}"
                boundary = self._digest_of(call.confinement, runtime)

                async def authorised(
                    connection: Connection,
                    boundary: str = boundary,
                    policy: str | None = runtime.get("remote_policy"),
                ) -> uuid.UUID | str | None:
                    # Why not, said as itself: a worker that is stopping, or reads another
                    # Redis, says nothing of what its host can serve (S4-S3A-2.5).
                    if self._may_launch is not None and (
                        held := await self._may_launch(connection)
                    ):
                        return held
                    if self._stated is not None and await self._stated(connection) != policy:
                        # The statement was changed after this call's bounds were worked
                        # out from it. A pass of those bounds says nothing of these.
                        return "the statement of policy changed while the call was prepared"
                    # No call is made within bounds nobody has seen hold here: not on a
                    # new version of the CLI, not under changed settings, not after a
                    # pass has gone stale or a later run of the suite has failed. Asked
                    # where the call is admitted, after admission has its locks.
                    return await self._boundaries.authorising(connection, boundary)

                named = uuid.uuid7()
                try:
                    admission = await self._invocations.admit(
                        self._session,
                        assignment_id,
                        grant,
                        call.prepared,
                        authorised=authorised,
                        invocation_id=named,
                        clears_fault=boundary,
                    )
                except Exception:
                    # Whether it committed is not known here. If it did, the call it
                    # admitted was never launched, and is said to be (S5-3.2).
                    self._unheard[named] = assignment_id
                    with contextlib.suppress(Exception):
                        await self._settle_unheard()
                    raise
                if admission.outcome == "stale" and stale < _PREPARATIONS:
                    # What the briefing was written from moved while it was being written.
                    stale += 1
                    continue
                if admission.outcome == "refused" and admission.reason == BOUNDS_NOT_SHOWN:
                    # Said with the boundary it lacked: a pass of that, and nothing else,
                    # repairs it (S4-S3B-3.5).
                    await _cannot_serve(task, assignment, BOUNDS_NOT_SHOWN, boundary)
                    # The host's fault, kept as what it is, with its remedy, against the
                    # boundary it lacked (S5-3.5, S5-S2B-1.3).
                    missing = runtime.get("cli") == "unavailable"
                    await self._faults.found(
                        Fault(
                            self._session.worker_id,
                            boundary,
                            runtime,
                            dataclasses.asdict(call.confinement),
                            MISSING if missing else NO_PASS,
                            "its CLI does not answer"
                            if missing
                            else f"{BOUNDS_NOT_SHOWN}: {runtime.get('cli')}",
                            assignment["kind"] == "counterpart",
                            assignment["feature_id"],
                            str(assignment["project_id"]),
                            call.prepared.model,
                            call.prepared.effort,
                            (assignment.get("issued_on") or {}).get("exchange_id"),
                        )
                    )
                if admission.outcome in ("refused", "stale"):
                    # Nothing will be done under this grant now. If it owns nothing, it
                    # is handed back, so that the work can be taken up again when
                    # whatever refused it has cleared.
                    await self._claims.give_back(assignment_id, grant)
                    return f"refused: {admission.reason}"
                if admission.outcome == "finished":
                    return "finished"
                assert admission.invocation_id is not None
                if admission.outcome == "apply":
                    # A result is already known for this work. Nothing is called.
                    return await self._invocations.apply(admission.invocation_id, self._session)
                state = await self._call(
                    admission.invocation_id, task, assignment, call, runtime.get("cli")
                )
                if state == "returned":
                    state = await self._invocations.apply(admission.invocation_id, self._session)
                    if state != "rejected":
                        return state
                    problem = await self._invocations.reason_of(admission.invocation_id)
                elif state in ("errored", "rejected"):
                    problem = await self._invocations.reason_of(admission.invocation_id)
                else:
                    return state
                # The call gave nothing usable. Whether another is allowed is admission's
                # to say, and the next briefing says what was wrong with this one.
        finally:
            self._let_go(task, prepared)

    async def _stated_now(self) -> str | None:
        """The statement of policy as the database has it now, asked afresh."""
        assert self._stated is not None
        async with self._invocations.pool.connection() as connection:
            return await self._stated(connection)

    def _let_go(self, task: Task, calls: list[Call]) -> None:
        """Discard what was set up for these calls, once nothing is still being kept
        from it: a record being made for a caller that was cancelled may be keeping a
        build's workspace as a commit at this moment."""
        recording = set(self._recording)

        def discard(_: object = None) -> None:
            if all(each.done() for each in recording):
                for call in calls:
                    task.discard(call)
                calls.clear()

        for each in recording:
            each.add_done_callback(discard)
        discard()

    async def _call(
        self,
        invocation_id: uuid.UUID,
        task: Task,
        assignment: Mapping[str, Any],
        call: Call,
        cli_version: str | None = None,
    ) -> str:
        """Call the provider and record what came of it. Whatever happens from the call
        being made to its record being durable, what is known of the call is recorded:
        that it never started, that it ended with this result, or that nobody can say.
        Returns the state the call was recorded in."""
        heard: list[ProviderResult] = []
        launched: list[int] = []
        if self._capture is not None:
            # Learned before the stop is asked about, and not after: nothing waits
            # between that check and the launch (S8-S1-2.1). Cut short here, the call
            # was never launched, and is recorded as that.
            try:
                await self._capture.ready(str(assignment["project_id"]))
            except BaseException as cut_short:
                await self._recorded(
                    invocation_id,
                    task,
                    assignment,
                    call,
                    ProviderResult(
                        Outcome.NOT_STARTED, reason=f"{CUT_SHORT_BEFORE_THE_CALL}: {cut_short!r}"
                    ),
                )
                raise
        if self._stopping is not None and self._stopping():
            # Admitted, and then told to stop before anything was launched. Nothing was
            # spent, and that is what is recorded: the work is free for the next worker.
            return await self._recorded(
                invocation_id,
                task,
                assignment,
                call,
                ProviderResult(Outcome.NOT_STARTED, reason=STOPPED_BEFORE_THE_CALL),
            )
        # Watched, if this worker captures for a tail: only then is the adapter given an
        # observer at all.
        about = (
            str(assignment["project_id"]),
            self._session.role,
            str(self._session.worker_id),
            str(invocation_id),
        )
        watched: dict[str, Any] = {}
        began: list[float] = []

        def started(pid: int) -> None:
            launched.append(pid)
            # Said when the provider has launched the call, and not before: a call that
            # could not be started is not said to have been (S8-S1-1.7).
            began.append(time.monotonic())
            if self._capture is not None:
                self._capture.note(*about, "call.launched", asked_for=str(call.prepared.model))

        if self._capture is not None:
            watched["on_event"] = self._capture.observer(*about)
        try:
            result = await self._provider.invoke(
                Request(
                    invocation_id=invocation_id,
                    definition=call.prepared.definition,
                    model=call.prepared.model,
                    effort=call.prepared.effort,
                    briefing=call.prepared.briefing,
                    schema=call.prepared.schema,
                    workdir=call.workdir,
                    confinement=call.confinement,
                    timeout=call.timeout,
                    budget_usd=call.budget_usd,
                    # What the pass that admitted this call was a pass of.
                    cli_version=cli_version,
                ),
                on_result=heard.append,
                on_start=started,
                **watched,
            )
        except ProviderUnavailable as unavailable:
            # Established before anything was launched: nothing was spent.
            result = ProviderResult(Outcome.NOT_STARTED, reason=str(unavailable))
        except BaseException as cut_short:
            # Cancelled, or failed in a way nobody planned for, after the call may have
            # been launched. If the provider had already said how it ended, that is its
            # result, as the provider classified it.
            if heard:
                known = heard[-1]
            elif launched:
                known = ProviderResult(
                    Outcome.UNCERTAIN, reason=f"the call was cut short: {cut_short!r}"
                )
            elif isinstance(cut_short, Exception):
                # Failed before anything was launched, in setting the call up: nothing was
                # spent, and it is one of the calls that gave nothing, waited after and
                # counted towards a person being asked (S5-S2A-1.6).
                known = ProviderResult(
                    Outcome.NOT_STARTED, reason=f"the call could not be set up: {cut_short!r}"
                )
            else:
                # Cancelled, or stopped, before the provider said it had launched
                # anything: nothing was spent, nobody needs asking, and it says nothing
                # of the provider.
                known = ProviderResult(
                    Outcome.NOT_STARTED, reason=f"{CUT_SHORT_BEFORE_THE_CALL}: {cut_short!r}"
                )
            await self._recorded(invocation_id, task, assignment, call, known)
            raise
        # The call is on record first: what is said of this worker after it cannot lose it.
        state = await self._recorded(invocation_id, task, assignment, call, result)
        if self._capture is not None:
            self._capture.note(
                *about,
                "call.ended",
                outcome=result.outcome.value,
                recorded=state,
                **({"seconds": round(time.monotonic() - began[0], 1)} if began else {}),
            )
        if result.outcome is Outcome.NOT_STARTED:
            # Admitted, and it could not even be started here: the CLI, the place it runs,
            # the files it is handed. Said of this worker, which the control plane then does
            # not count for this work (S4-S3A-3.5).
            await _cannot_serve(
                task, assignment, f"the call could not be started here: {result.reason}"
            )
        return state

    async def _recorded(
        self,
        invocation_id: uuid.UUID,
        task: Task,
        assignment: Mapping[str, Any],
        call: Call,
        result: ProviderResult,
    ) -> str:
        """Record, by a task of the worker's own: a caller that is cancelled while the
        record is being made does not take the record with it."""
        recording = asyncio.create_task(self._record(invocation_id, task, assignment, call, result))
        self._recording.add(recording)
        recording.add_done_callback(self._recording.discard)
        return await asyncio.shield(recording)

    async def _record(
        self,
        invocation_id: uuid.UUID,
        task: Task,
        assignment: Mapping[str, Any],
        call: Call,
        result: ProviderResult,
    ) -> str:
        try:
            problem = _problem(task, result, call.prepared.schema)
        except Exception as fault:  # noqa: BLE001 - a fault in the check loses no result
            # The reply arrived and the check of it failed, which is not the same as the
            # reply failing the check. Either way the call and what it used are recorded.
            problem = f"the reply could not be checked: {fault!r}"
        retained = None
        asked = result.terminal is not None and _asks(result.terminal.structured_output)
        if (
            result.outcome is Outcome.RETURNED
            and problem is None
            and not result.unusable
            # A reply that asks did not do the work: nothing it left is kept.
            and not asked
        ):
            try:
                retained = await task.retain(assignment, call, invocation_id)
            except Exception as failure:  # noqa: BLE001 - whatever stopped it is recorded
                # The reply arrived and what it left could not be kept. That is known,
                # and is recorded with what the call used.
                problem = f"what the call left could not be kept: {failure}"
        while True:
            try:
                return await self._invocations.record(
                    invocation_id, result, problem=problem, retained=retained
                )
            except psycopg.OperationalError, psycopg.InterfaceError, PoolTimeout, OSError:
                # The database would not take it. This worker is the only place the
                # result exists, and it is alive: to everyone else the call is still
                # being made, and nobody will ask again. The result is kept, with what
                # was retained of it, and recorded again until it is on record.
                # Recording is by the call's own identity, so twice is once.
                await asyncio.sleep(self.recording_again_after)


def _problem(task: Task, result: ProviderResult, schema: Mapping[str, Any]) -> str | None:
    if result.outcome is not Outcome.RETURNED:
        return None
    # Against the schema of the call, before the task reads any of the reply. The record
    # makes the same check against the schema it stored, whoever brings it a result.
    found = reply_problem(result, schema)
    if found is not None or result.terminal is None:
        return found
    return task.problem_with(result.terminal.structured_output)


def _asks(reply: Any) -> bool:
    return isinstance(reply, dict) and reply.get("question") is not None


async def _cannot_serve(
    task: Task, assignment: Mapping[str, Any], why: str, lacking: str | None = None
) -> None:
    """Tell a task that would know (the counterpart's) that this host cannot serve this
    work, and why: what the control plane decides availability by (S4-3.7, S4-S3A-1.8)."""
    hook = getattr(task, "cannot_serve", None)
    if hook is not None:
        await hook(assignment, why, lacking)
