"""Outages of the control plane's Redis, on the ledger once each.

The control plane tries its Redis every turn. The first failure after a success begins
an outage, and the first success after it ends it; each is recorded in PostgreSQL under
the term that saw it, so a control plane that replaces another during an outage ends the
outage it finds open. The projects an outage touched are those registered when it
began: each is written `transport.unreachable` and then `transport.restored`, naming the
outage, and each write is marked as it is made, so a publication cut short is resumed
and never repeated (S5-1.8, S5-2.7).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable

from relay.application.leadership import NotLeader, require_term, term
from relay.persistence.database import Pool
from relay.persistence.ledger import append_event


class Outages:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def unreachable(self, why: str, at: float | None = None) -> None:
        """Redis could not be reached, at `at` (seconds since the epoch; now if None): an
        outage begins then, unless one is open, and its projects are those registered by
        then (S5-S2B-3.5)."""
        async with self._pool.connection() as connection, connection.transaction():
            await require_term(connection)
            await connection.execute("LOCK TABLE transport_outages IN EXCLUSIVE MODE")
            open_one = await (
                await connection.execute("SELECT 1 FROM transport_outages WHERE ended_at IS NULL")
            ).fetchone()
            if open_one is None:
                outage_id = uuid.uuid7()
                began = await (
                    await connection.execute(
                        "INSERT INTO transport_outages (outage_id, began_at, began_term, why) "
                        "VALUES (%s, coalesce(to_timestamp(%s), clock_timestamp()), %s, %s) "
                        "RETURNING began_at",
                        (outage_id, at, term() or 0, why),
                    )
                ).fetchone()
                assert began is not None
                await connection.execute(
                    "INSERT INTO outage_projects (outage_id, project_id) "
                    "SELECT %s, project_id FROM projects WHERE opened_at <= %s",
                    (outage_id, began["began_at"]),
                )
        await self.tell()

    async def reached(self, at: float | None = None) -> None:
        """Redis was reached, at `at` (now if None): an outage open is over then."""
        async with self._pool.connection() as connection, connection.transaction():
            await require_term(connection)
            await connection.execute(
                "UPDATE transport_outages SET ended_at = greatest(began_at, "
                "coalesce(to_timestamp(%s), clock_timestamp())), ended_term = %s "
                "WHERE ended_at IS NULL",
                (at, term() or 0),
            )
        await self.tell()

    async def tell(self) -> None:
        """Write what each touched project has not yet been told, one project and one event
        at a time."""
        async with self._pool.connection() as connection:
            owed = await (
                await connection.execute(
                    "SELECT p.outage_id, p.project_id, o.why, o.began_at, o.ended_at, "
                    "NOT p.unreachable_written AS unreachable, "
                    "o.ended_at IS NOT NULL AND NOT p.restored_written AS restored "
                    "FROM outage_projects p JOIN transport_outages o USING (outage_id) "
                    "WHERE NOT p.unreachable_written "
                    "OR (o.ended_at IS NOT NULL AND NOT p.restored_written) "
                    "ORDER BY o.began_at, p.project_id"
                )
            ).fetchall()
        for each in owed:
            for kind, column in (
                ("transport.unreachable", "unreachable_written"),
                ("transport.restored", "restored_written"),
            ):
                if not each[kind.split(".")[1]]:
                    continue
                async with self._pool.connection() as connection, connection.transaction():
                    await require_term(connection)
                    marked = await (
                        await connection.execute(
                            f"UPDATE outage_projects SET {column} = true WHERE outage_id = %s "
                            f"AND project_id = %s AND NOT {column} RETURNING 1",
                            (each["outage_id"], each["project_id"]),
                        )
                    ).fetchone()
                    if marked is None:
                        continue  # written by another meanwhile
                    await append_event(
                        connection,
                        each["project_id"],
                        kind,
                        payload={
                            "outage_id": str(each["outage_id"]),
                            "why": each["why"],
                            "began_at": each["began_at"].isoformat(),
                            **(
                                {"ended_at": each["ended_at"].isoformat()}
                                if kind == "transport.restored"
                                else {}
                            ),
                        },
                    )


class TransportLedger:
    """What the control plane observes of its Redis, put on the ledger in the order it
    observed it.

    An observation is noted where it is made, at the moment a Redis command returns or
    raises, before anything else is awaited: so two publishers' observations are in the
    order Redis gave them (S5-S2B-3.2), and noting one takes no lock and no connection,
    holds up no publication (S5-S2B-3.3). Each keeps the time it was made, which is when
    an outage began or ended and which projects it touched (S5-S2B-3.5). One consumer at a
    time records what is noted, oldest first (S5-S2B-3.1); one that cannot be recorded
    now stays, with those after it, for the next turn (S5-S2B-2.4). Recording never stops
    the control plane; a failure is said once.
    """

    def __init__(
        self, outages: Outages, say: Callable[[str], None], clock: Callable[[], float] = time.time
    ) -> None:
        self._outages = outages
        self._say = say
        self._clock = clock
        # Not yet recorded, oldest first: why Redis could not be reached, or None for
        # reached, with when. Only changes are kept.
        self._pending: list[tuple[str | None, float]] = []
        self._down = False
        self._said = ""
        self._recording = asyncio.Lock()

    def observed(self, unreachable: str | None) -> None:
        """Redis answered (None), or could not be reached, and why: noted now."""
        last_down = (self._pending[-1][0] is not None) if self._pending else self._down
        if (unreachable is not None) != last_down:
            self._pending.append((unreachable, self._clock()))

    async def observe(self, unreachable: str | None) -> None:
        self.observed(unreachable)
        await self.record()

    async def record(self) -> None:
        """Record what is noted, oldest first, and tell each project what it is owed."""
        async with self._recording:
            while self._pending:
                observed, at = self._pending[0]
                try:
                    if observed is None:
                        await self._outages.reached(at)
                    else:
                        await self._outages.unreachable(observed, at)
                except NotLeader:
                    self._pending.clear()
                    return
                except Exception as failure:  # noqa: BLE001 - said, and tried again next turn
                    self._failed(failure)
                    return
                self._pending.pop(0)
                self._down = observed is not None
            try:
                # Whatever a publication cut short left owed, written now.
                await self._outages.tell()
            except NotLeader:
                return
            except Exception as failure:  # noqa: BLE001 - said, and tried again next turn
                self._failed(failure)
                return
            self._said = ""

    def _failed(self, failure: Exception) -> None:
        if self._said != repr(failure):
            self._say(f"relay: an outage of Redis could not be put on the ledger yet: {failure!r}")
        self._said = repr(failure)
