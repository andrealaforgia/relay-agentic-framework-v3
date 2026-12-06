"""The refresh workflow (slice I-8, step 2): a carried refresh run's plan, walked in order,
durable and resumable.

Each operation has a stable identity and an input digest, and is bound to the call,
review or execution it becomes in the transaction that admits or reserves it: so a
resumer, or a second one at the same time, finds what was done and never does it again.
Where an operation cannot go on, the workflow stops and says what it needs; nothing is
assumed, and nothing is decided for the Product Owner."""

from __future__ import annotations

import hashlib
import json
import random
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from psycopg.types.json import Jsonb

from relay.ingest import claims, questions, runs, theory
from relay.ingest.calls import NeedsDecision
from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool

Bind = Callable[[Connection, uuid.UUID], Awaitable[None]]
SAMPLE = 2
# A call's settled states: applied, or one that gave nothing usable. `intended` and
# `returned` are not settled: `relay ingest discover --finish` settles them (I-3).
TERMINAL_CALLS = ("applied", "unusable", "gave_nothing", "not_started", "uncertain")


class Doer(Protocol):
    """What the workflow asks for, made by the command with real means and by tests with
    stand-ins."""

    async def reanalyse(self, run: str, stage: str, scopes: tuple[str, ...], admitted: Bind) -> dict[str, Any]: ...  # fmt: skip

    async def review(self, run: str, claims_chosen: list[str]) -> dict[str, Any]: ...

    async def verify(self, run: str, proposal: str, reserved: Bind) -> dict[str, Any]: ...


@dataclass
class Stopped:
    """Where the workflow stopped, and what it needs to go on."""

    operation: str | None
    why: str
    needs: list[str] = field(default_factory=list)


def _digest(said: Any) -> str:
    return hashlib.sha256(json.dumps(said, sort_keys=True, default=str).encode()).hexdigest()


def reanalysis_scope(
    run: dict[str, Any], bound: tuple[str, ...] = (), explore: int = 0, sample: int = SAMPLE
) -> dict[str, Any]:
    """What a refresh reanalyses: the components it affected, and up to `sample`
    neighbouring components, which are those holding a claim related by any recorded
    relation to a claim in an affected one, in order of how many such relations reach
    them. Nothing else, unless `explore` asks for components chosen at random with the
    target commit as seed. `bound` (`--scope`) bounds all of it (I-8-R3.7)."""
    record = run["refresh"]
    compared = record["compared"]
    affected = set(record["summary"]["affected_components"])
    claims_of = {
        claim: verdict
        for claim, verdict in compared["claims"].items()
        if verdict["state"] != "current"
    }
    scopes = record.get("scopes_of_claims", {})
    reach: dict[str, int] = {}
    for source, target, _ in record.get("relations", []):
        for one, other in ((source, target), (target, source)):
            home, there = scopes.get(one), scopes.get(other)
            if home in affected and there and there not in affected and one in claims_of:
                reach[there] = reach.get(there, 0) + 1
    neighbours = [name for name, _ in sorted(reach.items(), key=lambda pair: (-pair[1], pair[0]))][
        :sample
    ]
    explored: list[str] = []
    if explore:
        others = sorted({*scopes.values()} - affected - set(neighbours))
        explored = random.Random(run["commit_hash"]).sample(others, min(explore, len(others)))
    every = sorted(affected | set(neighbours) | set(explored))
    if bound:
        every = [
            each
            for each in every
            if any(each == b or each.startswith(b + "/") or b == "." for b in bound)
        ]
    return {
        "components": every,
        "affected": sorted(affected),
        "neighbours": neighbours,
        "explored": explored,
        "bounded_by": list(bound),
        "not_known": "downstream impact beyond recorded relations is not known"
        if not neighbours
        else None,
    }


async def make_plan(
    connection: Connection, run: dict[str, Any], *, bound: tuple[str, ...] = (), explore: int = 0,
) -> uuid.UUID:  # fmt: skip
    """The plan of a carried refresh run, made once. An empty scope plans no call: no
    stage is planned, and the scopes are never left empty for a call to read as the
    whole checkout (I-8-R1.7)."""
    if run["refresh_plan"] is not None:
        return uuid.UUID(str(run["refresh_plan"]))
    scope = reanalysis_scope(run, bound, explore)
    found = await claims._read(connection, run["run_id"])
    shown = claims.shown(found)
    asked = questions.shown(found)
    plan = uuid.uuid7()
    operations: list[tuple[str, dict[str, Any]]] = []
    components = tuple(scope["components"])
    if components:
        operations.append(("reanalyse", {"stage": "architecture", "scopes": list(components)}))
        operations.append(("reanalyse", {"stage": "behaviour", "scopes": list(components)}))
        operations.append(("review", {"scopes": list(components)}))
        proposals = await (
            await connection.execute(
                "SELECT proposal_id, directory FROM ingest_verify_proposals WHERE run_id = %s "
                "AND no_longer IS NULL ORDER BY proposed_at",
                (run["run_id"],),
            )
        ).fetchall()
        for each in proposals:
            if any(
                each["directory"] == c or each["directory"].startswith(c + "/") or c == "."
                for c in components
            ):
                operations.append(
                    (
                        "verify",
                        {"proposal": str(each["proposal_id"]), "directory": each["directory"]},
                    )
                )
    operations.append(("publish", {}))
    for position, (kind, target) in enumerate(operations):
        # What it is shown, and what its result would change: the claims of its scope
        # that are not current, with their words and citations, and the decision in
        # force on each question about them (I-8-R3.3).
        within = target.get("scopes") or ([target["directory"]] if "directory" in target else [])
        shown_to = [
            {"claim": each["claim"], "statement": each["statement"], "lifecycle": each["lifecycle"],
             "impact": each["impact"], "citations": [c["citation"] for c in each["citations"]]}
            for each in shown
            if (each["lifecycle"] != "current" or each["impact"])
            and any(each["scope"] == c or each["scope"].startswith(c + "/") or c == "." for c in within)
        ]  # fmt: skip
        decided = [
            {"question": each["question"], "decision": (each["decision"] or {}).get("decision"),
             "revision": (each["decision"] or {}).get("revision"), "state": each["state"]}
            for each in asked
        ]  # fmt: skip
        await connection.execute(
            "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
            "target, input_digest) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (uuid.uuid7(), run["run_id"], plan, position, kind, Jsonb(target),
             _digest({"kind": kind, "target": target, "shown": shown_to, "decided": decided})),
        )  # fmt: skip
    await connection.execute(
        "UPDATE ingestion_runs SET refresh_plan = %s, refresh = refresh || %s WHERE run_id = %s",
        (plan, Jsonb({"reanalysis": scope}), run["run_id"]),
    )
    return plan


async def operations_of(connection: Connection, run: uuid.UUID) -> list[dict[str, Any]]:
    return [
        dict(each)
        for each in await (
            await connection.execute(
                "SELECT * FROM ingest_refresh_operations WHERE run_id = %s AND plan_id = "
                "(SELECT refresh_plan FROM ingestion_runs WHERE run_id = %s) ORDER BY position",
                (run, run),
            )
        ).fetchall()
    ]


def _binder(operation: uuid.UUID, column: str) -> Bind:
    """Record what an operation became, in the transaction that admits or reserves it.
    Another resumer that got there first makes this one's admission fail, before
    anything is spent (I-8-R2.6)."""

    async def bind(connection: Connection, made: uuid.UUID) -> None:
        row = await (
            await connection.execute(
                f"SELECT state, {column} AS bound FROM ingest_refresh_operations "
                "WHERE operation_id = %s FOR UPDATE",
                (operation,),
            )
        ).fetchone()
        assert row is not None
        if row["bound"] is not None or row["state"] != "planned":
            raise Refused("this refresh operation was taken by another command: nothing was spent")
        await connection.execute(
            f"UPDATE ingest_refresh_operations SET {column} = %s, updated_at = clock_timestamp() "
            "WHERE operation_id = %s",
            (made, operation),
        )

    return bind


async def _set(pool: Pool, operation: uuid.UUID, state: str, outcome: Any) -> None:
    async with pool.connection() as connection:
        await connection.execute(
            "UPDATE ingest_refresh_operations SET state = %s, outcome = %s, updated_at = clock_timestamp() "
            "WHERE operation_id = %s",
            (state, Jsonb(json.loads(json.dumps(outcome, default=str))), operation),
        )


async def _settled_call(pool: Pool, call: uuid.UUID) -> str | None:
    """What became of an operation's call: `applied`, or a state in which it gave
    nothing usable, or None while it is not settled."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute("SELECT state FROM ingest_calls WHERE call_id = %s", (call,))
        ).fetchone()
    if row is None:
        return None
    return row["state"] if row["state"] in TERMINAL_CALLS else None


async def advance(
    pool: Pool, run: str, doer: Doer, *, retry: str | None = None, publish_partial: bool = False,
    bound: tuple[str, ...] = (), explore: int = 0,
) -> dict[str, Any]:  # fmt: skip
    """Walk a carried refresh run's plan from where it is, to publication or to the first
    operation that cannot go on (I-8-R1.7, I-8-R2.6, I-8-R3.5)."""
    async with pool.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        if found is None or found["refreshes"] is None:
            raise Refused(f"{run} is not a refresh run")
        await runs._lock(connection, found["project_id"])
        if found["refresh_state"] != "carried":
            raise Refused(
                f"refresh run {run}'s carry has not finished: `relay ingest refresh --resume {run}`"
            )
        await make_plan(connection, found, bound=bound, explore=explore)
        planned = await operations_of(connection, found["run_id"])
        if retry is not None:
            # A new attempt of an operation that gave nothing: a new call, and a new
            # charge, with the earlier one kept (I-8-R3.5).
            chosen = [each for each in planned if str(each["operation_id"]) == retry]
            if len(chosen) != 1 or chosen[0]["state"] != "consumed_no_result":
                raise Refused(
                    f"there is no operation {retry} of this refresh that gave nothing to retry"
                )
            each = chosen[0]
            await connection.execute(
                "UPDATE ingest_refresh_operations SET state = 'planned', call_id = NULL, "
                "execution_id = NULL, attempts = attempts || %s, outcome = NULL WHERE operation_id = %s",
                (
                    Jsonb([{"call": str(each["call_id"]), "outcome": each["outcome"]}]),
                    each["operation_id"],
                ),
            )
        if publish_partial:
            for each in planned:
                if each["kind"] != "publish" and each["state"] in ("planned", "consumed_no_result"):
                    await connection.execute(
                        "UPDATE ingest_refresh_operations SET state = 'skipped', outcome = %s "
                        "WHERE operation_id = %s",
                        (
                            Jsonb({"why": "the operator published partial knowledge"}),
                            each["operation_id"],
                        ),
                    )
        planned = await operations_of(connection, found["run_id"])
    done: list[dict[str, Any]] = []
    for each in planned:
        identity = each["operation_id"]
        if each["state"] in ("done", "skipped"):
            continue
        if each["state"] == "consumed_no_result":
            return _stopped(run, planned, done, Stopped(
                str(identity), "a call was made and gave nothing usable; its charge is kept",
                [f"`relay ingest refresh --resume {run} --retry {identity}` makes a new attempt",
                 f"`relay ingest refresh --resume {run} --publish-partial` publishes what is known"],
            ))  # fmt: skip
        if each["kind"] == "reanalyse":
            if each["call_id"] is not None:
                state = await _settled_call(pool, each["call_id"])
                if state is None:
                    return _stopped(run, planned, done, Stopped(
                        str(identity), f"its call {each['call_id']} is not settled",
                        ["`relay ingest discover --finish` settles it"],
                    ))  # fmt: skip
                await _set(pool, identity, "done" if state == "applied" else "consumed_no_result",
                           {"call": str(each["call_id"]), "state": state})  # fmt: skip
                if state != "applied":
                    return await advance(pool, run, doer)
                done.append({"operation": str(identity), "call": str(each["call_id"])})
                if await _after_stage(pool, run, each, str(each["call_id"])):
                    return await advance(pool, run, doer)
                continue
            try:
                made = await doer.reanalyse(run, each["target"]["stage"], tuple(each["target"]["scopes"]),
                                            _binder(identity, "call_id"))  # fmt: skip
            except NeedsDecision as needs:
                return _stopped(
                    run, planned, done, Stopped(str(identity), str(needs), [str(needs)])
                )
            state = made.get("state")
            await _set(pool, identity, "done" if state == "applied" else "consumed_no_result",
                       {"call": made.get("call"), "state": state, "reason": made.get("reason")})  # fmt: skip
            if state != "applied":
                return await advance(pool, run, doer)
            done.append({"operation": str(identity), "call": made.get("call")})
            if await _after_stage(pool, run, each, made.get("call")):
                return await advance(pool, run, doer)
        elif each["kind"] == "review":
            async with pool.connection() as connection:
                found = await claims._read(connection, uuid.UUID(run))
            to_review = [
                c["claim"] for c in claims.shown(found)
                if c["carried_from"] is None and any(
                    c["scope"] == s or c["scope"].startswith(s + "/") or s == "." for s in each["target"]["scopes"])
            ]  # fmt: skip
            if not to_review:
                await _set(
                    pool, identity, "skipped", {"why": "reanalysis recorded no claim to review"}
                )
                continue
            reviewed = await doer.review(run, to_review)
            if reviewed.get("blocked"):
                return _stopped(
                    run,
                    planned,
                    done,
                    Stopped(str(identity), reviewed["blocked"], [reviewed["blocked"]]),
                )
            await _set(pool, identity, "skipped" if reviewed.get("skipped") else "done", reviewed)
        elif each["kind"] == "verify":
            if each["execution_id"] is not None:
                async with pool.connection() as connection:
                    row = await (
                        await connection.execute(
                            "SELECT state, ended_as FROM ingest_verifications WHERE execution_id = %s",
                            (each["execution_id"],),
                        )
                    ).fetchone()
                if row is None or row["state"] != "ended":
                    return _stopped(run, planned, done, Stopped(
                        str(identity), f"its execution {each['execution_id']} is not settled",
                        ["`relay ingest verify recover` settles it"],
                    ))  # fmt: skip
                await _set(
                    pool,
                    identity,
                    "done",
                    {"execution": str(each["execution_id"]), "ended_as": row["ended_as"]},
                )
                continue
            try:
                ran = await doer.verify(
                    run, each["target"]["proposal"], _binder(identity, "execution_id")
                )
            except Refused as refused:
                return _stopped(run, planned, done, Stopped(
                    str(identity), str(refused),
                    [f"`relay ingest verify allow {each['target']['proposal']}` grants it for this run"],
                ))  # fmt: skip
            await _set(pool, identity, "done", ran)
        elif each["kind"] == "publish":
            from relay.ingest import resolutions

            async with pool.connection() as connection, connection.transaction():
                found = await runs.read_in(connection, run)
                assert found is not None
                await runs._lock(connection, found["project_id"])
                # What the Product Owner chose of a contest takes effect before publication.
                await resolutions.settle_contests(connection, found)
                project = found["project_id"]
            made = await theory.publish(pool, str(project), run)
            await _set(pool, identity, "done", made)
            return {"run": run, "state": "published", "theory": made, "done": done}
    return {"run": run, "state": "published", "done": done}


async def _after_stage(pool: Pool, run: str, operation: dict[str, Any], call: str | None) -> bool:
    """When an operation's call has been applied: plan another call for the targets its
    bound deferred; and when no call of its stage is left, end the stage, applying what
    it staged (I-8-R3.1, I-8-R3.4)."""
    from relay.ingest import resolutions

    stage = operation["target"]["stage"]
    async with pool.connection() as connection, connection.transaction():
        found = await runs.read_in(connection, run)
        assert found is not None
        await runs._lock(connection, found["project_id"])
        deferred: list[str] = []
        if call is not None:
            row = await (
                await connection.execute(
                    "SELECT targets FROM ingest_calls WHERE call_id::text = %s", (call,)
                )
            ).fetchone()
            deferred = list(((row or {}).get("targets") or {}).get("deferred") or [])
        if deferred:
            # Another call of the stage, after this one: everything after it moves down.
            await connection.execute(
                "UPDATE ingest_refresh_operations SET position = position + 1000 WHERE plan_id = %s "
                "AND position > %s",
                (operation["plan_id"], operation["position"]),
            )
            await connection.execute(
                "UPDATE ingest_refresh_operations SET position = position - 999 WHERE plan_id = %s "
                "AND position > %s",
                (operation["plan_id"], operation["position"] + 999),
            )
            await connection.execute(
                "INSERT INTO ingest_refresh_operations (operation_id, run_id, plan_id, position, kind, "
                "target, input_digest) VALUES (%s, %s, %s, %s, 'reanalyse', %s, %s)",
                (uuid.uuid7(), found["run_id"], operation["plan_id"], operation["position"] + 1,
                 Jsonb({**operation["target"], "deferred_from": str(operation["operation_id"])}),
                 _digest({"deferred": deferred, "after": str(operation["operation_id"])})),
            )  # fmt: skip
            return True
        left = await (
            await connection.execute(
                "SELECT count(*) AS n FROM ingest_refresh_operations WHERE plan_id = %s AND kind = "
                "'reanalyse' AND target->>'stage' = %s AND state <> 'done' AND state <> 'skipped'",
                (operation["plan_id"], stage),
            )
        ).fetchone()
        if left is not None and left["n"] == 0:
            await resolutions.end_stage(connection, found, stage)
    return False


def _stopped(run: str, planned: list[dict[str, Any]], done: list[dict[str, Any]], stop: Stopped) -> dict[str, Any]:  # fmt: skip
    return {
        "run": run, "state": "stopped", "operation": stop.operation, "why": stop.why, "needs": stop.needs,
        "done": done,
        "plan": [{"operation": str(e["operation_id"]), "kind": e["kind"], "target": e["target"], "state": e["state"]}
                 for e in planned],
    }  # fmt: skip
