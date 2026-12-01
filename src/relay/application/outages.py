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

import uuid

from relay.application.leadership import require_term, term
from relay.persistence.database import Pool
from relay.persistence.ledger import append_event


class Outages:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def unreachable(self, why: str) -> None:
        """Redis could not be reached this turn: an outage begins, unless one is open."""
        async with self._pool.connection() as connection, connection.transaction():
            await require_term(connection)
            await connection.execute("LOCK TABLE transport_outages IN EXCLUSIVE MODE")
            open_one = await (
                await connection.execute("SELECT 1 FROM transport_outages WHERE ended_at IS NULL")
            ).fetchone()
            if open_one is None:
                outage_id = uuid.uuid7()
                await connection.execute(
                    "INSERT INTO transport_outages (outage_id, began_term, why) "
                    "VALUES (%s, %s, %s)",
                    (outage_id, term() or 0, why),
                )
                await connection.execute(
                    "INSERT INTO outage_projects (outage_id, project_id) "
                    "SELECT %s, project_id FROM projects",
                    (outage_id,),
                )
        await self.tell()

    async def reached(self) -> None:
        """Redis was reached this turn: an outage open is over."""
        async with self._pool.connection() as connection, connection.transaction():
            await require_term(connection)
            await connection.execute(
                "UPDATE transport_outages SET ended_at = clock_timestamp(), ended_term = %s "
                "WHERE ended_at IS NULL",
                (term() or 0,),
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
