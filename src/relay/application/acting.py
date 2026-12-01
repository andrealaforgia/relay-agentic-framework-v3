"""The fence a deciding transaction is held to by whoever is acting through it.

An effect of a call is settled only by its current try. Some effects decide inside a
service's own transaction, before they come to settle: a reconfirmation completes its
work and may reopen a gate there. The effect names its check here for the duration of
its call, and the service asks it on its own connection, in its own transaction, before
it changes anything: a try that has been taken over then decides nothing (S5-S3-2.2).

A caller that is not an effect names no check, and is held to none by this.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from relay.persistence.database import Connection

FENCE: ContextVar[Callable[[Connection], Awaitable[None]] | None] = ContextVar(
    "relay_acting_fence", default=None
)


async def fenced(connection: Connection) -> None:
    """Ask the check of whoever is acting, if anyone named one: it raises if they may
    not decide here."""
    check = FENCE.get()
    if check is not None:
        await check(connection)
