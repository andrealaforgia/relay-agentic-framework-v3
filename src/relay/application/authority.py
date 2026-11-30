"""The Product Owner's authority, and the operator's statement of policy.

A model may sit between the person and Relay, and it runs commands. What it must not be
able to do is decide. So every command that decides asks for a passphrase, which the
person set and no model was told, and Relay keeps only a salted hash of it.

That is the whole of it, said plainly: a person who tells a model their passphrase has
given their authority away, and nothing here can tell.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb

from relay.persistence.database import Connection, Pool

# scrypt's cost: about a tenth of a second to check a guess, on purpose.
_N, _R, _P, _LENGTH = 2**15, 8, 1, 32
SHORTEST = 8


class Refused(Exception):
    """The passphrase was wrong, or missing, or cannot be what was asked."""


def _hash(passphrase: str, salt: bytes, n: int = _N, r: int = _R, p: int = _P) -> bytes:
    return hashlib.scrypt(
        passphrase.encode(), salt=salt, n=n, r=r, p=p, dklen=_LENGTH, maxmem=2**27
    )


def hashed(passphrase: str) -> str:
    """What is kept of a passphrase: how it was hashed, the salt, and the hash."""
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${_hash(passphrase, salt).hex()}"


def matches(passphrase: str, kept: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = kept.split("$")
        if scheme != "scrypt":
            return False
        found = _hash(passphrase, bytes.fromhex(salt), int(n), int(r), int(p))
        return hmac.compare_digest(found, bytes.fromhex(expected))
    except ValueError:
        return False


async def is_set(pool: Pool) -> bool:
    async with pool.connection() as connection:
        row = await (await connection.execute("SELECT passphrase FROM installation")).fetchone()
    return row is not None and row["passphrase"] is not None


async def require(pool: Pool, passphrase: str) -> int:
    """Refuse unless this is the Product Owner's passphrase. Says which passphrase it is:
    a decision confirmed by it is held to that where it is decided."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute("SELECT passphrase, passphrase_revision FROM installation")
        ).fetchone()
    if row is None or row["passphrase"] is None:
        raise Refused("no passphrase has been set: run `relay init`")
    if not matches(passphrase, row["passphrase"]):
        raise Refused("that is not the passphrase")
    return int(row["passphrase_revision"])


async def set_first(pool: Pool, passphrase: str) -> bool:
    """Set the passphrase if none is set. False, and nothing changed, if one is: a second
    enrolment finds the installation and leaves it alone."""
    require_usable(passphrase)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "UPDATE installation SET passphrase = %s, passphrase_revision = "
            "passphrase_revision + 1 WHERE passphrase IS NULL",
            (hashed(passphrase),),
        )
    return cursor.rowcount == 1


async def change(pool: Pool, current: str, new: str, request_id: str | None = None) -> str:
    """Change the passphrase, by whoever knows the one it is now. Says "changed", or, for
    a request that did this already, "changed, as on record": the reply to a request may
    be lost, and asked again with the old passphrase it must not look like a refusal."""
    require_usable(new)
    async with pool.connection() as connection, connection.transaction():
        row = await _locked_installation(connection)
        done = await _receipt(connection, request_id, "passphrase", "")
        if done is not None:
            return "changed, as on record"
        _require_matches(current, row["passphrase"])
        await connection.execute(
            "UPDATE installation SET passphrase = %s, passphrase_revision = "
            "passphrase_revision + 1",
            (hashed(new),),
        )
        await _keep_receipt(connection, row, request_id, "passphrase", "", {"changed": True})
    return "changed"


async def take_handle(pool: Pool, request_id: str, action: str, asked: str) -> bool:
    """Take a handle for one action asking one thing, or find that it is taken for just
    that. Refused if it is taken for anything else. True if this call is the one that
    took it. Done before a command acts or asks anybody anything, in the database: two
    commands given one handle, from two machines, cannot both go on."""
    async with pool.connection() as connection, connection.transaction():
        taken = await (
            await connection.execute(
                "INSERT INTO request_handles (request_id, action, asked) VALUES (%s, %s, %s) "
                "ON CONFLICT (request_id) DO NOTHING RETURNING 1",
                (request_id, action, _digest(asked)),
            )
        ).fetchone()
        if taken is not None:
            return True
        held = await (
            await connection.execute(
                "SELECT action, asked FROM request_handles WHERE request_id = %s", (request_id,)
            )
        ).fetchone()
    assert held is not None
    if _legacy_host_policy(action, asked) == (held["action"], held["asked"]):
        return False  # a host's statement, as the build before took its handle
    if held["action"] != action or held["asked"] != _digest(asked):
        raise Refused(
            f"request {request_id} is a request for something else"
            + (f" (`relay {held['action']}`)" if held["action"] != action else "")
            + ": a request's identity is used again only to ask for the same thing. "
            "Nothing is done"
        )
    return False


async def receipt_of(pool: Pool, request_id: str) -> dict[str, Any] | None:
    """What a request did, if it did anything: asked before a passphrase is asked for."""
    async with pool.connection() as connection:
        row = await (
            await connection.execute(
                "SELECT action, outcome FROM installation_receipts WHERE request_id = %s",
                (request_id,),
            )
        ).fetchone()
    return {"action": row["action"], **row["outcome"]} if row else None


async def _locked_installation(connection: Connection) -> dict[str, Any]:
    row = await (
        await connection.execute(
            "SELECT installation_id, passphrase, policy FROM installation FOR UPDATE"
        )
    ).fetchone()
    assert row is not None
    return row


def _require_matches(passphrase: str, kept: str | None) -> None:
    if kept is None:
        raise Refused("no passphrase has been set: run `relay init`")
    if not matches(passphrase, kept):
        raise Refused("that is not the passphrase")


def _digest(asked: str) -> str:
    return hashlib.sha256(asked.encode()).hexdigest()


async def _receipt(
    connection: Connection, request_id: str | None, action: str, asked: str
) -> dict[str, Any] | None:
    if request_id is None:
        return None
    row = await (
        await connection.execute(
            "SELECT action, asked, outcome FROM installation_receipts WHERE request_id = %s",
            (request_id,),
        )
    ).fetchone()
    if row is None:
        return None
    if _legacy_host_policy(action, asked) == (row["action"], row["asked"]):
        return dict(row["outcome"])  # a host's statement, as the build before kept it
    if (
        row["action"] != action
        or row["asked"] != _digest(asked)
        # The build before kept a host's statement S as the installation's "H: S": what it
        # stated was S, and an installation request for "H: S" is not that (S4-S3A-3.2).
        or (action == "policy" and row["outcome"].get("statement") != asked)
    ):
        raise Refused(
            f"request {request_id} was for something else: a request's identity is used "
            "again only to ask for the same thing"
        )
    return dict(row["outcome"])


def _legacy_host_policy(action: str, asked: str) -> tuple[str, str] | None:
    """How the build before step 3a's second review kept a request for one host's
    statement: as the installation's action, asking "host: statement"."""
    if action != "host-policy":
        return None
    host, statement = json.loads(asked)
    return "policy", _digest(f"{host}: {statement}")


async def _keep_receipt(
    connection: Connection,
    installation: Mapping[str, Any],
    request_id: str | None,
    action: str,
    asked: str,
    outcome: Mapping[str, Any],
) -> None:
    if request_id is None:
        return
    await connection.execute(
        "INSERT INTO installation_receipts (request_id, installation, action, asked, outcome) "
        "VALUES (%s, %s, %s, %s, %s)",
        (request_id, installation["installation_id"], action, _digest(asked), Jsonb(dict(outcome))),
    )


def require_usable(passphrase: str) -> None:
    if len(passphrase) < SHORTEST:
        raise Refused(f"a passphrase has at least {SHORTEST} characters")


@dataclass(frozen=True)
class Policy:
    """What the operator has stated of the policy this host is given from elsewhere
    (D-10): which statement it is, who made it and when."""

    statement: str
    revision: int
    # Empty, and None: a statement put on record before who made it and when were kept.
    stated_by: str
    stated_at: datetime | None


async def state_policy(
    pool: Pool,
    passphrase: str,
    statement: str,
    stated_by: str,
    request_id: str | None = None,
    host: str | None = None,
) -> Policy:
    """Put the operator's statement on record as a new revision. It is a launch
    condition, so it is the Product Owner's to make: the passphrase is asked for, and
    checked in the transaction that writes, under the installation's lock: a passphrase
    changed a moment ago authorises nothing. A call being admitted under the statement
    as it was holds this until it is on record. A request that did this already is
    answered with the revision it made, and makes no other."""
    statement = statement.strip()
    if not statement:
        raise Refused("a statement of policy says something")
    # A statement for one counterpart host, by its identity, is that host's alone: one
    # made for another host or for the installation says nothing of it (S4-1.7).
    # A request for one host's statement is another action, of that host and statement
    # both: never answered by an installation statement's receipt (S4-S3A-2.4).
    action, asked = ("policy", statement) if host is None else policy_of_host(host, statement)
    async with pool.connection() as connection, connection.transaction():
        installation = await _locked_installation(connection)
        done = await _receipt(connection, request_id, action, asked)
        if done is not None:
            return _policy(done)
        _require_matches(passphrase, installation["passphrase"])
        if host is not None:
            row = await (
                await connection.execute(
                    "UPDATE installation SET policy = coalesce(policy, '{}'::jsonb) || "
                    "jsonb_build_object('hosts', coalesce(policy->'hosts', '{}'::jsonb) || "
                    "jsonb_build_object(%s::text, jsonb_build_object('statement', %s::text, "
                    "'stated_by', %s::text, 'stated_at', now(), 'revision', "
                    "coalesce((policy->'hosts'->%s->>'revision')::int, 0) + 1))) "
                    "RETURNING policy->'hosts'->%s AS policy",
                    (host, statement, stated_by, host, host),
                )
            ).fetchone()
            assert row is not None
            await _keep_receipt(connection, installation, request_id, action, asked, row["policy"])
            return _policy(row["policy"])
        row = await (
            await connection.execute(
                "UPDATE installation SET policy = jsonb_build_object("
                "'statement', %s::text, 'stated_by', %s::text, 'stated_at', now(), "
                "'revision', coalesce((policy->>'revision')::int, 0) + 1, "
                "'earlier', coalesce(policy->'earlier', '[]'::jsonb) || CASE WHEN policy ? "
                "'statement' THEN jsonb_build_array(policy - 'earlier' - 'hosts') "
                "ELSE '[]'::jsonb END) "
                # Each counterpart host's statement is its own, and stays (S4-S3A-2.3).
                "|| CASE WHEN policy ? 'hosts' THEN jsonb_build_object('hosts', policy->'hosts') "
                "ELSE '{}'::jsonb END "
                "RETURNING policy - 'earlier' - 'hosts' AS policy",
                (statement, stated_by),
            )
        ).fetchone()
        assert row is not None
        await _keep_receipt(
            connection, installation, request_id, "policy", statement, row["policy"]
        )
    return _policy(row["policy"])


# The counterpart's providers Relay can serve: a review set to another would have no
# worker, no suite and no pass (S4-S3B-1.7).
COUNTERPART_PROVIDERS = ("codex",)
# The most a whole number of a review's may be: what PostgreSQL's integer holds.
MOST = 2**31 - 1


def counterpart_setting_problem(said: Mapping[str, Any]) -> str | None:
    """Why this is not a setting of the counterpart Relay can carry out, or None."""
    from relay.application.exchanges import EFFORTS

    known = {"policy", "provider", "model", "effort", "calls", "rounds", "patience_seconds"}
    if not set(said) <= known:
        return f"the counterpart's setting has no {sorted(set(said) - known)}"
    if said.get("policy", "disabled") not in ("required", "best_effort", "disabled"):
        return "the policy is required, best_effort or disabled"
    if said.get("provider", "codex") not in COUNTERPART_PROVIDERS:
        return f"the counterpart's provider is one of {', '.join(COUNTERPART_PROVIDERS)}"
    if said.get("effort", "xhigh") not in EFFORTS:
        return f"the effort is one of {', '.join(EFFORTS)}"
    for name, least in (("calls", 0), ("rounds", 1), ("patience_seconds", 0)):
        value = said.get(name, least)
        # What a review stores it in holds no more (S4-S3B-2.12).
        if not isinstance(value, int) or isinstance(value, bool) or not least <= value <= MOST:
            return f"{name} is a whole number from {least} to {MOST}"
    if "model" in said and not str(said["model"]).strip():
        return "a model is named"
    return None


async def set_counterpart(
    pool: Pool, passphrase: str, said: Mapping[str, Any], request_id: str | None = None
) -> dict[str, Any]:
    """The Product Owner's policy for the counterpart's review of roadmaps, merged into
    what it was: whether it is required, by which provider and model, with how many rounds
    and calls. It is the Product Owner's, so the passphrase is asked for. Reviews already
    under way keep what they started with; it is what later reviews start with."""
    if (problem := counterpart_setting_problem(said)) is not None:
        raise Refused(problem)
    asked = json.dumps(dict(said), sort_keys=True)
    async with pool.connection() as connection, connection.transaction():
        installation = await _locked_installation(connection)
        done = await _receipt(connection, request_id, "counterpart", asked)
        if done is not None:
            return done
        _require_matches(passphrase, installation["passphrase"])
        row = await (
            await connection.execute(
                "UPDATE installation SET settings = settings || jsonb_build_object('counterpart', "
                "coalesce(settings->'counterpart', '{}'::jsonb) || jsonb_build_object('roadmap', "
                "coalesce(settings->'counterpart'->'roadmap', '{}'::jsonb) || %s)) "
                "RETURNING settings->'counterpart'->'roadmap' AS roadmap",
                (Jsonb(dict(said)),),
            )
        ).fetchone()
        assert row is not None
        await _keep_receipt(
            connection, installation, request_id, "counterpart", asked, row["roadmap"]
        )
    return dict(row["roadmap"])


def policy_of_host(host: str, statement: str) -> tuple[str, str]:
    """What a request for one host's statement is, for its receipt: its own action, and
    the host and the statement, each whole."""
    return "host-policy", json.dumps([host, statement])


async def policy_of(pool: Pool, host: str | None = None) -> Policy | None:
    async with pool.connection() as connection:
        row = await (await connection.execute("SELECT policy FROM installation")).fetchone()
    said = row["policy"] if row else None
    if host is not None:
        said = (said or {}).get("hosts", {}).get(host)
    return _policy(said) if said and said.get("statement") else None


def _policy(said: dict[str, Any]) -> Policy:
    return Policy(
        statement=str(said["statement"]),
        revision=int(said.get("revision", 0)),
        stated_by=str(said.get("stated_by", "")),
        stated_at=datetime.fromisoformat(str(said["stated_at"])) if said.get("stated_at") else None,
    )


__all__ = [
    "SHORTEST",
    "Policy",
    "Refused",
    "change",
    "hashed",
    "is_set",
    "matches",
    "policy_of",
    "policy_of_host",
    "receipt_of",
    "require",
    "require_usable",
    "set_counterpart",
    "set_first",
    "state_policy",
    "take_handle",
]
