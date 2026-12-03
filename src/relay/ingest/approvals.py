"""Where a project's source may go, and what an ingestion run may spend (slice I-3, D-34).

Both are standing decisions of the Product Owner's. An approval says: the source of this
project may be given to this provider, until a stated time, with or without the
uncommitted source a run kept. An allowance says how many ingestion calls a run may
make, and optionally at what cost. Neither is the remote policy (D-10) or a boundary
pass, and a call needs all of them."""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from relay.persistence.database import Connection
from relay.persistence.ledger import append_event

# The providers an ingestion call can use: Claude, and Codex as a reviewer (I-6).
PROVIDERS = ("claude", "codex")
DEFAULT_DAYS = 30
LONGEST_DAYS = 365
MOST_CALLS = 10_000


class Refused(Exception):
    """The decision is not one that can be made, as it was asked."""


async def latest(
    connection: Connection, project_id: str, provider: str, *, lock: bool = False
) -> dict[str, Any] | None:
    """The latest revision of a project's approval for a provider, with whether it is in
    force now by the database's clock."""
    row = await (
        await connection.execute(
            "SELECT *, standing = 'in_force' AND until > clock_timestamp() AS in_force "
            "FROM ingest_source_approvals WHERE project_id = %s AND provider = %s "
            "ORDER BY revision DESC LIMIT 1" + (" FOR UPDATE" if lock else ""),
            (project_id, provider),
        )
    ).fetchone()
    return dict(row) if row else None


def as_shown(approval: dict[str, Any] | None) -> str:
    """What a decision about an approval is held to: the revision it was shown, and
    whether that revision was in force. One that ran out between being shown and being
    confirmed is another thing to decide about (I-3-B1.10)."""
    if approval is None:
        return "none"
    standing = (
        "in force" if approval["in_force"] else approval["standing"].replace("in_force", "expired")
    )
    return f"revision {approval['revision']}, {standing}"


async def allow(
    connection: Connection,
    project_id: str,
    provider: str,
    days: int,
    with_uncommitted: bool,
    by: str,
) -> dict[str, Any]:
    """A new revision, in force for `days` from now. It replaces whatever stood."""
    if provider not in PROVIDERS:
        raise Refused(f"source can be approved for one of: {', '.join(PROVIDERS)}")
    if not 0 < days <= LONGEST_DAYS:
        raise Refused(f"an approval is for between 1 and {LONGEST_DAYS} days")
    before = await latest(connection, project_id, provider, lock=True)
    row = await (
        await connection.execute(
            "INSERT INTO ingest_source_approvals (project_id, provider, revision, standing, "
            "with_uncommitted, stated_by, until) VALUES (%s, %s, %s, 'in_force', %s, %s, "
            "clock_timestamp() + make_interval(days => %s)) RETURNING *",
            (
                project_id,
                provider,
                (before["revision"] if before else 0) + 1,
                with_uncommitted,
                by,
                days,
            ),
        )
    ).fetchone()
    assert row is not None
    await append_event(
        connection, project_id, "ingest.source_approved", subject_id=provider,
        payload={"provider": provider, "revision": row["revision"], "by": by,
                 "until": row["until"].isoformat(), "with_uncommitted": with_uncommitted},
    )  # fmt: skip
    return dict(row)


async def disallow(
    connection: Connection, project_id: str, provider: str, by: str
) -> dict[str, Any] | None:
    """Withdraw the approval that stands, as a new revision. None if none was in force."""
    before = await latest(connection, project_id, provider, lock=True)
    if before is None or not before["in_force"]:
        return None
    row = await (
        await connection.execute(
            "INSERT INTO ingest_source_approvals (project_id, provider, revision, standing, "
            "with_uncommitted, stated_by) VALUES (%s, %s, %s, 'withdrawn', false, %s) RETURNING *",
            (project_id, provider, before["revision"] + 1, by),
        )
    ).fetchone()
    assert row is not None
    await append_event(
        connection, project_id, "ingest.source_approval_withdrawn", subject_id=provider,
        payload={"provider": provider, "revision": row["revision"], "by": by},
    )  # fmt: skip
    return dict(row)


async def standing(connection: Connection, project_id: str) -> list[dict[str, Any]]:
    """Each provider's latest approval, as it stands now."""
    rows = await (
        await connection.execute(
            "SELECT DISTINCT ON (provider) *, standing = 'in_force' AND until > clock_timestamp() "
            "AS in_force FROM ingest_source_approvals WHERE project_id = %s "
            "ORDER BY provider, revision DESC",
            (project_id,),
        )
    ).fetchall()
    return [dict(each) for each in rows]


async def allowance(
    connection: Connection, project_id: str, run: str, *, lock: bool = False
) -> dict[str, Any] | None:
    """A run's allowance and what has been admitted against it, if the run is this project's."""
    try:
        identity = uuid.UUID(run)
    except ValueError:
        return None
    row = await (
        await connection.execute(
            "SELECT run_id, project_id, call_limit, cost_limit_usd, allowance_revision, "
            "calls_admitted, configuration FROM ingestion_runs WHERE run_id = %s AND project_id = %s"
            + (" FOR UPDATE" if lock else ""),
            (identity, project_id),
        )
    ).fetchone()
    return dict(row) if row else None


def allowance_as_shown(found: dict[str, Any]) -> str:
    return f"allowance {found['allowance_revision']}"


def limit_of(written: str, *, money: bool) -> Decimal | int | None | str:
    """A limit as it was typed: a number; `none`, for no such limit; or `keep`."""
    said = written.strip().lower()
    if said in ("keep", "none"):
        return said
    try:
        if money:
            value = Decimal(said)
            if not value.is_finite() or value < 0:
                raise Refused("--budget is an amount in US dollars that is not negative")
            return value
        number = int(said)
    except ValueError, InvalidOperation:
        raise Refused(
            "--budget is an amount in US dollars" if money else "--calls is a whole number"
        ) from None
    if not 0 <= number <= MOST_CALLS:
        raise Refused(f"--calls is between 0 and {MOST_CALLS}")
    return number


async def set_limit(
    connection: Connection, project_id: str, run: str, calls: str, cost: str, by: str
) -> dict[str, Any]:
    """Set a run's allowance. A limit not named stays as it is; `none` removes the limit
    on cost. What was admitted is kept, whatever the limits become (I-3-R2.6)."""
    found = await allowance(connection, project_id, run, lock=True)
    if found is None:
        raise Refused(f"{project_id} has no ingestion run {run}")
    new_calls, new_cost = limit_of(calls, money=False), limit_of(cost, money=True)
    if new_calls == "none":
        raise Refused("a run always has a limit on calls once it has an allowance: give a number")
    call_limit = found["call_limit"] if new_calls == "keep" else new_calls
    if call_limit is None:
        raise Refused("this run has no allowance yet: give --calls")
    cost_limit = (
        found["cost_limit_usd"] if new_cost == "keep" else None if new_cost == "none" else new_cost
    )
    row = await (
        await connection.execute(
            "UPDATE ingestion_runs SET call_limit = %s, cost_limit_usd = %s, "
            "allowance_revision = allowance_revision + 1 WHERE run_id = %s "
            "RETURNING run_id, call_limit, cost_limit_usd, allowance_revision, calls_admitted",
            (call_limit, cost_limit, found["run_id"]),
        )
    ).fetchone()
    assert row is not None
    await append_event(
        connection, project_id, "ingest.allowance_set", subject_id=str(found["run_id"]),
        payload={"run": str(found["run_id"]), "calls": call_limit,
                 "cost_usd": None if cost_limit is None else str(cost_limit),
                 "revision": row["allowance_revision"], "by": by},
    )  # fmt: skip
    return dict(row)
