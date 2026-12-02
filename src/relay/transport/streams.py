"""Redis Streams transport. Consumer groups share work among eligible workers; they do not
broadcast. Delivery is at least once, so every handler needs a durable receipt."""

from __future__ import annotations

import json
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

import redis.asyncio as redis
from redis.client import NEVER_DECODE
from redis.exceptions import ResponseError


@dataclass(frozen=True)
class Delivery:
    entry_id: str
    message_id: uuid.UUID
    envelope: dict[str, Any]
    # The entry's fields as Redis held them, name and value in turn.
    fields: tuple[bytes, ...] = ()


@dataclass(frozen=True)
class Unreadable:
    """An entry that is not a message: kept as Redis held it, for a person to read."""

    entry_id: str
    fields: tuple[bytes, ...]
    why: str
    # Its message identity, if that much of it could be read.
    message_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Reclaimed:
    """An entry taken over from the consumer that had it, and how long it had lain
    there, both as found in the same step as the claim."""

    entry: Delivery | Unreadable
    # The name as text, if it is text with no control character in it; its bytes always,
    # so that a name of any bytes is kept whole and no two names are kept alike.
    previous: str | None
    idle_ms: int
    previous_raw: bytes = b""


# Entries are read undecoded, each made sense of on its own: one that is not text, or
# not a message, is then one entry to set aside and not a read that fails for the batch.
_READ = (
    "return redis.call('XREADGROUP', 'GROUP', ARGV[1], ARGV[2], 'COUNT', ARGV[3], "
    "'STREAMS', KEYS[1], '>')"
)
# Who had each entry and for how long, and the claim, in one step Redis runs whole: so
# what is recorded of the claim is true of it, whatever another consumer does meanwhile.
_RECLAIM = """
local out = {}
local pending = redis.call('XPENDING', KEYS[1], ARGV[1], 'IDLE', ARGV[3], '-', '+', ARGV[4])
for _, held in ipairs(pending) do
  local claimed = redis.call('XCLAIM', KEYS[1], ARGV[1], ARGV[2], ARGV[3], held[1])
  if claimed[1] then
    table.insert(out, {claimed[1][1], claimed[1][2], held[2], held[3]})
  end
end
return out
"""


class Streams:
    def __init__(self, client: redis.Redis, prefix: str = "") -> None:
        if not client.connection_pool.connection_kwargs.get("decode_responses"):
            # Cursors and fields are compared as text; bytes would never match.
            raise ValueError("Streams needs a Redis client created with decode_responses=True")
        self._client = client
        self._prefix = prefix

    async def append(self, stream: str, message_id: uuid.UUID, envelope: dict[str, Any]) -> None:
        await self._client.xadd(
            self._key(stream), {"message_id": str(message_id), "envelope": json.dumps(envelope)}
        )

    async def read(
        self, stream: str, *, group: str, consumer: str, count: int = 10
    ) -> list[Delivery | Unreadable]:
        await self._ensure_group(stream, group)
        response: Any = await self._raw(_READ, stream, group, consumer, count)
        return [
            _entry(entry_id, fields)
            for _, entries in response or []
            for entry_id, fields in entries
        ]

    async def claim_abandoned(
        self, stream: str, *, group: str, consumer: str, idle_for_ms: int, count: int = 10
    ) -> list[Reclaimed]:
        """Take over deliveries another consumer received but never acknowledged."""
        await self._ensure_group(stream, group)
        response: Any = await self._raw(_RECLAIM, stream, group, consumer, idle_for_ms, count)
        return [
            Reclaimed(_entry(entry_id, fields), _name(previous), int(idle), previous)
            for entry_id, fields, previous, idle in response or []
        ]

    async def acknowledge(self, stream: str, group: str, delivery: Delivery | Unreadable) -> None:
        await self._client.xack(self._key(stream), group, delivery.entry_id)

    def key(self, stream: str) -> str:
        """The stream's key in Redis, as dead letters and the ledger name it."""
        return self._key(stream)

    async def _raw(self, script: str, stream: str, *arguments: Any) -> Any:
        return await self._client.execute_command(  # type: ignore[no-untyped-call]
            "EVAL", script, 1, self._key(stream), *arguments, **{NEVER_DECODE: True}
        )

    async def _ensure_group(self, stream: str, group: str) -> None:
        try:
            await self._client.xgroup_create(self._key(stream), group, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    @property
    def client(self) -> redis.Redis:
        """The broker itself, for what is not a stream of commands: the log tail's own."""
        return self._client

    def _key(self, stream: str) -> str:
        return f"{self._prefix}:{stream}" if self._prefix else stream


def _name(raw: bytes) -> str | None:
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        return None
    return None if any(unicodedata.category(c)[0] == "C" for c in text) else text


def _entry(entry_id: bytes, raw: list[bytes]) -> Delivery | Unreadable:
    identity, fields = entry_id.decode(), tuple(raw)
    # The message identity is read from its own field, whatever else the entry holds,
    # so that an entry set aside still names its message (S5-S1-2.5). Two fields of
    # that name are no identity.
    named_raw = [
        value
        for name, value in zip(fields[::2], fields[1::2], strict=False)
        if name == b"message_id"
    ]
    message_id: uuid.UUID | None = None
    if len(named_raw) == 1:
        try:
            message_id = uuid.UUID(named_raw[0].decode("ascii"))
        except ValueError:
            message_id = None
    try:
        text = [field.decode() for field in fields]
    except UnicodeDecodeError as error:
        return Unreadable(identity, fields, f"it is not UTF-8: {error}", message_id)
    named = dict(zip(text[::2], text[1::2], strict=False))
    if message_id is None:
        return Unreadable(identity, fields, "it has no message identity")
    try:
        envelope = json.loads(named["envelope"])
    except KeyError, ValueError, RecursionError:
        # Nested past what the parser goes into is as unreadable as broken (S5-S1-1.3).
        return Unreadable(identity, fields, "its envelope is not JSON", message_id)
    if not isinstance(envelope, dict):
        return Unreadable(identity, fields, "its envelope is not an object", message_id)
    return Delivery(identity, message_id, envelope, fields)
