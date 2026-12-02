"""Calls to a provider: when one may be made, what became of it, and how its result is
applied once.

A call costs money and cannot be taken back, so the record comes first. One function,
`admit`, decides whether a provider may be called for an assignment, and nothing calls
one without it. What the call returned is stored before anything is done with it. Its
effects are then carried out one at a time, each taken, performed and marked, so that a
process that stops anywhere is carried on from the record and the model is never asked
twice for what it has already said.

An assignment is one occasion on which work is owed: within it, a delivery that comes
again finds what the first one left.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from relay.application import autonomy, budgets
from relay.application.assignments import (
    BUILD,
    CORRECT,
    RECONFIRM,
    REMEDIATE,
    require_still_due,
)
from relay.application.closure import (
    closure_of_feature,
    feature_basis,
    lock_gate,
    require_open,
    require_startable,
    story_basis,
)
from relay.application.exchanges import release_slot, reserve_slot
from relay.application.faults import clear
from relay.application.inbox import parked_basis, parked_evidence
from relay.application.leadership import current_term, is_led, require_term, term, term_is_over
from relay.application.stories import _record as record_receipt
from relay.application.stories import _recorded as recorded_receipt
from relay.application.stories import counterpart_unavailable
from relay.application.workers import WorkerSession, is_alive
from relay.domain.schema import problem_with as schema_problem
from relay.domain.schema import require_checkable
from relay.domain.story import (
    ActionRefused,
    HumanAction,
    Receipt,
    answer_again,
    require_human,
    require_well_formed,
)
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event
from relay.providers.claude import Outcome, ProviderResult
from relay.providers.definitions import AgentDefinition
from relay.providers.pricing import PRICES, PriceTable, estimate
from relay.providers.stream import Ended

# Calls that gave nothing usable, per assignment, before a person is asked.
ATTEMPTS_BEFORE_ASKING = 3
# Calls that gave nothing, throttled or never launched, in a row: then a person is asked.
# They are not among the three above, since nothing was got and, as far as is known,
# nothing was paid; this is their own limit (S5-1.6).
CALLS_THAT_GIVE_NOTHING = 8
# Between them the work waits: this long after the first, doubling, at most the last.
FIRST_WAIT_SECONDS, LONGEST_WAIT_SECONDS = 30, 900
# A call this worker was stopped before launching, or cut short before it began, says
# nothing of the provider: it is not one of the calls that gave nothing.
STOPPED_BEFORE_THE_CALL = "the worker was told to stop before the call"
CUT_SHORT_BEFORE_THE_CALL = "cut short before the call began"
# An admission that committed and whose answer its worker never heard: the worker named
# the call before asking, and launched nothing (S5-3.2).
ADMISSION_UNHEARD = "its admission was not heard by its worker, which launched nothing"
# The role of the control plane's own session, and whose an effect is when it is its.
CONTROL_PLANE = "control-plane"
ON_A_PARKED_CALL = {"retry": frozenset[str](), "set_aside": frozenset[str]()}
# The same, as a command makes them: with a digest of all the person was shown of the work.
ON_A_PARKED_CALL_AS_SEEN = {"retry": frozenset({"as_seen"}), "set_aside": frozenset({"as_seen"})}
_UNCERTAIN = "a paid call may have completed and its result was not received"


# Why a call is refused when no pass of the bounds of its exact runtime holds on the host.
BOUNDS_NOT_SHOWN = "the bounds of this run have not been shown to hold on this host"


class Overtaken(Exception):
    """Raised by an effect that finds its result can no longer be applied through no
    fault of the reply: the review it was of is closed, or the evidence it was written
    from is no longer the grant's. The invocation is overtaken, and blamed for nothing."""


@dataclass(frozen=True)
class Prepared:
    """Everything about a call that is decided before it is admitted."""

    provider: str
    model: str
    effort: str | None
    definition: AgentDefinition
    # The hash of the definition as handed over: the file's, with the role's tools.
    effective_agent_sha256: str
    briefing: str
    schema: Mapping[str, Any]
    # The revisions and decision basis the briefing was written from, as
    # `Invocations.as_it_stands` gave them when preparation began.
    read_on: Mapping[str, Any]
    # What the model was handed besides the briefing, recorded with the call.
    evidence: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Admission:
    """`admitted`: call the provider under this invocation. `apply`: a result is already
    known; apply it, call nothing. `finished`: nothing is left to do for this
    assignment. `refused`: nothing may be called now, for the reason given. `stale`:
    what the call was prepared from has changed; prepare it again."""

    outcome: str
    invocation_id: uuid.UUID | None = None
    attempt: int | None = None
    reason: str = ""


@dataclass(frozen=True)
class EffectRun:
    """What an effect is given. `effect_id` is the same for every try of the effect, and
    is what the effect names whatever it does by, so that doing it again is doing it
    once. `attempt` says which try this is. `grant_id` is the grant to act under."""

    invocation: dict[str, Any]
    effect_id: str
    attempt: int
    grant_id: uuid.UUID


async def require_current_try(connection: Connection, run: EffectRun) -> None:
    """Refuse a try that has been taken over, in the transaction that would act on it.

    An effect is settled only by its current try. One that decides something inside a
    service's own transaction, as a review's submission does, is held to the same rule
    there: asked on that transaction's connection, with the effect's row locked for
    share, so a taker waits for it or it sees the taker (S5-S3-1.3)."""
    invocation_id, _, name = run.effect_id.partition(":")
    row = await (
        await connection.execute(
            "SELECT try, state FROM invocation_effects WHERE invocation_id = %s AND name = %s "
            "FOR SHARE",
            (uuid.UUID(invocation_id), name),
        )
    ).fetchone()
    if row is None or row["try"] != run.attempt or row["state"] != "started":
        raise Overtaken("this try of the effect was taken over while it ran: it decides nothing")


@dataclass(frozen=True)
class Effect:
    """One thing that applying a result does.

    `perform` runs outside any transaction and must be safe to run again under the same
    `effect_id`: it runs again if the process stops before the effect is marked. It may
    return a detail to keep. It must not change the revisions or the decision basis of
    what the invocation is about: nobody could then tell its change from someone else's.

    `settle`, if given, runs inside the transaction that marks the effect done, after
    that transaction has established that this try is the current one and that the work
    has neither ended, changed nor stopped. What an effect writes to PostgreSQL belongs
    there: it commits with the mark or not at all. If it changes the revisions or the
    decision basis of what the invocation is about, it returns what they now are, and
    the next effect expects that.
    """

    name: str
    perform: Callable[[EffectRun], Awaitable[Mapping[str, Any] | None]]
    settle: Callable[[Connection, EffectRun], Awaitable[Mapping[str, Any] | None]] | None = None
    # Whose it is to carry out. A worker never takes a control plane's: publishing a
    # candidate and observing it need access and an oracle that a worker is not given.
    # The control plane's pass takes any effect that nobody is carrying out.
    by: str = "worker"


@dataclass(frozen=True)
class Parked:
    invocation_id: uuid.UUID
    assignment_id: uuid.UUID
    role: str
    state: str
    reason: str


EffectsFor = Callable[[dict[str, Any]], Sequence[Effect]]


def use_of(
    prices: PriceTable, terminal: Ended
) -> tuple[list[dict[str, Any]], Decimal | None, Decimal | None]:
    """What a call's terminal result says it used, by model billed; what the provider
    said the whole call cost; and Relay's estimate of the whole, by `prices`."""
    used = terminal.usage
    estimates = [estimate(prices, each) for each in used]
    # An estimate of the whole only if every part of it could be estimated.
    estimated = (
        sum((each for each in estimates if each is not None), Decimal(0))
        if used and None not in estimates
        else None
    )
    reported = [
        {
            # What Relay estimates this model's part cost, and by which table of
            # prices: beside the call's whole estimate, which is counted once.
            "estimated_cost_usd": str(its) if its is not None else None,
            "price_table": prices.version if its is not None else None,
            "model": each.model,
            "input_tokens": each.input_tokens,
            "output_tokens": each.output_tokens,
            "cache_read_tokens": each.cache_read_tokens,
            "cache_write_tokens": each.cache_write_tokens,
            "cache_write_5m_tokens": each.cache_write_5m_tokens,
            "cache_write_1h_tokens": each.cache_write_1h_tokens,
            # What the provider said this model's part of the call cost, where it
            # said: the call's whole cost is kept beside this, and is not their sum
            # unless the provider made it so.
            "provider_cost_usd": (
                str(each.provider_cost_usd) if each.provider_cost_usd is not None else None
            ),
            # A provider's own counters, under its own names, where that is how it
            # counted: they are not Claude's four, and are not put under them.
            **({"provider_counters": dict(each.counters)} if each.counters else {}),
        }
        for each, its in zip(used, estimates, strict=True)
    ]
    return reported, terminal.provider_cost_usd, estimated


class Invocations:
    def __init__(
        self, pool: Pool, effects_for: EffectsFor | None = None, prices: PriceTable = PRICES
    ) -> None:
        self._pool = pool
        # How a known result is applied, by whoever has to apply it: the worker that
        # obtained it, or the pass, if that worker is gone.
        self._effects_for = effects_for
        # Why a reply that satisfies its schema is still not what its kind of work asks
        # for, by the kind of work and the role: asked wherever a result is recorded.
        self.meaning_problem: Callable[[str, str, Any], str | None] | None = None
        self._prices = prices
        self._session: WorkerSession | None = None
        self._starting = asyncio.Lock()
        self._giving_up: set[asyncio.Task[None]] = set()

    @property
    def pool(self) -> Pool:
        return self._pool

    async def admit(
        self,
        worker: WorkerSession,
        assignment_id: uuid.UUID,
        grant_id: uuid.UUID,
        prepared: Prepared,
        *,
        authorised: Callable[[Connection], Awaitable[uuid.UUID | str | None]] | None = None,
        invocation_id: uuid.UUID | None = None,
        clears_fault: str | None = None,
    ) -> Admission:
        """Decide, under the assignment's lock, whether a provider may be called now.

        `authorised` says, asked here and not before, which assessment of the run's
        boundary allows the launch, or None if none does. Admission can wait a long time
        for its locks, and an answer got before that wait is about another moment."""
        async with self._pool.connection() as connection, connection.transaction():
            assignment = await _locked_assignment(connection, assignment_id)
            if assignment["state"] in ("done", "retired", "asked"):
                return Admission("finished")
            if assignment["state"] != "granted" or assignment["grant_id"] != grant_id:
                return Admission("refused", reason="this grant is not the current one")
            if assignment["granted_worker"] != worker.worker_id:
                # Also what refuses a grant with no worker at all: only a worker process,
                # whose being alive can be asked, may make a paid call.
                return Admission("refused", reason="this grant is not this worker's")
            if not await is_alive(connection, worker.worker_id):
                # It has lost the connection by which anyone knows it is alive. A call
                # it made now would be one nobody could account for.
                return Admission("refused", reason="this worker is no longer known to be running")
            latest = await _latest(connection, assignment_id)
            if latest is not None:
                state = latest["state"]
                if state == "returned":
                    return Admission("apply", latest["invocation_id"], latest["attempt"])
                if state == "intended":
                    return Admission("refused", reason="a call for this work is in flight")
                if state == "applied":
                    return Admission("finished")
                # Otherwise the last call gave nothing that was used: it was uncertain,
                # errored, rejected, never started, or overtaken. Work that is waiting on
                # a person is parked, and parked work has no grant to be here under. Work
                # whose last result was overtaken and which is still granted here is
                # still owed: what ended for good was retired, and never gets this far.
            waits = await _waits(connection, assignment)
            if waits is not None:
                # Not before its time, whoever asks and however they came to hold it: a
                # retry inside a grant waits as a claim does (S5-1.6).
                return Admission("refused", reason=waits)
            try:
                # Every stop that would refuse a claim refuses a paid call, the first
                # and every one after it.
                await _require_may_start(connection, assignment)
            except ActionRefused as stopped:
                return Admission("refused", reason=str(stopped))
            stands = await _as_it_stands(connection, assignment)
            if dict(prepared.read_on) != stands:
                # The briefing was written from something that has changed since. The
                # call is not made on it, and is not recorded as made on what is here now.
                return Admission("stale", reason="what this was prepared from has changed")
            # Before anything is paid for: a reply could not be checked against a schema
            # that asks for what Relay does not check.
            require_checkable(dict(prepared.schema))
            assessment = await authorised(connection) if authorised is not None else None
            if isinstance(assessment, str):
                # Refused for a reason of its own, said as it is.
                return Admission("refused", reason=assessment)
            if authorised is not None and assessment is None:
                return Admission("refused", reason=BOUNDS_NOT_SHOWN)
            # Named by the caller where it chose a name: a worker that never hears this
            # answer can still find the call by it (S5-3.2).
            invocation_id = invocation_id or uuid.uuid7()
            if assignment["kind"] == "counterpart":
                # A counterpart's call is one of the exchange's allowance: a slot is taken
                # here, in the transaction that admits it, before anything else is written,
                # or nothing is (S4-3.6). Asked whatever Python was told: never an assertion.
                exchange_id = uuid.UUID(assignment["issued_on"]["exchange_id"])
                frozen = await (
                    await connection.execute(
                        "SELECT allowance, state, waiting_for FROM exchanges "
                        "WHERE exchange_id = %s FOR UPDATE",
                        (exchange_id,),
                    )
                ).fetchone()
                assert frozen is not None
                if frozen["state"] != "open" and not (
                    frozen["state"] == "waiting" and frozen["waiting_for"] == "counterpart"
                ):
                    # Waived, or otherwise ended, while the call was being prepared.
                    return Admission(
                        "refused", reason="the review this work is for is no longer open"
                    )
                reserved = await reserve_slot(connection, exchange_id, invocation_id)
                if not reserved:
                    return Admission(
                        "refused",
                        reason=f"the review's allowance of {frozen['allowance']} call(s) is used",
                    )
                # A review that waited for a counterpart has one: shown to be able to serve
                # it, it is admitted its call, and the wait ends, and its item closes, in
                # this transaction. A worker that could not serve ended nothing (S4-2.5,
                # S4-S3B-3.1).
                await connection.execute(
                    "UPDATE exchanges SET state = 'open', waiting_for = NULL, "
                    "waiting_since = NULL WHERE exchange_id = %s AND state = 'waiting'",
                    (exchange_id,),
                )
                # Whatever this worker's host said it could not do for this exchange, it is
                # being admitted a call of it: said in this transaction, or not at all
                # (S4-S3A-2.2).
                await connection.execute(
                    "DELETE FROM counterpart_unable WHERE exchange_id = %s AND worker_id = %s",
                    (exchange_id, worker.worker_id),
                )
            attempt = (latest["attempt"] if latest is not None else 0) + 1
            # A person allowed one call in place of the last: this is it (S5-3.3).
            retry_of = (
                latest["invocation_id"]
                if latest is not None and latest["retry_authorised_by"] is not None
                # One that its worker was stopped before launching spent nothing of the
                # authority it was admitted under: the next carries it (S5-S2A-1.1).
                else latest["retry_of"]
                if latest is not None
                and latest["state"] == "not_started"
                and not _gave_nothing(latest["state"], latest["reason"])
                else None
            )
            admitted_on = {**stands, "grant_id": str(grant_id), "attempt": attempt}
            if assessment is not None:
                # Which run of the boundary suite allowed this launch.
                admitted_on["boundary_assessment"] = str(assessment)
            await connection.execute(
                "INSERT INTO invocations (invocation_id, assignment_id, project_id, grant_id, "
                "attempt, worker_id, role, provider, model, effort, agent_name, agent_path, "
                "agent_sha256, agent_revision, agent_dirty, effective_agent_sha256, briefing, "
                "briefing_sha256, schema_sha256, admitted_on, expects, schema, evidence, retry_of) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "%s, %s, %s, %s, %s, %s)",
                (
                    invocation_id,
                    assignment_id,
                    assignment["project_id"],
                    grant_id,
                    attempt,
                    worker.worker_id,
                    assignment["role"],
                    prepared.provider,
                    prepared.model,
                    prepared.effort,
                    prepared.definition.name,
                    str(prepared.definition.path),
                    prepared.definition.sha256,
                    prepared.definition.revision,
                    prepared.definition.dirty,
                    prepared.effective_agent_sha256,
                    prepared.briefing,
                    hashlib.sha256(prepared.briefing.encode()).hexdigest(),
                    _digest(prepared.schema),
                    Jsonb(admitted_on),
                    Jsonb(stands),
                    Jsonb(dict(prepared.schema)),
                    Jsonb(dict(prepared.evidence)),
                    retry_of,
                ),
            )
            # The paid call is the grant's first effect: a pause from here on leaves the
            # grant alone, and what the call returns is held, not lost.
            await connection.execute(
                "UPDATE assignments SET first_effect_at = COALESCE(first_effect_at, now()) "
                "WHERE assignment_id = %s",
                (assignment_id,),
            )
            if clears_fault is not None:
                # A new call admitted within this boundary: whatever stopped this worker
                # launching within it is no longer so, said in this transaction, and only
                # for a new call (S5-S2B-1.1). Before this transaction's first event, so
                # that the projects it writes on are locked in one order (S5-S2B-3.7).
                await clear(
                    connection,
                    worker.worker_id,
                    clears_fault,
                    "admitted",
                    also=assignment["project_id"],
                )
            # Bound to the budgets in force for its work, and counted there as a call. The
            # call that reaches a budget's limit is admitted, and its scope is stopped
            # with it; one for a scope already stopped was refused above, before anything
            # was written or taken (S6-1.2, S6-1.5). After the call is the grant's first
            # effect, so that a stop set here takes back other grants and not this one
            # (S6-S1-1.8); and after the faults are cleared, whose locks on projects are
            # taken in one order before any event of this transaction (S6-S1-1.7).
            await budgets.draw(
                connection,
                assignment["project_id"],
                assignment["feature_id"],
                assignment["story_id"],
                invocation_id,
            )
            # And to the feature's policy in force, if it has one: what its cost and its
            # failure count under (S6-2.6).
            if assignment["feature_id"] is not None:
                await autonomy.bind(
                    connection, assignment["project_id"], assignment["feature_id"], invocation_id
                )
            await _note(connection, assignment, "invocation.intended", invocation_id, attempt)
            return Admission("admitted", invocation_id, attempt)

    async def record(
        self,
        invocation_id: uuid.UUID,
        result: ProviderResult,
        *,
        problem: str | None = None,
        retained: str | None = None,
    ) -> str:
        """Store what the provider returned, before anything is done with it, and say
        what state that leaves the call in. `problem` is why a reply that arrived cannot
        be used (it does not satisfy its schema, say); `retained` is the commit a build's
        workspace was kept as."""
        async with self._pool.connection() as connection, connection.transaction():
            invocation = await _located(connection, invocation_id)
            assignment = await _locked_assignment(connection, invocation["assignment_id"])
            invocation = await _locked_invocation(connection, invocation_id)
            late = invocation["state"] == "uncertain"
            if invocation["state"] not in ("intended", "uncertain"):
                return str(invocation["state"])
            # Work that has been ended meanwhile (retired, or done by other means) keeps
            # what is learned about its call, and nothing is asked or owed for it.
            live = assignment["state"] in ("wanted", "granted")
            # Whoever hands a result over, it is checked here against the schema that was
            # stored with the call: a late result delivered by other hands than the
            # worker's is read as nothing either until it has been.
            problem = problem or result.unusable or reply_problem(result, invocation["schema"])
            if (
                problem is None
                and self.meaning_problem is not None
                and result.outcome is Outcome.RETURNED
                and result.terminal is not None
            ):
                # What the schema cannot say (a question has its text, a reply that
                # delivers has what was asked for) is checked here too, by whoever
                # brings the result: recovery never meets a reply nothing has read.
                problem = self.meaning_problem(
                    assignment["kind"], assignment["role"], result.terminal.structured_output
                )
            state, reason = _ending(result, problem)
            if late and result.terminal is None and result.outcome is not Outcome.NOT_STARTED:
                # Nothing more is known than was of how it ended. What the run said
                # before it stopped is kept as evidence, once, and changes nothing: not
                # the state, not a person's decision, not what is waiting for them.
                if result.partial:
                    await connection.execute(
                        "UPDATE invocations SET envelope = %s WHERE invocation_id = %s "
                        "AND envelope IS NULL",
                        (Jsonb({"partial": dict(result.partial)}), invocation_id),
                    )
                # What it said of the provider's limits is evidence too (S5-S2A-2.6).
                await _keep_limits(connection, invocation_id, result)
                return "uncertain"
            asked = (
                result.terminal is not None
                and isinstance(result.terminal.structured_output, dict)
                and result.terminal.structured_output.get("question") is not None
            )
            if (
                state == "returned"
                and assignment["kind"] in (BUILD, REMEDIATE)
                and not retained
                and not asked
            ):
                # What a build returns is a tree. Without the tree kept there is nothing
                # to apply, whatever the model said about it.
                state, reason = "rejected", "nothing was kept of what the build made"
            # Another call was admitted in its place. Whatever this one turns out to have
            # been, the work is that call's now: this one settles its own record and
            # nothing of the assignment, its grant, its park or what a person was asked.
            succeeded = late and await _has_a_successor(connection, invocation)
            # A review that is to be submitted is of a checkout made under its grant. A
            # late one's grant was taken back when its call was found uncertain, and a
            # grant taken back stays so: the review cannot be submitted, whichever comes
            # first, it or the next claim. It is unusable from here, kept as evidence
            # with what it used, and changes nothing a person decided or is being asked:
            # not a set-aside, not a retry, not a park (S5-S3-2.4, S5-S3-3.1 to 3.3). A
            # reviewer's question needs no checkout, and is used as any reply is
            # (S5-S3-3.4).
            unusable = (
                late
                and state == "returned"
                and assignment["kind"] == "review"
                and not asked
                and assignment["grant_id"] != invocation["grant_id"]
            )
            live = live and not succeeded and not unusable
            if state == "not_started":
                # Known now: nothing was launched and nothing was paid. That is what it
                # is on record as, whatever was admitted in its place meanwhile: a call
                # that never happened is not counted among those that ended. A slot of an
                # exchange's allowance it held is given back, once (S4-3.6).
                await release_slot(connection, invocation_id)
            elif succeeded:
                # Another call was admitted in its place. What this one returned is kept
                # as evidence, with what it used, and applied to nothing.
                state, reason = "overtaken", "its result arrived after another call was admitted"
            elif unusable:
                state, reason = (
                    "overtaken",
                    "it is a review of a checkout made under a grant that was taken back",
                )
            usage, observed, estimated = self._usage(result)
            adopted_under = None
            if late and live and state == "returned" and assignment["state"] == "granted":
                # The work was granted again before this result arrived, and no call has
                # been made under that grant. The result is known and paid for: it is
                # applied under the grant that holds the work now, and its own grant stays
                # on record as what it ran under.
                adopted_under = assignment["grant_id"]
                # Having a known result to apply is that grant's first effect: a pause
                # holds it, and does not take it back.
                await connection.execute(
                    "UPDATE assignments SET first_effect_at = COALESCE(first_effect_at, now()) "
                    "WHERE assignment_id = %s",
                    (assignment["assignment_id"],),
                )
            await connection.execute(
                "UPDATE invocations SET state = %s, reason = %s, envelope = %s, reply = %s, "
                "retained = %s, usage = %s, provider_cost_usd = %s, estimated_cost_usd = %s, "
                "price_table = %s, retry_authorised_by = CASE WHEN %s "
                "THEN retry_authorised_by END, applied_under = %s, "
                "ended_at = clock_timestamp() WHERE invocation_id = %s",
                (
                    state,
                    reason,
                    Jsonb(result.terminal.envelope)
                    if result.terminal
                    # What a run said before nobody knew how it ended: kept with the call
                    # as evidence, under a name that says it is no ending.
                    else Jsonb({"partial": dict(result.partial)})
                    if result.partial
                    else None,
                    Jsonb(result.terminal.structured_output)
                    if state == "returned" and result.terminal
                    else None,
                    retained,
                    Jsonb(usage) if usage is not None else None,
                    observed,
                    estimated,
                    self._prices.version if estimated is not None else None,
                    # A person's retry of this call, not yet spent, stands through a late
                    # result that gave nothing: the call it authorises is still to be made,
                    # and is still the one call (S5-S2A-2.1).
                    # Through a late reply as well: it may yet be refused when it is
                    # applied, and the retry is then still to be made (S5-S2A-3.1).
                    late,
                    adopted_under,
                    invocation_id,
                ),
            )
            await _keep_limits(connection, invocation_id, result)
            if _gave_nothing(state, reason) and not succeeded:
                # Counted once, where its end is recorded, against the revision that
                # admitted it (S6-1.8). Not one another call was admitted in place of: the
                # work is that call's, and what counts is how that one ends (S6-S2-2.3).
                await autonomy.failed(connection, invocation_id)
            if state != "uncertain":
                # What it used is added to the budgets it was bound to when admitted, once,
                # whatever has become of its work since; a budget this takes to its limit
                # stops its scope here, before anything is applied (S6-1.2, S6-2.3). A
                # call whose end is not known has nothing to add yet.
                await budgets.settle(
                    connection,
                    invocation_id,
                    budgets.use_of(
                        usage, observed, estimated, never_started=state == "not_started"
                    ),
                )
                # And what is known of the cost under its policy, if that is now at its
                # limit (S6-S2-3.1).
                await autonomy.cost_recorded(connection, invocation_id)
            if (
                late
                and live
                and state != "overtaken"
                # A counterpart's call found never to have started gives its slot back and
                # authorises nothing: the person's decision about the park stands
                # (S4-3.6, S4-S3B-2.2).
                and not (state == "not_started" and assignment["kind"] == "counterpart")
                # A call that gave nothing changes nothing a person has decided: work
                # they set aside stays set aside (S5-S2A-1.2).
                and (state == "returned" or await _asked_about(connection, invocation_id))
            ):
                # The result is known after all: the work is no longer waiting on a
                # person, and if nobody has taken it up since, it is this call's again.
                await _unpark(connection, assignment)
            if late and live and state == "returned":
                await connection.execute(
                    "UPDATE assignments SET state = 'granted', grant_id = %s, granted_to = %s, "
                    "granted_worker = %s, first_effect_at = now() "
                    "WHERE assignment_id = %s AND state = 'wanted'",
                    (
                        invocation["grant_id"],
                        f"{invocation['role']}@{invocation['worker_id']}",
                        invocation["worker_id"],
                        assignment["assignment_id"],
                    ),
                )
            parked_now = await (
                await connection.execute(
                    "SELECT parked IS NOT NULL AS parked FROM assignments WHERE assignment_id = %s",
                    (assignment["assignment_id"],),
                )
            ).fetchone()
            if not live:
                pass
            elif parked_now is not None and parked_now["parked"] and state != "uncertain":
                # A person is being asked about this work, or has set it aside: what they
                # are asked, or decided, stands, and is not asked again (S5-S2A-1.3).
                pass
            elif _gave_nothing(state, reason) and late and invocation["retry_authorised_by"]:
                # A person has already decided on this call, and the call they authorised
                # in its place has not been made: their decision stands as it is, the one
                # call it allows still to be made (S5-S2A-3.2). Only a window the provider
                # said it is shut until is kept shut to it.
                if state == "throttled" and (resets := _resets(result)) is not None:
                    await _shut_until(connection, assignment, resets, reason)
            elif _gave_nothing(state, reason) and invocation["retry_of"] is not None:
                # The one call a person's retry allowed gave nothing: they are asked again,
                # whatever any count says (S5-2.4), and a window the provider said it is
                # shut until stays shut to their next retry (S5-S2A-2.2).
                await _park(connection, assignment, invocation_id, _RETRIED_IN_VAIN)
                if state == "throttled" and (resets := _resets(result)) is not None:
                    await _shut_until(connection, assignment, resets, reason)
            elif (
                _gave_nothing(state, reason)
                and state in ("throttled", "not_started")
                and assignment["grant_id"] in (invocation["grant_id"], None)
            ):
                # Only for the work as this call left it: a late report of a call whose
                # grant has gone puts no wait on whoever holds the work now. It counts
                # among the calls in a row all the same. (A late throttle reaches a call
                # parked as uncertain, which another holds only by a person's retry: the
                # branch above keeps the provider's window shut to them, S5-S2A-3.3.)
                await _wait_or_park(
                    connection,
                    assignment,
                    invocation,
                    invocation_id,
                    reason,
                    _resets(result) if state == "throttled" else None,
                )
            elif state == "not_started" and assignment["grant_id"] == invocation["grant_id"]:
                # Its own grant, and nobody else's: the work may have been claimed again
                # since, by a worker that has not yet been admitted a call of its own.
                await _release(connection, assignment)
            elif state == "uncertain":
                await _park(connection, assignment, invocation_id, _UNCERTAIN)
            elif state in ("rejected", "errored") and (
                await _calls_made(connection, assignment["assignment_id"]) >= ATTEMPTS_BEFORE_ASKING
            ):
                await _park(
                    connection,
                    assignment,
                    invocation_id,
                    f"{ATTEMPTS_BEFORE_ASKING} calls gave nothing that could be used",
                )
            if live and state == "returned":
                # Something came back: the work no longer waits on its provider.
                await connection.execute(
                    "UPDATE assignments SET not_before = NULL, waiting_because = NULL "
                    "WHERE assignment_id = %s",
                    (assignment["assignment_id"],),
                )
            await _note(
                connection, assignment, f"invocation.{state}", invocation_id, invocation["attempt"]
            )
            return state

    def _usage(
        self, result: ProviderResult
    ) -> tuple[list[dict[str, Any]] | None, Decimal | None, Decimal | None]:
        if result.terminal is None:
            return None, None, None
        return use_of(self._prices, result.terminal)

    async def as_it_stands(self, assignment_id: uuid.UUID) -> dict[str, Any]:
        """The revisions and decision basis of what a piece of work is about, now. A task
        reads this before it writes its briefing and hands it back in `Prepared`."""
        async with self._pool.connection() as connection:
            assignment = await (
                await connection.execute(
                    "SELECT * FROM assignments WHERE assignment_id = %s", (assignment_id,)
                )
            ).fetchone()
            if assignment is None:
                raise LookupError(f"there is no assignment {assignment_id}")
            return await _as_it_stands(connection, assignment)

    async def apply(self, invocation_id: uuid.UUID, worker: WorkerSession) -> str:
        """Carry out the effects of a known result, from the first one not yet done.
        Returns `applied`, or why it went no further: `held` (stopped for now),
        `overtaken`, `rejected`, `busy` (one of its effects is being carried out), or
        `superseded` (this try was taken over while it ran)."""
        assert self._effects_for is not None, "nothing says how a result is applied"
        async with self._pool.connection() as connection:
            invocation = await _located(connection, invocation_id)
        effects = self._effects_for(invocation)
        for position, effect in enumerate(effects):
            key, mine = (invocation_id, effect.name), object()
            taken: int | str = "not taken"
            settled = False
            try:
                taken = await self._take(invocation_id, worker, effects, position, mine)
                if isinstance(taken, str):
                    if taken == "done":
                        continue
                    return taken
                run = EffectRun(
                    invocation,
                    f"{invocation_id}:{effect.name}",
                    taken,
                    invocation["applied_under"] or invocation["grant_id"],
                )
                try:
                    detail = await effect.perform(run)
                    marked = await self._mark(invocation_id, effect, run, detail)
                except Overtaken as overtaken:
                    disposed = await self._reject(
                        invocation_id, effect.name, taken, str(overtaken), worker, blameless=True
                    )
                    settled = True
                    return disposed
                except ActionRefused as refused:
                    # By the service, in `perform`, or in `settle`, whose transaction
                    # has been rolled back by now. Settled only once that is on record:
                    # a call cut short while it waits to say so still lets the effect go.
                    disposed = await self._reject(
                        invocation_id, effect.name, taken, str(refused), worker
                    )
                    settled = True
                    return disposed
                settled = True
                if marked != "done":
                    return marked
            finally:
                # Whatever cut this short, and wherever: only the call that took the
                # effect lets it go, in this process and on record. An effect left on
                # record as started by a process that is alive and not carrying it out
                # would be busy to everyone for ever.
                if worker.running.get(key) is mine:
                    if settled:
                        del worker.running[key]
                    else:
                        giving_up = asyncio.create_task(
                            self._give_up(invocation_id, effect.name, worker, mine)
                        )
                        self._giving_up.add(giving_up)
                        giving_up.add_done_callback(self._giving_up.discard)
                        await asyncio.shield(giving_up)
        async with self._pool.connection() as connection, connection.transaction():
            await require_term(connection)
            await connection.execute(
                "UPDATE invocations SET state = 'applied' WHERE invocation_id = %s "
                "AND state = 'returned'",
                (invocation_id,),
            )
        return "applied"

    async def _give_up(
        self, invocation_id: uuid.UUID, name: str, worker: WorkerSession, mine: object
    ) -> None:
        """This process took the effect and is no longer carrying it out, which it knows
        because the call that took it is the one saying so. If the effect is still on
        record as started by this process, it is free again. One that has been done, or
        taken over by another process since, is not touched. Which try it was does not
        matter, and the call may have been cut short before it learned.

        The call's own claim to the effect in this process is let go only once that is
        on record. Until then the effect is busy to every other call here: one that took
        it in between would have its own try set free by this."""
        try:
            async with self._pool.connection() as connection, connection.transaction():
                if await term_is_over(connection):
                    # A control plane that has been replaced lets nothing go: an effect
                    # of an earlier term is free to its successor as it stands.
                    return
                await connection.execute(
                    "UPDATE invocation_effects SET state = 'pending' WHERE invocation_id = %s "
                    "AND name = %s AND state = 'started' AND worker_id = %s",
                    (invocation_id, name, worker.worker_id),
                )
        finally:
            if worker.running.get((invocation_id, name)) is mine:
                del worker.running[(invocation_id, name)]

    async def _take(
        self,
        invocation_id: uuid.UUID,
        worker: WorkerSession,
        effects: Sequence[Effect],
        position: int,
        token: object,
    ) -> int | str:
        """Admit one effect: the try number taken, or why it is not to be performed."""
        async with self._pool.connection() as connection, connection.transaction():
            located = await _located(connection, invocation_id)
            assignment = await _locked_assignment(connection, located["assignment_id"])
            invocation = await _locked_invocation(connection, invocation_id)
            if invocation["state"] != "returned":
                return str(invocation["state"])
            for at, each in enumerate(effects):
                await connection.execute(
                    "INSERT INTO invocation_effects (invocation_id, position, name) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (invocation_id, at, each.name),
                )
            effect = await (
                await connection.execute(
                    "SELECT * FROM invocation_effects WHERE invocation_id = %s AND name = %s "
                    "FOR UPDATE",
                    (invocation_id, effects[position].name),
                )
            ).fetchone()
            assert effect is not None
            if effect["state"] == "done":
                return "done"
            if effects[position].by == CONTROL_PLANE and worker.role != CONTROL_PLANE:
                # Not this worker's to do. The result is known and kept: the control
                # plane takes it from here.
                return "handed_on"
            key = (invocation_id, str(effect["name"]))
            # Asked first: an effect that is being carried out is its carrier's to
            # dispose of, when it comes to mark it, and nobody else's meanwhile.
            if effect["state"] == "started":
                # Somebody started it. If that was this process, it is being carried out
                # only if this process says so: otherwise it was cut short here. If it
                # was another process, it is being carried out if that process is alive.
                being_carried_out = (
                    key in worker.running
                    if effect["worker_id"] == worker.worker_id
                    else await is_alive(connection, effect["worker_id"])
                )
                if effect["term"] is not None and effect["term"] < await current_term(connection):
                    # Started by a control plane whose term is over. It can no longer
                    # say the effect is done, whatever its locks still look like.
                    being_carried_out = False
                if being_carried_out:
                    return "busy"
            if not await is_alive(connection, worker.worker_id):
                # A process whose lock is gone is gone to everyone else: it starts no
                # effect, whatever it has in its hands. The result is known and kept,
                # and whoever has the authority takes it from here: the pass, under the
                # control plane's term (S5-2.9, S5-3.6).
                return "lost"
            under = term()
            if (
                worker.role == CONTROL_PLANE
                and under is not None
                and not await is_led(connection, under)
            ):
                # The control plane's carrier is alive, and the lock on the installation
                # that authorises it is gone, though no successor has opened a term yet:
                # it starts nothing either (S5-S3-1.2).
                return "lost"
            ended = await _ended_for_good(connection, assignment, invocation)
            if ended:
                await _overtake(connection, assignment, invocation, ended)
                return "overtaken"
            stopped = await closure_of_feature(
                connection,
                assignment["project_id"],
                assignment["feature_id"],
                assignment["story_id"],
            )
            if stopped is not None:
                # Stopped for now. The result is kept, and nothing is done until the
                # stop is cleared.
                return "held"
            await connection.execute(
                "UPDATE invocation_effects SET state = 'started', try = try + 1, worker_id = %s, "
                "term = %s WHERE invocation_id = %s AND name = %s",
                (worker.worker_id, term(), invocation_id, effect["name"]),
            )
            # Said before this transaction commits: nobody can see the effect as started
            # by this process and not being carried out by it.
            worker.running[key] = token
            return int(effect["try"]) + 1

    async def _mark(
        self,
        invocation_id: uuid.UUID,
        effect: Effect,
        run: EffectRun,
        detail: Mapping[str, Any] | None,
    ) -> str:
        """Mark the effect done, and write what it writes, if this try may still say so
        and the invocation still authorises it. Returns `done`, or why not: `superseded`
        (the try was taken over), `overtaken` (what the result was about ended or
        changed while the effect ran), `held` (stopped for now: the effect is taken
        again when the stop clears). The locks are taken in the order `_take` takes
        them: the assignment, the invocation, then the effect."""
        async with self._pool.connection() as connection, connection.transaction():
            located = await _located(connection, invocation_id)
            assignment = await _locked_assignment(connection, located["assignment_id"])
            invocation = await _locked_invocation(connection, invocation_id)
            current = await (
                await connection.execute(
                    "SELECT 1 FROM invocation_effects WHERE invocation_id = %s AND name = %s "
                    "AND state = 'started' AND try = %s FOR UPDATE",
                    (invocation_id, effect.name, run.attempt),
                )
            ).fetchone()
            if current is None:
                return "superseded"
            if invocation["state"] != "returned":
                # Someone has disposed of the invocation while this effect ran: it
                # authorises nothing more.
                return str(invocation["state"])
            # Against what was expected before this effect: nothing it does itself is
            # visible yet, since what it changes it changes in `settle`, below.
            ended = await _ended_for_good(connection, assignment, invocation)
            if ended:
                await _overtake(connection, assignment, invocation, ended)
                return "overtaken"
            if (
                await closure_of_feature(
                    connection,
                    assignment["project_id"],
                    assignment["feature_id"],
                    assignment["story_id"],
                )
                is not None
            ):
                # Given up, not cut short: whoever comes when the stop has cleared
                # takes it, without having to find out whether this process is alive.
                await connection.execute(
                    "UPDATE invocation_effects SET state = 'pending' "
                    "WHERE invocation_id = %s AND name = %s",
                    (invocation_id, effect.name),
                )
                return "held"
            await connection.execute(
                "UPDATE invocation_effects SET state = 'done', detail = %s "
                "WHERE invocation_id = %s AND name = %s",
                (Jsonb(dict(detail)) if detail is not None else None, invocation_id, effect.name),
            )
            moved = await effect.settle(connection, run) if effect.settle is not None else None
            if moved:
                # What this effect itself changed is what the next one expects to find.
                await connection.execute(
                    "UPDATE invocations SET expects = expects || %s WHERE invocation_id = %s",
                    (Jsonb(dict(moved)), invocation_id),
                )
            return "done"

    async def _reject(
        self,
        invocation_id: uuid.UUID,
        name: str,
        attempt: int,
        reason: str,
        by: WorkerSession,
        *,
        blameless: bool = False,
    ) -> str:
        """What the model said was refused by the service it was for. A known call, and
        an attempt: another may be admitted, up to the limit. Only the current try of
        the effect may say this: a try that was taken over says nothing."""
        async with self._pool.connection() as connection, connection.transaction():
            located = await _located(connection, invocation_id)
            assignment = await _locked_assignment(connection, located["assignment_id"])
            invocation = await _locked_invocation(connection, invocation_id)
            if invocation["state"] != "returned":
                return str(invocation["state"])
            current = await (
                await connection.execute(
                    "SELECT 1 FROM invocation_effects WHERE invocation_id = %s AND name = %s "
                    "AND state = 'started' AND try = %s",
                    (invocation_id, name, attempt),
                )
            ).fetchone()
            if current is None:
                return "superseded"
            ended = (
                reason if blameless else await _ended_for_good(connection, assignment, invocation)
            )
            if ended:
                # The work ended or changed while the effect ran. Whatever the service
                # then refused, the reply was not at fault: nobody is asked about it.
                await _overtake(connection, assignment, invocation, ended)
                return "overtaken"
            await connection.execute(
                "UPDATE invocations SET state = 'rejected', reason = %s WHERE invocation_id = %s",
                (reason, invocation_id),
            )
            # Its first transition into a state that gave nothing: counted here, in
            # recovery as anywhere (S6-2.6).
            await autonomy.failed(connection, invocation_id)
            if invocation["retry_of"] is not None:
                # Its reply was refused when it was applied: the one call a person allowed
                # is spent, and they are asked again (S5-3.3).
                await _park(connection, assignment, invocation_id, _RETRIED_IN_VAIN)
            elif (
                await _calls_made(connection, assignment["assignment_id"]) >= ATTEMPTS_BEFORE_ASKING
            ):
                await _park(
                    connection,
                    assignment,
                    invocation_id,
                    f"{ATTEMPTS_BEFORE_ASKING} calls gave nothing that could be used",
                )
            elif assignment["state"] == "granted" and assignment["granted_worker"] != by.worker_id:
                # Refused by other hands than the grant's holder: the control plane,
                # which took the result after its worker had dealt with the delivery and
                # gone on. That worker is alive and is not coming back to this by
                # itself. The work is given back and announced again, here.
                await _release(connection, assignment)
                await connection.execute(
                    "UPDATE outbox SET published_at = NULL WHERE message_id = %s",
                    (assignment["command_message_id"],),
                )
            await _note(
                connection, assignment, "invocation.rejected", invocation_id, invocation["attempt"]
            )
            return "rejected"

    async def decide(self, action: HumanAction) -> Receipt:
        """What a person says about work that is parked on one call: `retry` allows one
        more call, once, however often the request is sent; `set_aside` leaves the work
        parked and takes it out of the inbox."""
        require_human(action.principal)
        require_well_formed(
            action, ON_A_PARKED_CALL_AS_SEEN if "as_seen" in action.payload else ON_A_PARKED_CALL
        )
        try:
            invocation_id = uuid.UUID(action.target)
        except ValueError:
            raise ActionRefused("there is no such call") from None
        async with self._pool.connection() as connection:
            located = await (
                await connection.execute(
                    "SELECT project_id FROM invocations WHERE invocation_id = %s", (invocation_id,)
                )
            ).fetchone()
        if located is None:
            raise ActionRefused("there is no such call")
        async with self._pool.connection() as connection, connection.transaction():
            await lock_gate(connection, located["project_id"], exclusive=True)
            invocation = await _located(connection, invocation_id)
            assignment = await _locked_assignment(connection, invocation["assignment_id"])
            if (
                seen := answer_again(action, await recorded_receipt(connection, action))
            ) is not None:
                return seen
            invocation = await _locked_invocation(connection, invocation_id)
            latest = await _latest(connection, assignment["assignment_id"])
            assert latest is not None
            # Work that was retired has its park cleared; work that was finished by
            # other means (a roadmap approved over a parked correction) has not.
            if (
                latest["invocation_id"] != invocation_id
                or assignment["parked"] is None
                or assignment["state"] not in ("wanted", "granted")
            ):
                receipt = Receipt("stale", "nothing changed: this work is not parked on that call")
            elif "as_seen" in action.payload and action.payload["as_seen"] != parked_basis(
                invocation_id, await parked_evidence(connection, invocation_id) or {}
            ):
                # What the person was shown of this work has changed since: a bill that
                # arrived late for an earlier call, say. They decided on other evidence.
                receipt = Receipt(
                    "stale",
                    "nothing changed: what is known of this work has changed since it was shown",
                )
            elif not await _asked_about(connection, invocation_id):
                # Set aside already: the question about this call was answered, and it
                # is no longer one. The work stays parked, and nothing here allows a
                # call under an answer given to a question that is closed.
                receipt = Receipt(
                    "stale", "nothing changed: a person has already decided about this call"
                )
            elif action.action == "retry" and (
                full := await _allowance_used(connection, assignment)
            ):
                # A retry of a counterpart's call needs a slot of its own beside the one the
                # uncertain call still holds: with none, nothing is authorised, and the park
                # is as it was (S4-3.6).
                receipt = Receipt("stale", full)
            elif action.action == "retry":
                await connection.execute(
                    "UPDATE invocations SET retry_authorised_by = %s WHERE invocation_id = %s",
                    (action.request_id, invocation_id),
                )
                await _unpark(connection, assignment)
                # Announced again, so that whichever worker is alive takes it up.
                await connection.execute(
                    "UPDATE outbox SET published_at = NULL WHERE message_id = %s",
                    (assignment["command_message_id"],),
                )
                receipt = Receipt("effective", "retry_authorised")
            else:
                await _close_inbox(connection, assignment["assignment_id"])
                if assignment["kind"] == "counterpart":
                    # The review goes on without this call, in this transaction: a result
                    # that arrives afterwards is evidence of a call set aside, and a slot
                    # it gives back is given back, and neither undoes the decision
                    # (S4-S3B-1.3).
                    await append_event(
                        connection,
                        assignment["project_id"],
                        "exchange.counterpart_unavailable",
                        subject_id=assignment["issued_on"]["exchange_id"],
                        payload={
                            "round_id": assignment["issued_on"]["round_id"],
                            "why": "the Product Owner set the counterpart's call aside",
                        },
                    )
                    await counterpart_unavailable(
                        connection, uuid.UUID(assignment["issued_on"]["round_id"]), "set_aside"
                    )
                receipt = Receipt("effective", "set_aside")
            if receipt.disposition == "effective":
                await append_event(
                    connection,
                    assignment["project_id"],
                    f"invocation.{receipt.outcome}",
                    subject_id=_subject(assignment),
                    payload={
                        "invocation_id": str(invocation_id),
                        "by": action.principal.identity,
                        "request_id": action.request_id,
                    },
                )
            await record_receipt(connection, action, receipt)
            return receipt

    @staticmethod
    async def is_current_try(
        connection: Connection, invocation_id: uuid.UUID, name: str, attempt: int
    ) -> bool:
        """Whether this try of an effect is still the one that may decide, and what its
        invocation is about is still as the invocation expects. Asked inside a
        transaction that is about to accept what the try did: afterwards is too late,
        since what was accepted would stand beside a record saying it was overtaken."""
        row = await (
            await connection.execute(
                "SELECT v.expects, v.assignment_id FROM invocation_effects e "
                "JOIN invocations v USING (invocation_id) "
                "WHERE e.invocation_id = %s AND e.name = %s AND e.state = 'started' "
                "AND e.try = %s AND v.state = 'returned'",
                (invocation_id, name, attempt),
            )
        ).fetchone()
        if row is None:
            return False
        assignment = await (
            await connection.execute(
                "SELECT * FROM assignments WHERE assignment_id = %s", (row["assignment_id"],)
            )
        ).fetchone()
        assert assignment is not None
        now = await _as_it_stands(connection, assignment)
        return all(row["expects"].get(name) == value for name, value in now.items())

    async def last_problem(self, assignment_id: uuid.UUID) -> str | None:
        """Why the last call for this work gave nothing usable, if that is how it ended:
        whoever takes the work up next briefs the model with it, whoever made that call."""
        async with self._pool.connection() as connection:
            latest = await _latest(connection, assignment_id)
        if latest is None or latest["state"] not in ("rejected", "errored"):
            return None
        reason: str | None = latest["reason"]
        return reason

    async def exists(self, invocation_id: uuid.UUID, assignment_id: uuid.UUID) -> bool:
        """Whether this call was admitted, asked under the lock of the work it would be
        for: an admission still committing holds that lock, so this waits for it."""
        async with self._pool.connection() as connection, connection.transaction():
            await connection.execute(
                "SELECT 1 FROM assignments WHERE assignment_id = %s FOR UPDATE",
                (assignment_id,),
            )
            row = await (
                await connection.execute(
                    "SELECT 1 FROM invocations WHERE invocation_id = %s", (invocation_id,)
                )
            ).fetchone()
        return row is not None

    async def reason_of(self, invocation_id: uuid.UUID) -> str | None:
        """Why a call gave nothing usable, for the briefing of the next."""
        async with self._pool.connection() as connection:
            reason: str | None = (await _located(connection, invocation_id))["reason"]
            return reason

    async def parked(self, project_id: str) -> list[Parked]:
        """The calls a person is being asked about, oldest first."""
        async with self._pool.connection() as connection:
            rows = await (
                await connection.execute(
                    "SELECT v.invocation_id, v.assignment_id, v.role, v.state, a.parked AS reason "
                    "FROM inbox_items i JOIN invocations v USING (invocation_id) "
                    "JOIN assignments a USING (assignment_id) "
                    "WHERE i.project_id = %s AND i.state = 'open' AND i.kind = 'invocation' "
                    "AND a.state IN ('wanted', 'granted') ORDER BY i.opened_at",
                    (project_id,),
                )
            ).fetchall()
        return [Parked(**row) for row in rows]

    async def recover(self, project_id: str) -> None:
        """The pass's part.

        A call in flight whose worker is gone will never be read by anyone: it is
        uncertain, and if the work is still owed a person is asked. A grant whose worker
        is gone and which has no call to show for it is taken back. And every known
        result that is not yet applied is taken up here, whoever obtained it and whether
        or not they are alive: one that was held by a pause is carried on when the pause
        is cleared, and an effect somebody is carrying out is left to them."""
        async with self._pool.connection() as connection:
            in_flight = await (
                await connection.execute(
                    "SELECT invocation_id, assignment_id, worker_id, attempt FROM invocations "
                    "WHERE project_id = %s AND state = 'intended' ORDER BY started_at",
                    (project_id,),
                )
            ).fetchall()
            granted = await (
                await connection.execute(
                    "SELECT assignment_id FROM assignments WHERE project_id = %s "
                    "AND state = 'granted' AND granted_worker IS NOT NULL ORDER BY assignment_id",
                    (project_id,),
                )
            ).fetchall()
        # Each in a transaction of its own, which takes the assignment before it writes
        # to the ledger, as every other transaction about an assignment does, and looks
        # again at what it found.
        for call in in_flight:
            async with self._pool.connection() as connection, connection.transaction():
                assignment = await _locked_assignment(connection, call["assignment_id"])
                still = await _locked_invocation(connection, call["invocation_id"])
                if still["state"] != "intended" or await is_alive(connection, call["worker_id"]):
                    continue
                await connection.execute(
                    "UPDATE invocations SET state = 'uncertain', reason = %s, "
                    "ended_at = clock_timestamp() WHERE invocation_id = %s",
                    ("the worker that made the call is gone", call["invocation_id"]),
                )
                if assignment["state"] in ("wanted", "granted"):
                    await _park(connection, assignment, call["invocation_id"], _UNCERTAIN)
                await _note(
                    connection,
                    assignment,
                    "invocation.uncertain",
                    call["invocation_id"],
                    call["attempt"],
                )
        async with self._pool.connection() as connection:
            known = await (
                await connection.execute(
                    "SELECT invocation_id FROM invocations WHERE project_id = %s "
                    "AND state = 'returned' ORDER BY started_at",
                    (project_id,),
                )
            ).fetchall()
        if known and self._effects_for is not None:
            async with self._starting:
                # One session for this object's recoveries, however many passes ask at once.
                if self._session is not None and not await self._session.held():
                    # The carrier's own connection has gone while this process lives on:
                    # it is gone to everyone, and takes nothing. Retired, and another
                    # started, so that what is known is still applied (S5-S3-1.1).
                    with contextlib.suppress(Exception):
                        await self._session.stop()
                    self._session = None
                if self._session is None:
                    self._session = await WorkerSession.start(self._pool, CONTROL_PLANE)
                # This pass's own, for the whole of it: another project's pass replacing
                # a lost carrier meanwhile leaves this one with the one it chose, which
                # is then answered `lost` like any other (S5-S3-2.3).
                carrier = self._session
            for each in known:
                await self.apply(each["invocation_id"], carrier)
        # Last, so that a grant whose known result was just found unusable is taken back
        # in this same pass, and not left for the next one.
        for each in granted:
            async with self._pool.connection() as connection, connection.transaction():
                assignment = await _locked_assignment(connection, each["assignment_id"])
                if (
                    assignment["state"] != "granted"
                    or assignment["granted_worker"] is None
                    or await is_alive(connection, assignment["granted_worker"])
                ):
                    continue
                # What this grant has to show for itself: a grant that admitted no call
                # of its own, or whose last call gave nothing, is taken back, whatever
                # earlier grants of the same work left. A person's permission to retry
                # is on the work, and stays.
                own = await (
                    await connection.execute(
                        "SELECT state FROM invocations WHERE assignment_id = %s AND "
                        "(grant_id = %s OR applied_under = %s) ORDER BY attempt DESC LIMIT 1",
                        (
                            assignment["assignment_id"],
                            assignment["grant_id"],
                            assignment["grant_id"],
                        ),
                    )
                ).fetchone()
                if own is None or own["state"] in ("errored", "rejected", "not_started"):
                    await _release(connection, assignment)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.stop()
            self._session = None


async def _allowance_used(connection: Connection, assignment: dict[str, Any]) -> str:
    """Why a retry of this work would buy nothing, if it is a counterpart's whose review has
    no slot left; empty otherwise."""
    if assignment["kind"] != "counterpart":
        return ""
    row = await (
        await connection.execute(
            "SELECT used, allowance FROM exchanges WHERE exchange_id = %s FOR UPDATE",
            (uuid.UUID(assignment["issued_on"]["exchange_id"]),),
        )
    ).fetchone()
    if row is None or row["used"] < row["allowance"]:
        return ""
    return (
        f"nothing changed: the review's allowance of {row['allowance']} call(s) is used. "
        f"Extend it (`relay extend {assignment['feature_id']} <calls>`), then retry"
    )


async def _located(connection: Connection, invocation_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await connection.execute(
            # With the kind of work it is a call for: how a result is applied goes by it.
            "SELECT v.*, a.kind FROM invocations v JOIN assignments a USING (assignment_id) "
            "WHERE v.invocation_id = %s",
            (invocation_id,),
        )
    ).fetchone()
    if row is None:
        raise LookupError(f"there is no call {invocation_id}")
    return row


async def _locked_invocation(connection: Connection, invocation_id: uuid.UUID) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "SELECT * FROM invocations WHERE invocation_id = %s FOR UPDATE", (invocation_id,)
        )
    ).fetchone()
    assert row is not None
    return row


async def _locked_assignment(connection: Connection, assignment_id: uuid.UUID) -> dict[str, Any]:
    """Gate, then the story if the work is a story's own, then the behaviour if it has
    one, then the assignment: the order `reopen_red` takes them in, which retires a
    build under its behaviour's lock, and the order every transition of a story takes.

    Work is applied by proposing a roadmap, by changing a story's list, or by putting
    a question, in the transaction that marks its effect, and each of those needs the
    gate exclusively."""
    known = await (
        await connection.execute(
            "SELECT project_id, kind, story_id, behaviour_id FROM assignments "
            "WHERE assignment_id = %s",
            (assignment_id,),
        )
    ).fetchone()
    if known is None:
        raise LookupError(f"there is no assignment {assignment_id}")
    # Every kind of work may be answered with a question, and a question takes the gate
    # exclusively. Taken shared here and exclusively later, behind a row another
    # transaction was waiting for under its own shared hold, is two transactions each
    # waiting on the other. So it is exclusive from the start, for every kind.
    await lock_gate(connection, known["project_id"], exclusive=True)
    if known["story_id"] is not None and known["behaviour_id"] is None:
        await connection.execute(
            "SELECT 1 FROM stories WHERE project_id = %s AND story_id = %s FOR UPDATE",
            (known["project_id"], known["story_id"]),
        )
    if known["behaviour_id"] is not None:
        await connection.execute(
            "SELECT 1 FROM behaviours WHERE project_id = %s AND behaviour_id = %s FOR UPDATE",
            (known["project_id"], known["behaviour_id"]),
        )
    row = await (
        await connection.execute(
            "SELECT * FROM assignments WHERE assignment_id = %s FOR UPDATE", (assignment_id,)
        )
    ).fetchone()
    assert row is not None
    return row


async def _latest(connection: Connection, assignment_id: uuid.UUID) -> dict[str, Any] | None:
    return await (
        await connection.execute(
            "SELECT * FROM invocations WHERE assignment_id = %s ORDER BY attempt DESC LIMIT 1",
            (assignment_id,),
        )
    ).fetchone()


async def _calls_made(connection: Connection, assignment_id: uuid.UUID) -> int:
    """Counted over the assignment, across every grant it has had: taking a grant back
    and giving it again buys no further attempts."""
    row = await (
        await connection.execute(
            "SELECT count(*) AS made FROM invocations WHERE assignment_id = %s "
            "AND state NOT IN ('not_started', 'throttled')",
            (assignment_id,),
        )
    ).fetchone()
    assert row is not None
    return int(row["made"])


async def _waits(connection: Connection, assignment: dict[str, Any]) -> str | None:
    """Why the work may not be taken up yet, if it waits: asked on the database's clock."""
    row = await (
        await connection.execute(
            "SELECT not_before, waiting_because FROM assignments WHERE assignment_id = %s "
            "AND not_before > clock_timestamp()",
            (assignment["assignment_id"],),
        )
    ).fetchone()
    if row is None:
        return None
    return (
        f"this work waits until {row['not_before']:%Y-%m-%d %H:%M:%S %Z}: {row['waiting_because']}"
    )


_RETRIED_IN_VAIN = "the call a person allowed gave nothing that could be used"


def _gave_nothing(state: str, reason: str | None) -> bool:
    """Whether a call's ending is one that got nothing. A call never launched because its
    worker was stopped says nothing of the provider, and is not one."""
    if state == "not_started":
        return not (reason or "").startswith(
            (STOPPED_BEFORE_THE_CALL, CUT_SHORT_BEFORE_THE_CALL, ADMISSION_UNHEARD)
        )
    # An uncertain call is not among them: it may have run and been paid for, and what a
    # person is asked about it is that.
    return state in ("throttled", "errored", "rejected")


def _resets(result: ProviderResult) -> float | None:
    """When the latest window the provider said it refused this run for resets, if it
    said: at the top of a notice, or among the windows it names (S5-S2A-2.5). A window
    it allowed puts no wait on anything, and a time that is not a usable one is not
    used, while the notice itself is kept (S5-S2A-2.7)."""
    times = []
    for notice in result.limits:
        windows = notice.get("unifiedWindows")
        for each in [notice, *(windows.values() if isinstance(windows, dict) else ())]:
            if isinstance(each, dict) and each.get("status") == "rejected":
                at = _usable_time(each.get("resetsAt"))
                if at is not None:
                    times.append(at)
    return max(times) if times else None


# Seconds since the epoch Relay will wait until: none before 2001, none after 2286.
_EARLIEST, _LATEST = 1e9, 1e10


def _usable_time(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # The range first: compared as it is, an integer too large for a float is simply out
    # of it, and NaN is in no range (S5-S2A-3.6).
    if not _EARLIEST <= value < _LATEST:
        return None
    return float(value)


async def _shut_until(
    connection: Connection, assignment: dict[str, Any], resets: float, reason: str | None
) -> None:
    await connection.execute(
        "UPDATE assignments SET not_before = greatest(coalesce(not_before, "
        "clock_timestamp()), to_timestamp(%s)), waiting_because = %s WHERE assignment_id = %s",
        (resets, f"{reason} (the provider's window resets then)", assignment["assignment_id"]),
    )


def _storable(value: Any) -> Any:
    """As it was said, where JSON can hold it: a number that is not finite, which a
    provider's notice can carry and PostgreSQL cannot, is kept as its text."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {key: _storable(each) for key, each in value.items()}
    if isinstance(value, list):
        return [_storable(each) for each in value]
    return value


async def _keep_limits(
    connection: Connection, invocation_id: uuid.UUID, result: ProviderResult
) -> None:
    """Add what this result says of the provider's limits to what the call has on record,
    in whichever order they come: a later report without notices erases nothing
    (S5-S2A-2.6)."""
    if not result.limits:
        return
    said = Jsonb([_storable(dict(each)) for each in result.limits])
    await connection.execute(
        "UPDATE invocations SET limits = CASE WHEN limits IS NULL OR limits = %s THEN %s "
        "ELSE limits || %s END WHERE invocation_id = %s",
        (said, said, said, invocation_id),
    )


async def _given_nothing_in_a_row(connection: Connection, assignment_id: uuid.UUID) -> int:
    """Calls throttled or never launched, mixed in any order, since the last call that
    ended otherwise: counted over the assignment, across its grants."""
    calls = await (
        await connection.execute(
            "SELECT state, reason FROM invocations WHERE assignment_id = %s ORDER BY attempt DESC",
            (assignment_id,),
        )
    ).fetchall()
    counted = 0
    for call in calls:
        if call["state"] not in ("throttled", "not_started"):
            break
        counted += _gave_nothing(call["state"], call["reason"])
    return counted


async def _wait_or_park(
    connection: Connection,
    assignment: dict[str, Any],
    invocation: dict[str, Any],
    invocation_id: uuid.UUID,
    reason: str | None,
    resets: float | None = None,
) -> None:
    """After a call that gave nothing and cost nothing: the work waits before it is
    taken up again, longer each time, and after enough of them a person is asked. Its
    grant is given back either way, so that whoever is alive when the wait is over takes
    it up. A refusal whose window the provider said resets at a time is waited out to
    then at least, and a park carries that time: a person's retry does not launch into
    a window still shut (S5-S2A-1.5)."""
    in_a_row = await _given_nothing_in_a_row(connection, assignment["assignment_id"])
    parking = in_a_row >= CALLS_THAT_GIVE_NOTHING
    if parking:
        await _park(
            connection,
            assignment,
            invocation_id,
            f"{in_a_row} calls in a row gave nothing: {reason}",
        )
    wait = 0 if parking else min(FIRST_WAIT_SECONDS * 2 ** (in_a_row - 1), LONGEST_WAIT_SECONDS)
    if wait or resets is not None:
        await connection.execute(
            "UPDATE assignments SET not_before = greatest("
            "clock_timestamp() + make_interval(secs => %s), to_timestamp(%s)), "
            "waiting_because = %s WHERE assignment_id = %s",
            (
                wait,
                resets if resets is not None else 0,
                reason if resets is None else f"{reason} (the provider's window resets then)",
                assignment["assignment_id"],
            ),
        )
    if parking:
        return
    if assignment["grant_id"] == invocation["grant_id"]:
        await _release(connection, assignment)


async def _has_a_successor(connection: Connection, invocation: dict[str, Any]) -> bool:
    row = await (
        await connection.execute(
            "SELECT 1 FROM invocations WHERE assignment_id = %s AND attempt > %s LIMIT 1",
            (invocation["assignment_id"], invocation["attempt"]),
        )
    ).fetchone()
    return row is not None


async def _require_may_start(connection: Connection, assignment: dict[str, Any]) -> None:
    await require_still_due(connection, assignment)
    if assignment["kind"] not in (RECONFIRM, CORRECT) and assignment["story_id"] is not None:
        await require_startable(
            connection, assignment["project_id"], assignment["story_id"], assignment["behaviour_id"]
        )
    require_open(
        await closure_of_feature(
            connection, assignment["project_id"], assignment["feature_id"], assignment["story_id"]
        )
    )


async def _as_it_stands(connection: Connection, assignment: dict[str, Any]) -> dict[str, Any]:
    """The revisions and the decision basis of what the work is about, now."""
    if assignment["kind"] == "counterpart":
        # What a counterpart's review is about is its round, and the round fences what its
        # reply may do (S4-3.3): a reply to a round on a basis that moved meanwhile reaches
        # the exchange, which keeps it as evidence of what it reviewed (S4-S3A-1.2).
        round_ = await (
            await connection.execute(
                # A review waiting for a counterpart is the counterpart's as an open one is:
                # its wait ending where the call is admitted changes nothing the call is
                # about.
                "SELECT r.state, CASE WHEN e.state = 'waiting' AND e.waiting_for = "
                "'counterpart' THEN 'open' ELSE e.state END AS exchange_state "
                "FROM exchange_rounds r JOIN exchanges e USING (exchange_id) "
                "WHERE r.round_id = %s",
                (uuid.UUID(assignment["issued_on"]["round_id"]),),
            )
        ).fetchone()
        return {
            "round": f"{assignment['issued_on']['round_id']}:"
            + (f"{round_['state']}:{round_['exchange_state']}" if round_ else "gone")
        }
    if assignment["story_id"] is None:
        return {
            "basis": await feature_basis(
                connection, assignment["project_id"], assignment["feature_id"]
            )
        }
    story = await (
        await connection.execute(
            "SELECT revision, list_revision FROM stories WHERE project_id = %s AND story_id = %s",
            (assignment["project_id"], assignment["story_id"]),
        )
    ).fetchone()
    assert story is not None
    return {
        "story_revision": story["revision"],
        "list_revision": story["list_revision"],
        "basis": await story_basis(connection, assignment["project_id"], assignment["story_id"]),
    }


async def _ended_for_good(
    connection: Connection, assignment: dict[str, Any], invocation: dict[str, Any]
) -> str:
    """Why the result will never be applied, or empty if it still may be."""
    # Work that is ended for good (a cancel, a rejection, a reopened red) is retired by
    # whatever ended it.
    if assignment["state"] == "retired":
        return "the work it was for was ended"
    under = invocation["applied_under"] or invocation["grant_id"]
    if assignment["state"] in ("done", "asked") and assignment["grant_id"] != under:
        # Finished, and not under the grant this result acts under: by a roadmap approved
        # meanwhile, say. Work finished under that grant was finished by this apply, or by
        # the same hands, and the rest of it goes on.
        return "the work it was for was finished by other means"
    if assignment["state"] in ("wanted", "granted") and assignment["grant_id"] != under:
        return "the grant it was to be applied under no longer holds the work"
    # Is it still about what there is? What it expects moves only by what its own
    # effects said they changed, so a decision made between two of them is seen.
    now = await _as_it_stands(connection, assignment)
    expected = invocation["expects"]
    if assignment["kind"] == "counterpart" and "round" not in expected:
        # Admitted by the build before step 3a's first review, which expected the feature's
        # basis. What it is about is its round, and the round still being owed, which the
        # work being live says, is what lets its reply reach the exchange (S4-S3A-2.1).
        expected = {"round": now["round"]}
    if any(expected.get(name) != value for name, value in now.items()):
        return "what it was about has changed since the call was admitted"
    return ""


async def _overtake(
    connection: Connection, assignment: dict[str, Any], invocation: dict[str, Any], reason: str
) -> None:
    """The result will be applied to nothing, through no fault of the reply.

    If the work is still owed, and is held by the grant this result acted under, it is
    not left there: whoever holds that grant has been answered, and nobody would come
    back for it. It is wanted again and announced again. When as many calls have been
    made for it as a person is asked after, it is parked instead: being nobody's fault
    does not make a fourth paid call free."""
    await connection.execute(
        "UPDATE invocations SET state = 'overtaken', reason = %s WHERE invocation_id = %s",
        (reason, invocation["invocation_id"]),
    )
    await _note(
        connection,
        assignment,
        "invocation.overtaken",
        invocation["invocation_id"],
        invocation["attempt"],
    )
    under = invocation["applied_under"] or invocation["grant_id"]
    if assignment["state"] != "granted" or assignment["grant_id"] != under:
        return
    if invocation["retry_of"] is not None:
        # The one call a person allowed was spent on a result the work had moved past:
        # they are asked again, and no other call is made in its place (S5-S2A-1.1).
        await _park(connection, assignment, invocation["invocation_id"], _RETRIED_IN_VAIN)
        return
    if await _calls_made(connection, assignment["assignment_id"]) >= ATTEMPTS_BEFORE_ASKING:
        await _park(
            connection,
            assignment,
            invocation["invocation_id"],
            f"{ATTEMPTS_BEFORE_ASKING} calls gave nothing that could be used",
        )
        return
    await _release(connection, assignment)
    await connection.execute(
        "UPDATE outbox SET published_at = NULL WHERE message_id = %s",
        (assignment["command_message_id"],),
    )


async def _release(connection: Connection, assignment: dict[str, Any]) -> None:
    """Take the grant back: the work is wanted again, by whoever is alive to do it."""
    if assignment["state"] != "granted":
        return
    await connection.execute(
        "UPDATE assignments SET state = 'wanted', grant_id = NULL, granted_to = NULL, "
        "granted_worker = NULL, first_effect_at = NULL WHERE assignment_id = %s",
        (assignment["assignment_id"],),
    )
    await append_event(
        connection,
        assignment["project_id"],
        "assignment.grant_revoked",
        subject_id=_subject(assignment),
        payload={
            "assignment_id": str(assignment["assignment_id"]),
            "grant_id": str(assignment["grant_id"]),
            "worker": assignment["granted_to"],
        },
    )


async def _park(
    connection: Connection, assignment: dict[str, Any], invocation_id: uuid.UUID, why: str
) -> None:
    """Nothing more is called for this work until a person says so. The grant is taken
    back, so that whoever is alive then can take the work up."""
    await connection.execute(
        "UPDATE assignments SET parked = %s WHERE assignment_id = %s",
        (why, assignment["assignment_id"]),
    )
    await _release(connection, assignment)
    await connection.execute(
        "INSERT INTO inbox_items (item_id, project_id, kind, invocation_id) "
        "VALUES (%s, %s, 'invocation', %s)",
        (uuid.uuid7(), assignment["project_id"], invocation_id),
    )


async def _unpark(connection: Connection, assignment: dict[str, Any]) -> None:
    await connection.execute(
        "UPDATE assignments SET parked = NULL WHERE assignment_id = %s",
        (assignment["assignment_id"],),
    )
    await _close_inbox(connection, assignment["assignment_id"])


async def _asked_about(connection: Connection, invocation_id: uuid.UUID) -> bool:
    """Whether a person is still being asked about this call."""
    row = await (
        await connection.execute(
            "SELECT 1 FROM inbox_items WHERE invocation_id = %s AND state = 'open'",
            (invocation_id,),
        )
    ).fetchone()
    return row is not None


async def _close_inbox(connection: Connection, assignment_id: uuid.UUID) -> None:
    await connection.execute(
        "UPDATE inbox_items SET state = 'closed' WHERE state = 'open' AND invocation_id IN "
        "(SELECT invocation_id FROM invocations WHERE assignment_id = %s)",
        (assignment_id,),
    )


async def _note(
    connection: Connection,
    assignment: dict[str, Any],
    event: str,
    invocation_id: uuid.UUID,
    attempt: int,
) -> None:
    await append_event(
        connection,
        assignment["project_id"],
        event,
        subject_id=_subject(assignment),
        payload={
            "invocation_id": str(invocation_id),
            "assignment_id": str(assignment["assignment_id"]),
            "attempt": attempt,
        },
    )


def _subject(assignment: dict[str, Any]) -> str:
    return str(assignment["behaviour_id"] or assignment["story_id"] or assignment["feature_id"])


def reply_problem(result: ProviderResult, schema: Mapping[str, Any]) -> str | None:
    """Why what a call returned is not the structured answer it was asked for, or None
    if it is, or if the call returned nothing to check. Asking the provider to enforce a
    schema is not its having done so."""
    if result.outcome is not Outcome.RETURNED:
        return None
    reply = result.terminal.structured_output if result.terminal is not None else None
    if reply is None:
        return "the reply did not carry the structured answer it was asked for"
    return schema_problem(reply, dict(schema))


def _ending(result: ProviderResult, problem: str | None) -> tuple[str, str | None]:
    if result.outcome is Outcome.RETURNED:
        return ("rejected", problem) if problem else ("returned", None)
    if result.outcome is Outcome.ERRORED:
        assert result.terminal is not None
        # The adapter's own account of the failure first, where it gives one: the
        # provider's words, which a person deciding about the call can use. The kind
        # of ending stays with the evidence.
        return "errored", (
            result.reason
            or result.terminal.subtype
            or result.terminal.terminal_reason
            or "an error"
        )
    if result.outcome is Outcome.NOT_STARTED:
        return "not_started", result.reason
    if result.outcome is Outcome.THROTTLED:
        assert result.terminal is not None
        said = result.reason or result.terminal.envelope.get("result") or ""
        status = result.terminal.envelope.get("api_error_status")
        return "throttled", f"throttled: {said or f'API status {status}'}"
    return "uncertain", result.reason


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(dict(value), sort_keys=True).encode()).hexdigest()
