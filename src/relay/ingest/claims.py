"""Claims about a snapshot, and what each cites (slice I-2). A proposal is a document: in
this slice a person or a script hands one in, and from the next an agent's reply is one.
It is judged whole, by one validator, and nothing is recorded as citing a location that
Relay has not itself read and found there.

What Relay checks is that the cited lines exist in that file with that content identity.
Whether they bear on the statement is not checked by anything here, and every view says
which of the two it is showing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import posixpath
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest import behaviours, git, inventory, projections, questions, reviews
from relay.ingest.runs import BoundaryRefused, Conflict, Refused, _lock
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event

SCHEMA = "relay.ingest.proposal/1"
CLAIMS = "claims.md"
# Bounds on a proposal, and on what judging one may read (I-2.3, I-2-R2.3).
LARGEST_PROPOSAL = 1024 * 1024
MOST_CLAIMS = 500
MOST_EVIDENCE = 20
LARGEST_FILE = 1024 * 1024
MOST_READ = 64 * 1024 * 1024
LONGEST = 2000

KINDS = (
    "structure", "behaviour", "dependency", "interface", "data", "build", "test", "risk",
    "convention", "other",
)  # fmt: skip
ASSERTABLE = ("supported", "inferred", "unknown")
# What a claim is a claim about, where it says: what the code does, or what a document
# says is meant. A claim that does not say has none, and none is given it (I-3-R2.7).
BASES = ("implemented", "documented_intent")
CONFIDENCE = ("low", "medium", "high")
RELATIONSHIPS = ("supports", "contradicts", "context")
RELATIONS = ("depends_on", "contradicts", "refines", "affects", "supersedes")
# Refusal of a claim spreads to what rests on it, along these and no others.
RESTS_ON = ("depends_on", "refines")

EXAMPLE = """{"schema": "relay.ingest.proposal/1",
 "run": "<run>", "commit": "<the run's commit>",
 "claims": [
  {"key": "c1", "kind": "structure", "statement": "VAT is computed in billing/vat.py.",
   "scope": "billing", "status": "supported", "confidence": "medium",
   "confidence_rationale": "one function, read in full",
   "evidence": [{"path": "billing/vat.py", "lines": [1, 2], "content": "git:<blob>",
                 "relationship": "supports", "rationale": "defines vat()"}]}]}"""


def _utc(at: datetime) -> str:
    """An instant as text, the same whatever time zone the session that read it is in:
    what is rendered from it has one digest (I-2-B1.7)."""
    return at.astimezone(UTC).isoformat()


def _can_store(value: Any) -> bool:
    """Whether every text in what an author wrote can be kept: PostgreSQL keeps neither
    a NUL nor a lone surrogate, and one such text must not lose a whole proposal
    (I-2-B2.3)."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return "\x00" not in value
    if isinstance(value, dict):
        return all(_can_store(key) and _can_store(each) for key, each in value.items())
    if isinstance(value, list):
        return all(_can_store(each) for each in value)
    return True


def _storable(text: str) -> str:
    """A reason as it can be kept, whatever of an author's text it quotes."""
    return text.replace("\x00", "\\0").encode("utf-8", "backslashreplace").decode("utf-8")


def _plain(text: str) -> str:
    """Text an author wrote, on one line and with nothing a terminal or a page would obey."""
    return " ".join("".join(each if each.isprintable() else " " for each in text).split())


@dataclass
class Decision:
    key: str
    position: int
    said: dict[str, Any]
    # Each: (evidence as given, the inventory row it is of).
    evidence: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)
    refused: tuple[str, str] | None = None
    dropped: list[str] = field(default_factory=list)
    # The relations that are well formed, and whose target can be one: the only ones
    # the graph is made of (I-2-B1.1).
    relations: list[dict[str, Any]] = field(default_factory=list)
    scope: str = "."

    def refuse(self, failed: str, reason: str) -> None:
        if self.refused is None:
            self.refused = (failed, _storable(reason))


def parse(data: bytes) -> dict[str, Any]:
    """A proposal, as far as its shape goes. Anything else is refused before any write."""
    if len(data) > LARGEST_PROPOSAL:
        raise Refused(f"a proposal is at most {LARGEST_PROPOSAL} bytes, and this is {len(data)}")
    try:
        said = json.loads(data)
    except ValueError, UnicodeDecodeError:
        raise Refused("the file is not JSON") from None
    if not isinstance(said, dict) or said.get("schema") not in (SCHEMA, behaviours.SCHEMA):
        raise Refused(
            f'the file is not a proposal: its "schema" is not "{SCHEMA}" or "{behaviours.SCHEMA}"'
        )
    if said["schema"] == behaviours.SCHEMA:
        # Only this schema carries behaviours. A `/1` document with a `behaviours` member
        # is judged as it always was: the member is not read (I-4.6).
        try:
            behaviours.check_shape(said, _can_store)
        except behaviours.Whole as whole:
            raise Refused(str(whole)) from None
    if not isinstance(said.get("run"), str) or not isinstance(said.get("commit"), str):
        raise Refused('a proposal names its "run" and that run\'s "commit"')
    claims = said.get("claims")
    if not isinstance(claims, list) or not all(isinstance(each, dict) for each in claims):
        raise Refused('a proposal has "claims", a list')
    if len(claims) > MOST_CLAIMS:
        raise Refused(f"a proposal has at most {MOST_CLAIMS} claims, and this has {len(claims)}")
    keys = [each.get("key") for each in claims]
    if not all(isinstance(each, str) and each and len(each) <= 100 for each in keys):
        raise Refused('every claim has a "key", a short text')
    if not _can_store(keys):
        raise Refused("a key holds a character that cannot be stored")
    if len(set(keys)) != len(keys):
        twice = sorted({each for each in keys if keys.count(each) > 1})
        raise Refused(f"a key is used once in a proposal, and these are not: {', '.join(twice)}")
    for claim in claims:
        evidence = claim.get("evidence", [])
        if not isinstance(evidence, list) or len(evidence) > MOST_EVIDENCE:
            raise Refused(f'claim {claim["key"]}: "evidence" is a list of at most {MOST_EVIDENCE}')
        if not isinstance(claim.get("relations", []), list):
            raise Refused(f'claim {claim["key"]}: "relations" is a list')
    return said


def lines_of(data: bytes) -> int:
    """How many lines: a newline ends one, and a last line without one is a line. An
    empty file has none."""
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def _identity(version: str, data: bytes, like: str) -> str:
    """The identity of content as the inventory writes it: Git's own of a blob, or a
    SHA-256 of a working file's bytes."""
    if version == inventory.WORKING:
        return "sha256:" + hashlib.sha256(data).hexdigest()
    made = hashlib.sha1 if len(like) == len("git:") + 40 else hashlib.sha256
    return "git:" + made(b"blob %d\0" % len(data) + data).hexdigest()


def _why_no_row(run: dict[str, Any], path: str) -> str:
    if path == inventory.OURS or path.startswith(inventory.OURS + "/"):
        return "Relay's own directory is never inventoried"
    gaps = run["gaps"]
    if not gaps:
        return "no inventory evidence for this path"
    listed = "; ".join(f"{each['directory']}: {each['reason']}" for each in gaps[:3])
    return f"no inventory evidence for this path. The run did not list everything: {listed}" + (
        f"; and {len(gaps) - 3} more" if len(gaps) > 3 else ""
    )


def _eligible(
    run: dict[str, Any], rows: dict[str, dict[str, Any]], given: Any
) -> tuple[dict[str, Any] | None, str | None]:
    """The row a piece of evidence is of, or why the run cannot supply it. The first
    reason that applies, in the order the design gives (I-2-R2.1)."""
    if not isinstance(given, dict) or not isinstance(given.get("path"), str):
        return None, 'evidence names a "path"'
    path = given["path"]
    if given.get("relationship") not in RELATIONSHIPS:
        return None, f'{path}: "relationship" is one of {", ".join(RELATIONSHIPS)}'
    if not isinstance(given.get("rationale", ""), str) or len(given.get("rationale", "")) > LONGEST:
        return None, f'{path}: "rationale" is text of at most {LONGEST} characters'
    if not inventory._selects(tuple(run["configuration"]["scopes"]), path):
        return None, f"{path}: outside the run's scope"
    row = rows.get(path)
    if row is None:
        return None, f"{path}: {_why_no_row(run, path)}"
    # Too large for Relay to recompute its identity: not citable in any form. A sensitive
    # file or a link of any size is refused below, for what it is.
    if (row["reason"] or "").startswith("larger than") or (
        row["state"] == inventory.CLASSIFIED and (row["size"] or 0) > LARGEST_FILE
    ):
        return (
            None,
            f"{path}: content could not be checked within the limit of {LARGEST_FILE} bytes",
        )
    binary = row["state"] == inventory.METADATA and row["kind"] == "binary"
    if row["state"] != inventory.CLASSIFIED and not binary:
        return None, f"{path}: {row['state']} in this run ({row['reason']}), and cannot be cited"
    if given.get("content") != row["content"]:
        return None, (
            f"{path}: the content identity given is not this run's for that path, which is "
            f"{row['content']}"
        )
    lines = given.get("lines")
    if lines is not None:
        whole = (
            isinstance(lines, list) and len(lines) == 2
            and all(isinstance(each, int) and not isinstance(each, bool) for each in lines)
        )  # fmt: skip
        if not whole or not 1 <= lines[0] <= lines[1]:
            return (
                None,
                f'{path}: "lines" is [first, last], counted from 1, first no later than last',
            )
        if binary:
            return None, f"{path}: a binary file is cited whole, with no lines"
    return row, None


async def _content(connection: Connection, run: dict[str, Any], row: dict[str, Any]) -> bytes | str:
    """The bytes a row's content identity is of, read by Relay: from the repository's
    objects for a committed version, from its own kept bytes for a working one. Or why
    they cannot be had."""
    if row["version"] == inventory.WORKING:
        kept = await (
            await connection.execute(
                "SELECT k.bytes FROM ingest_kept_of o JOIN ingest_kept k USING (digest) "
                "WHERE o.run_id = %s AND o.path = %s",
                (run["run_id"], row["path"]),
            )
        ).fetchone()
        if kept is None:
            return "the bytes this run kept were removed, and cannot be checked"
        data = bytes(kept["bytes"])
    else:
        oid = row["content"].removeprefix("git:")
        try:
            data = await asyncio.to_thread(git.blob, Path(run["root"]), oid, LARGEST_FILE + 1)
        except git.GitFailed:
            return "its content is not in the repository's store, and could not be checked"
    if _identity(row["version"], data, row["content"]) != row["content"]:
        return "what was read is not the content the inventory recorded, and was not used"
    return data


def _judge_claim(
    decision: Decision, run: dict[str, Any], known: set[str], asked: tuple[str, ...] = ()
) -> None:
    """The checks of a claim that need nothing read."""
    said, scopes = decision.said, tuple(run["configuration"]["scopes"])
    if not _can_store(said):
        return decision.refuse(
            "text", "it holds a character that cannot be stored: a NUL, or half of a pair"
        )
    statement = said.get("statement")
    if said.get("kind") not in KINDS:
        return decision.refuse("kind", f'"kind" is one of {", ".join(KINDS)}')
    if not isinstance(statement, str) or not statement.strip() or len(statement) > LONGEST:
        return decision.refuse("statement", f'"statement" is text of at most {LONGEST} characters')
    if said.get("basis") is not None and said["basis"] not in BASES:
        return decision.refuse("basis", f'"basis", where given, is one of {", ".join(BASES)}')
    status = said.get("status")
    if status == "verified":
        return decision.refuse(
            "status",
            "`verified` is not accepted from a proposal: it is for what Relay observed by "
            "running something, which this slice does not do",
        )
    if status in ("disputed", "contradicted"):
        return decision.refuse("status", f"`{status}` is derived by Relay, and is not asserted")
    if status not in ASSERTABLE:
        return decision.refuse("status", f'"status" is one of {", ".join(ASSERTABLE)}')
    rationale = said.get("confidence_rationale")
    if (
        said.get("confidence") not in CONFIDENCE
        or not isinstance(rationale, str)
        or not rationale.strip()
    ):
        return decision.refuse(
            "confidence",
            f'"confidence" is one of {", ".join(CONFIDENCE)}, with a "confidence_rationale"',
        )
    scope = said.get("scope")
    if not isinstance(scope, str) or not scope or scope.startswith("/") or ".." in scope.split("/"):
        return decision.refuse("scope", '"scope" is a path of the checkout, or "."')
    # One spelling of a scope: the coverage rule is asked of it, and it is what is
    # stored (I-2-B1.4).
    scope = decision.scope = posixpath.normpath(scope)
    if scope == ".":
        if scopes or run["gaps"]:
            covered = ", ".join(scopes) or "the checkout, with parts not listed"
            return decision.refuse(
                "scope",
                f'this run does not cover the whole checkout ({covered}), so no claim of scope "." is taken from it',
            )
    elif scopes and not inventory._selects(scopes, scope):
        return decision.refuse(
            "scope", f"the scope {scope} is outside the run's ({', '.join(scopes)})"
        )
    if asked and scope != "." and not inventory._selects(asked, scope):
        return decision.refuse(
            "scope", f"the scope {scope} is outside what this call was asked ({', '.join(asked)})"
        )
    if asked and scope == ".":
        return decision.refuse(
            "scope", f"this call was asked about {', '.join(asked)}, and not the whole checkout"
        )
    relations = []
    for relation in said.get("relations", []):
        if not isinstance(relation, dict) or relation.get("type") not in RELATIONS:
            return decision.refuse(
                "relations", f'a relation has a "type", one of {", ".join(RELATIONS)}'
            )
        by_key, by_claim = relation.get("key"), relation.get("claim")
        if (by_key is None) == (by_claim is None) or not isinstance(by_key or by_claim, str):
            return decision.refuse(
                "relations",
                'a relation names its target by "key", of this proposal, or by "claim", of '
                "this run: one of them",
            )
        if by_key == decision.key:
            return decision.refuse("relations", "a claim is not related to itself")
        if by_claim is not None:
            # An identity is one however it is spelled; a key is as it is written
            # (I-2-B2.4).
            try:
                by_claim = str(uuid.UUID(by_claim))
                relation = {**relation, "claim": by_claim}
            except ValueError:
                pass
        if by_claim is not None and by_claim not in known:
            # The same rule for a target named either way: what rests on a claim that is
            # not there is refused, and any other relation to it is dropped (I-2-B1.2).
            if relation["type"] in RESTS_ON:
                return decision.refuse(
                    "relations", f"it rests on claim {by_claim}, and there is none in this run"
                )
            decision.dropped.append(f"{relation['type']} {by_claim}: no such claim in this run")
            continue
        relations.append(relation)
    decision.relations = relations
    return None


def _settle_graph(decisions: dict[str, Decision]) -> None:
    """What the relations between a proposal's claims decide, whatever order the claims
    came in: each decision, and each reason, is a function of the set of claims
    (I-2.5, I-2-R2.7, I-2-B1.3)."""

    def rests_on(decision: Decision) -> list[str]:
        return sorted(
            each["key"]
            for each in decision.relations
            if each["type"] in RESTS_ON and each.get("key") is not None
        )

    for decision in decisions.values():
        missing = [each for each in rests_on(decision) if each not in decisions]
        if decision.refused is None and missing:
            decision.refuse("relations", f"it rests on {missing[0]}, which is not in this proposal")
    # A claim that rests on itself, by any path: every claim of such a cycle.
    for key, decision in decisions.items():
        seen, ahead = set(), [each for each in rests_on(decision) if each in decisions]
        while ahead:
            at = ahead.pop()
            if at == key:
                decision.refuse(
                    "relations", "it rests on itself, through the claims it depends on or refines"
                )
                break
            if at not in seen:
                seen.add(at)
                ahead += [each for each in rests_on(decisions[at]) if each in decisions]
    # Refusal spreads to what rests on a refused claim. First which claims, to a fixed
    # point; then why, from the settled set, naming the first such claim by key.
    refused = {key for key, each in decisions.items() if each.refused is not None}
    spreading = True
    while spreading:
        spreading = False
        for key, decision in decisions.items():
            if key not in refused and any(each in refused for each in rests_on(decision)):
                refused.add(key)
                spreading = True
    for key in sorted(refused):
        decision = decisions[key]
        if decision.refused is None:
            first = next(each for each in rests_on(decision) if each in refused)
            decision.refuse("relations", f"it rests on {first}, which was refused")
    # Any other relation to a claim that is not recorded is dropped, and the claim kept.
    for decision in decisions.values():
        if decision.refused is not None:
            continue
        for relation in decision.relations:
            target = relation.get("key")
            if target is None or relation["type"] in RESTS_ON:
                continue
            if target not in decisions:
                decision.dropped.append(f"{relation['type']} {target}: not in this proposal")
            elif decisions[target].refused is not None:
                decision.dropped.append(f"{relation['type']} {target}: that claim was refused")


async def _bound(
    pool: Pool, said: dict[str, Any], named_run: str | None, project: str
) -> dict[str, Any]:
    """The run a proposal is for, if the document, the command and the project agree.
    Refused before any write otherwise (I-2.1, I-2-R2.6)."""
    from relay.ingest import runs

    def canonical(written: str) -> str:
        # A run is one however its identity is spelled (I-2-B3.5).
        try:
            return str(uuid.UUID(written))
        except ValueError:
            return written

    if named_run is not None and canonical(named_run) != canonical(said["run"]):
        raise Refused(f"--run names {named_run}, and the proposal names {said['run']}")
    found = await runs.read(pool, said["run"])
    if found is None:
        raise Conflict(f"the proposal is for run {said['run']}, and there is no such run")
    if found["project_id"] != project:
        raise Conflict(
            f"the proposal is for run {said['run']}, which is of another project than this "
            f"command is about ({project})"
        )
    if found["commit_hash"] != said["commit"]:
        raise Conflict(
            f"the proposal says commit {said['commit']}, and run {said['run']} is of "
            f"{found['commit_hash']}: nothing was judged"
        )
    return found


async def propose(
    pool: Pool, data: bytes, *, project: str, by: str, run: str | None = None
) -> dict[str, Any]:
    """Judge a proposal and record what it decides: its receipt. The same bytes for the
    same run again are answered with the receipt they had, and nothing is judged or
    announced twice (I-2.7)."""
    said = parse(data)
    found = await _bound(pool, said, run, project)
    # The run as it is stored, whatever spelling the document used.
    said = {**said, "run": str(found["run_id"])}
    async with pool.connection() as connection, connection.transaction():
        return await record_in(connection, found, said, hashlib.sha256(data).hexdigest(), by)


async def record_in(
    connection: Connection,
    found: dict[str, Any],
    said: dict[str, Any],
    digest: str,
    by: str,
    *,
    origin: uuid.UUID | None = None,
    shown: set[str] | None = None,
    asked: tuple[str, ...] = (),
    already_refused: Mapping[str, tuple[str, str]] | None = None,
    behaviours_already_refused: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Judge a parsed proposal for a bound run and record what it decides, on the
    caller's connection and in the caller's transaction: so that an ingestion call's
    reply becomes its proposal and the call becomes `applied` together (I-3-R2.3).

    For a call's proposal: `origin` is the call, and replay is by it, whatever the
    bytes; `shown` is the paths that call was given, and a citation of any other is
    refused before the graph is settled; `asked` is the scope that call was asked for,
    and a claim outside it is refused (I-3.7)."""
    if found.get("refresh_state") == "pinned":
        raise Refused(
            f"refresh run {found['run_id']} has not finished carrying: "
            f"`relay ingest refresh --resume {found['run_id']}` first"
        )
    rows = {each["path"]: each for each in found["rows"]}
    decisions = {
        claim["key"]: Decision(claim["key"], position, claim)
        for position, claim in enumerate(said["claims"])
    }
    # What it would read is asked before anything is judged, so that the order of the
    # claims decides nothing (I-2-R2.3).
    for key, (failed, why_refused) in (already_refused or {}).items():
        # Decided before the proposal was made: a claim that could not be kept as it
        # was said. Refused here, and its siblings judged on their own (I-3-B1.6).
        if key in decisions:
            decisions[key].refuse(failed, why_refused)
    cited: dict[str, dict[str, Any]] = {}
    for decision in decisions.values():
        for cited_as in decision.said.get("evidence", []):
            named = cited_as.get("path") if isinstance(cited_as, dict) else None
            if shown is not None and isinstance(named, str) and named not in shown:
                # Not something this call was shown: a claim about what was not seen is
                # not this call's to make. Said before anything else is said of the
                # path, so that a reply learns nothing of a file it was not given
                # (I-3.7).
                decision.refuse("evidence", f"{_storable(named)}: not given to this call")
                continue
            row, why = _eligible(found, rows, cited_as)
            if row is None:
                decision.refuse("evidence", why or "")
            else:
                decision.evidence.append((cited_as, row))
                cited[row["path"]] = row
    would_read = sum(each["size"] or 0 for each in cited.values())
    if would_read > MOST_READ:
        raise Refused(
            f"judging this proposal would read {would_read} bytes of {len(cited)} files, and "
            f"at most {MOST_READ} are read for one: hand it in as smaller proposals"
        )
    await _lock(connection, found["project_id"])
    # The lock `forget` takes: a proposal is judged wholly before it or wholly after.
    now = await (
        await connection.execute(
            "SELECT forgotten_at, claims_revision, clock_timestamp() AS at FROM ingestion_runs "
            "WHERE run_id = %s FOR UPDATE",
            (found["run_id"],),
        )
    ).fetchone()
    assert now is not None
    before = await (
        await connection.execute(
            "SELECT receipt FROM ingest_proposals WHERE origin_call = %s"
            if origin is not None
            else "SELECT receipt FROM ingest_proposals WHERE run_id = %s AND digest = %s "
            "AND origin_call IS NULL",
            (origin,) if origin is not None else (found["run_id"], digest),
        )
    ).fetchone()
    if before is not None:
        return {**before["receipt"], "replayed": True}
    existing = await (
        await connection.execute(
            "SELECT claim_id FROM ingest_claims WHERE run_id = %s", (found["run_id"],)
        )
    ).fetchall()
    known = {str(each["claim_id"]) for each in existing}
    contents: dict[str, bytes | str] = {}
    for path in sorted(cited):
        contents[path] = await _content(connection, found, cited[path])
    for decision in decisions.values():
        _judge_claim(decision, found, known, asked)
        for given, row in decision.evidence:
            had = contents[row["path"]]
            if isinstance(had, str):
                decision.refuse("evidence", f"{row['path']}: {had}")
                continue
            lines = given.get("lines")
            if lines is not None and lines[1] > lines_of(had):
                decision.refuse(
                    "evidence",
                    f"{row['path']}: lines {lines[0]} to {lines[1]} were cited, and the file "
                    f"has {lines_of(had)}",
                )
        supports = [given for given, _ in decision.evidence if given["relationship"] == "supports"]
        if decision.said.get("status") == "supported" and not supports:
            decision.refuse(
                "status", "`supported` needs at least one piece of evidence that supports"
            )
    _settle_graph(decisions)
    proposal = uuid.uuid7()
    revision = now["claims_revision"] + 1
    recorded = {key: uuid.uuid7() for key, each in decisions.items() if each.refused is None}
    # Behaviours are judged after the claims they rest on, each on its own (I-4).
    with_behaviours = said["schema"] == behaviours.SCHEMA
    judged = (
        behaviours.judge(
            said, recorded, set(decisions), known,
            tuple(found["configuration"]["scopes"]), asked, _can_store,
            behaviours_already_refused, bool(found["gaps"]),
        )
        if with_behaviours
        else []
    )  # fmt: skip
    made = {each.key: uuid.uuid7() for each in judged if each.refused is None}
    receipt = {
        "schema": "relay.ingest.receipt/1",
        "proposal": str(proposal),
        "run": said["run"],
        "commit": found["commit_hash"],
        "handed_in_by": by,
        "judged_at": _utc(now["at"]),
        "claims_revision": revision,
        "recorded": [
            {
                "key": key,
                "claim": str(recorded[key]),
                "dropped_relations": decisions[key].dropped,
            }
            for key in sorted(recorded)
        ],
        "refused": [
            {"key": each.key, "check": each.refused[0], "reason": each.refused[1]}
            for each in sorted(decisions.values(), key=lambda each: each.key)
            if each.refused is not None
        ],
        "replayed": False,
    }
    if with_behaviours:
        receipt["behaviours"] = behaviours.receipt_of(judged, made)
    elif "behaviours" in said:
        # Said on a new receipt, and changing nothing of what a `/1` document is.
        receipt["behaviours_not_read"] = (
            f'a "{SCHEMA}" document carries no behaviours: hand them in as "{behaviours.SCHEMA}"'
        )
    await connection.execute(
        "INSERT INTO ingest_proposals (proposal_id, run_id, digest, handed_in_by, received_at, "
        "revision, receipt, origin_call) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (proposal, found["run_id"], digest, by, now["at"], revision, Jsonb(receipt), origin),
    )
    for decision in sorted(decisions.values(), key=lambda each: each.position):
        if decision.refused is not None:
            await connection.execute(
                "INSERT INTO ingest_claim_refusals (proposal_id, key, position, failed, reason) "
                "VALUES (%s, %s, %s, %s, %s)",
                (proposal, decision.key, decision.position, *decision.refused),
            )
            continue
        claim, told = recorded[decision.key], decision.said
        await connection.execute(
            "INSERT INTO ingest_claims (claim_id, run_id, proposal_id, position, key, kind, "
            "statement, scope, asserted_status, asserted_by, confidence, confidence_rationale, "
            "basis) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                claim, found["run_id"], proposal, decision.position, decision.key, told["kind"],
                told["statement"].strip(), decision.scope, told["status"], by, told["confidence"],
                told["confidence_rationale"].strip(),
                told.get("basis"),
            ),
        )  # fmt: skip
        for given, row in decision.evidence:
            first, last = given.get("lines") or (None, None)
            evidence = await (
                await connection.execute(
                    "INSERT INTO ingest_evidence (evidence_id, run_id, type, path, version, "
                    "first_line, last_line, content) VALUES (%s, %s, 'file', %s, "
                    "%s, %s, %s, %s) ON CONFLICT (run_id, path, version, first_line, "
                    # Current evidence only: history of an earlier snapshot is not this
                    # (I-8-B2.9).
                    "last_line, content) WHERE stale IS NULL DO UPDATE SET path = EXCLUDED.path "
                    "RETURNING evidence_id",
                    (uuid.uuid7(), found["run_id"], row["path"], row["version"], first, last,
                     row["content"]),
                )
            ).fetchone()  # fmt: skip
            assert evidence is not None
            await connection.execute(
                "INSERT INTO ingest_support (claim_id, evidence_id, relationship, rationale, "
                "checked_at) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    claim,
                    evidence["evidence_id"],
                    given["relationship"],
                    given.get("rationale", ""),
                    # When Relay read it for this claim: a location two proposals
                    # cite was read for each (I-2-B1.8).
                    now["at"],
                ),
            )
    for decision in decisions.values():
        if decision.refused is not None:
            continue
        for relation in decision.relations:
            target = relation.get("claim") or recorded.get(relation["key"])
            if target is None:
                continue  # dropped, and said so on the receipt
            await connection.execute(
                "INSERT INTO ingest_claim_relations (source_claim, target_claim, type) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (recorded[decision.key], target, relation["type"]),
            )
    if judged:
        await behaviours.record(connection, found["run_id"], proposal, judged, made)
    await _revise(connection, found["run_id"], revision, "proposal", proposal, now["at"])
    about = {"run": said["run"], "proposal": str(proposal), "claims_revision": revision}
    await append_event(
        connection, found["project_id"], "ingest.proposal_received", subject_id=said["run"],
        payload={**about, "digest": digest, "handed_in_by": by, "claims": len(decisions)},
    )  # fmt: skip
    if recorded:
        await append_event(
            connection, found["project_id"], "ingest.claims_recorded", subject_id=said["run"],
            payload={**about, "claims": sorted(str(each) for each in recorded.values())},
        )  # fmt: skip
    if judged:
        await append_event(
            connection, found["project_id"], "ingest.behaviours_judged", subject_id=said["run"],
            payload={**about, "recorded": sorted(str(each) for each in made.values()),
                     "refused": sorted(each.key for each in judged if each.refused is not None)},
        )  # fmt: skip
    if len(recorded) < len(decisions):
        await append_event(
            connection, found["project_id"], "ingest.claims_refused", subject_id=said["run"],
            payload={**about, "refused": receipt["refused"]},
        )  # fmt: skip
    return receipt


async def _revise(
    connection: Connection,
    run: uuid.UUID,
    revision: int,
    cause: str,
    proposal: uuid.UUID | None,
    at: Any,
) -> None:
    """Make a claims revision: its number, and the digest of its `claims.md`, in the
    transaction that changes what is shown and before any file is written (I-2-R3.2)."""
    await connection.execute(
        "UPDATE ingestion_runs SET claims_revision = %s WHERE run_id = %s", (revision, run)
    )
    await connection.execute(
        "INSERT INTO ingest_claim_revisions (run_id, revision, cause, proposal_id, digest, made_at) "
        "VALUES (%s, %s, %s, %s, '', %s)",
        (run, revision, cause, proposal, at),
    )
    text = render(await _read(connection, run))
    await connection.execute(
        "UPDATE ingest_claim_revisions SET digest = %s WHERE run_id = %s AND revision = %s",
        (projections.digest(text), run, revision),
    )


async def forgotten(connection: Connection, run: uuid.UUID) -> int | None:
    """A run's kept bytes were removed, in this transaction: if it has claims, what they
    show has changed, and that is a revision (I-2-R2.4). Its number, or None."""
    row = await (
        await connection.execute(
            "SELECT claims_revision, clock_timestamp() AS at FROM ingestion_runs WHERE run_id = %s",
            (run,),
        )
    ).fetchone()
    if row is None or row["claims_revision"] == 0:
        return None
    await _revise(connection, run, row["claims_revision"] + 1, "forget", None, row["at"])
    return int(row["claims_revision"]) + 1


async def _read(connection: Connection, run: uuid.UUID) -> dict[str, Any]:
    """Everything a run's claims show, as it stands in this transaction."""

    async def rows(query: str) -> list[dict[str, Any]]:
        return await (await connection.execute(query, (run,))).fetchall()

    about = await (
        await connection.execute(
            "SELECT run_id, project_id, commit_hash, claims_revision, forgotten_at, root "
            "FROM ingestion_runs WHERE run_id = %s",
            (run,),
        )
    ).fetchone()
    assert about is not None
    found: dict[str, Any] = dict(about)
    found["revisions"] = await rows(
        "SELECT revision, cause, digest, made_at FROM ingest_claim_revisions WHERE run_id = %s "
        "ORDER BY revision"
    )
    found["proposals"] = await rows(
        "SELECT proposal_id, digest, handed_in_by, received_at, revision, receipt "
        "FROM ingest_proposals WHERE run_id = %s ORDER BY revision"
    )
    found["claims"] = await rows(
        "SELECT c.*, p.revision AS proposal_revision FROM ingest_claims c "
        "JOIN ingest_proposals p USING (proposal_id) WHERE c.run_id = %s "
        "ORDER BY p.revision, c.position"
    )
    found["support"] = await rows(
        "SELECT s.claim_id, s.relationship, s.rationale, s.checked_at, e.*, "
        # What kind of file a citation is into, as the inventory classified it: what a
        # part of a behaviour is inferred from, or what a document says (I-4.2).
        # A stale citation is of the snapshot where it was last checked (I-8-R2.2).
        "(SELECT i.kind FROM ingest_inventory i WHERE i.run_id = coalesce(e.of_run, e.run_id) "
        "AND i.path = e.path) AS file_kind, "
        "(SELECT r.commit_hash FROM ingestion_runs r WHERE r.run_id = e.of_run) AS of_commit "
        "FROM ingest_support s "
        "JOIN ingest_evidence e USING (evidence_id) WHERE e.run_id = %s "
        'ORDER BY s.claim_id, e.path COLLATE "C", e.first_line NULLS FIRST, e.last_line, s.relationship'
    )
    # What reanalysis of a refresh resolved, and how: shown beside what it changed (I-8).
    found["resolutions"] = await rows(
        "SELECT resolution_id, call_id, kind, subject, subject_key, action, text, claims, state, "
        "before FROM ingest_resolutions WHERE run_id = %s ORDER BY recorded_at"
    )
    found["relations"] = await rows(
        "SELECT r.source_claim, r.target_claim, r.type FROM ingest_claim_relations r "
        "JOIN ingest_claims c ON c.claim_id = r.source_claim WHERE c.run_id = %s "
        "ORDER BY r.source_claim, r.type, r.target_claim"
    )
    found["refusals"] = await rows(
        "SELECT f.*, p.revision FROM ingest_claim_refusals f JOIN ingest_proposals p "
        "USING (proposal_id) WHERE p.run_id = %s ORDER BY p.revision, f.position"
    )
    found.update(await behaviours.read(connection, run))
    found.update(await questions.read(connection, run))
    found.update(await reviews.read(connection, run))
    from relay.ingest import challenges

    # The Product Owner's challenges of each claim's lineage (I-9, C-6).
    found["challenges"] = await challenges.of_run(connection, run)
    return found


def quoted(path: str) -> str:
    """A path between quotes, exactly: every space as it is, and anything that is not
    printable, or would end the quotes or a code span, written as its code. Two names
    are shown alike only if they are the same name, and what is shown is one line that
    needs nothing more done to it (I-2-B2.1, I-2-B3.3)."""
    return (
        '"'
        + "".join(
            each
            if each.isprintable() and each not in '"\\`'
            else f"\\u{ord(each):04x}"
            if ord(each) <= 0xFFFF
            else f"\\U{ord(each):08x}"
            for each in path
        )
        + '"'
    )


def citation(run: dict[str, Any], evidence: dict[str, Any]) -> str:
    """Which bytes Relay checked, in full (I-2.1). The path is quoted as JSON quotes it,
    and the lines stand outside the quotes: a file named `notes:1-2` cited whole and
    lines 1 to 2 of `notes` are told apart, and so is any character a name may hold
    (I-2-B2.1)."""
    where = quoted(evidence["path"]) + (
        ""
        if evidence["first_line"] is None
        else f":{evidence['first_line']}-{evidence['last_line']}"
    )
    if evidence["version"] == inventory.COMMIT:
        return f"{where} @ commit {run['commit_hash']}, blob {evidence['content'].removeprefix('git:')}"
    return (
        f"{where} @ run {run['run_id']}, working copy {evidence['content']}, "
        f"on commit {run['commit_hash']}"
    )


def shown(found: dict[str, Any]) -> list[dict[str, Any]]:
    """Each claim as it is shown: what was asserted and by whom; what Relay checked; and
    what Relay derives, which is only whether something recorded disputes it."""
    by_claim: dict[Any, list[dict[str, Any]]] = {}
    for each in found["support"]:
        by_claim.setdefault(each["claim_id"], []).append(each)
    keys = {each["claim_id"]: each["key"] for each in found["claims"]}
    from relay.ingest import challenges

    rejected = challenges.rejected(found)
    said = []
    for claim in found["claims"]:
        identity = claim["claim_id"]
        disputes = [
            f"evidence at {citation(found, each)}"
            for each in by_claim.get(identity, [])
            if each["relationship"] == "contradicts"
        ] + [
            f"claim {each['source_claim']} ({_plain(keys[each['source_claim']])})"
            for each in found["relations"]
            if each["target_claim"] == identity and each["type"] == "contradicts"
        ]
        said.append(
            {
                "claim": str(identity),
                "key": claim["key"],
                "proposal": str(claim["proposal_id"]),
                "kind": claim["kind"],
                "scope": claim["scope"],
                "statement": claim["statement"],
                "asserted_status": claim["asserted_status"],
                "asserted_by": claim["asserted_by"],
                "confidence": claim["confidence"],
                "confidence_rationale": claim["confidence_rationale"],
                "lifecycle": claim["lifecycle"],
                # Carried by a refresh: of which claim, and what is still outstanding on it.
                "carried_from": None
                if claim["carried_from"] is None
                else str(claim["carried_from"]),
                "impact": claim["impact"],
                # None where the claim did not say what it is a claim about.
                "basis": claim["basis"],
                "disputed": bool(disputes),
                # Rejected by the Product Owner, upholding a challenge: it earns nothing
                # (I-9, C-6, D-40).
                "rejected": str(identity) in rejected,
                "disputed_by": disputes,
                "citations": [
                    {
                        "citation": citation(
                            found
                            if each["stale"] is None
                            else {**found, "commit_hash": each["of_commit"]},
                            each,
                        ),
                        "file_kind": each["file_kind"],
                        # Stale: history of the snapshot where its bytes were last checked,
                        # and why it is not carried (I-8-R1.2).
                        "stale": each["stale"],
                        # The same, as it is stored: nothing has to be read out of text.
                        "path": each["path"],
                        "lines": None
                        if each["first_line"] is None
                        else [each["first_line"], each["last_line"]],
                        "version": each["version"],
                        "content": each["content"],
                        "run": str(each["of_run"] or found["run_id"]),
                        "commit": each["of_commit"] or found["commit_hash"],
                        "relationship": each["relationship"],
                        "rationale": each["rationale"],
                        "citations_checked_at": _utc(each["checked_at"]),
                        # What can be said now of the bytes that were checked then. Of a
                        # committed version Relay keeps nothing, and has not looked since.
                        "bytes": "in the repository when checked; not looked for since"
                        if each["version"] == inventory.COMMIT
                        else "kept by Relay"
                        if found["forgotten_at"] is None
                        else "no longer kept: cannot be checked again",
                    }
                    for each in by_claim.get(identity, [])
                ],
                "relations": [
                    {
                        "type": each["type"],
                        "claim": str(each["target_claim"]),
                        "proposed_only": each["type"] == "supersedes",
                    }
                    for each in found["relations"]
                    if each["source_claim"] == identity
                ],
                "supersession_proposed_by": [
                    str(each["source_claim"])
                    for each in found["relations"]
                    if each["target_claim"] == identity and each["type"] == "supersedes"
                ],
            }
        )
    return said


ABOUT = {
    "implemented": "what the code does",
    "documented_intent": "what a document says is intended",
    None: "not said: whether this is of the code, or of what a document intends",
}
ARCHITECTURE = ("structure", "dependency", "interface", "data")


def architecture(found: dict[str, Any], calls: list[dict[str, Any]]) -> dict[str, Any]:
    """The recorded architecture of a run, to be read and followed: its claims of the
    architecture kinds, by scope, with what each is a claim about kept apart; each with
    its citations, what disputes it, what it rests on, and which proposal and call it
    came from. And what the run, and each call, did not cover (I-3.8).

    Of a call it says what was supplied to it. A file that was supplied was available to
    the model. Nothing records that it was examined, and this does not say it was."""
    claims = [each for each in shown(found) if each["kind"] in ARCHITECTURE]
    origin = {
        str(each["proposal_id"]): each["receipt"].get("handed_in_by") for each in found["proposals"]
    }
    scopes: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for claim in claims:
        group = scopes.setdefault(
            claim["scope"], {"implemented": [], "documented_intent": [], "not_said": []}
        )
        group[claim["basis"] or "not_said"].append({**claim, "from": origin.get(claim["proposal"])})
    return {
        "run": str(found["run_id"]),
        "commit": found["commit_hash"],
        "claims_revision": found["claims_revision"],
        "scopes": dict(sorted(scopes.items())),
        "calls": [
            {
                "call": str(each["call_id"]),
                "state": each["state"],
                "asked": list(each["scopes"]) or ["the whole checkout"],
                # Supplied only if a provider was launched with it: a package admitted
                # and never launched was given to nobody (I-3-B1.8).
                "files_admitted": each["files_given"],
                "launched": launched,
                "files_supplied": each["files_given"]
                if launched
                else 0
                if launched is False
                else None,
                "left_out": each.get("left_out", {}),
            }
            # Of this stage only: a call that asked about behaviour is no part of what was
            # looked at for the architecture (I-4.7).
            for each, launched in (
                (each, _launched(each))
                for each in calls
                if each.get("stage", "architecture") == "architecture"
            )
        ],
    }


def _launched(call: dict[str, Any]) -> bool | None:
    """Yes where a launch was recorded; no where the call never started; else not known."""
    if call.get("launched_at") is not None:
        return True
    return False if call["state"] == "not_started" else None


LEGEND = (
    "For each claim this says two different things. **Asserted** is what whoever handed "
    "the claim in said of it. **Relay checked the citation** means only that the cited "
    "lines exist in that file with that content identity. It is not a check that they "
    "support the claim, and nothing here has checked that."
)


def render(found: dict[str, Any]) -> bytes:
    """`claims.md` of a run's current revision, from the store and nothing else."""
    revision = found["claims_revision"]
    made = _utc(found["revisions"][-1]["made_at"]) if found["revisions"] else ""
    run = str(found["run_id"])
    text = [
        (
            f"<!-- Written by Relay Ingest. Run {run}. Claims revision {revision}. Relay "
            "replaces this file only while it is exactly as Relay wrote it. -->"
        ),
        f"# Claims about {found['project_id']}",
        "",
        f"- Run: `{run}`",
        f"- Commit: `{found['commit_hash']}`",
        f"- Claims revision: {revision}, of {made}",
        "",
        LEGEND,
        "",
    ]
    claims = shown(found)
    if not claims:
        text += ["No claim is recorded.", ""]
    for kind in sorted({each["kind"] for each in claims}):
        text += [f"## {kind}", ""]
        for claim in (each for each in claims if each["kind"] == kind):
            text += [
                f"### {_plain(claim['statement'])}",
                "",
                f"- Claim `{claim['claim']}` (key `{_plain(claim['key'])}`), scope `{_plain(claim['scope'])}`",
                f"- Asserted: **{claim['asserted_status']}**, by {_plain(claim['asserted_by'])}",
                f"- Confidence, as asserted: {claim['confidence']} ({_plain(claim['confidence_rationale'])})",
            ]
            if claim["basis"] is not None:
                # Shown only where it was said: a revision recorded before a claim could
                # say it renders as it did (I-3-R2.7).
                text.append(f"- About: {ABOUT[claim['basis']]}")
            if claim["disputed"]:
                text.append("- **Disputed** by " + "; ".join(claim["disputed_by"]))
            for cited in claim["citations"]:
                text.append(
                    f"- Relay checked the citation ({cited['relationship']}): "
                    f"`{cited['citation']}`, at {cited['citations_checked_at']}. "
                    f"Its bytes: {cited['bytes']}"
                    + (f". {_plain(cited['rationale'])}" if cited["rationale"] else "")
                )
            if not claim["citations"]:
                text.append("- No citation.")
            for relation in claim["relations"]:
                text.append(
                    f"- {relation['type']} `{relation['claim']}`"
                    + (
                        " (proposed only: that claim is still current)"
                        if relation["proposed_only"]
                        else ""
                    )
                )
            for by in claim["supersession_proposed_by"]:
                text.append(
                    f"- A supersession of this claim is proposed by `{by}`. It is still current."
                )
            text.append("")
    # Only where a run has any: a revision recorded before it had behaviours renders as
    # it did (I-4).
    text += behaviours.section(found, claims)
    # And its questions, only where it has any.
    text += questions.section(found)
    # And its reviews.
    text += reviews.section(found)
    if found["refusals"]:
        text += ["## Refused", "", "Claims that were handed in and not recorded, and why.", ""]
        text += [
            f"- Proposal `{each['proposal_id']}`, key `{_plain(each['key'])}`: {each['failed']}. {_plain(each['reason'])}"
            for each in found["refusals"]
        ]
        text.append("")
    return ("\n".join(text).rstrip("\n") + "\n").encode()


async def read(pool: Pool, run: str) -> dict[str, Any]:
    try:
        identity = uuid.UUID(run)
    except ValueError:
        raise Refused(f"there is no ingestion run {run}") from None
    async with pool.connection() as connection:
        # One snapshot: the claims shown are those of the revision shown (I-2-B1.6).
        await connection.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            exists = await (
                await connection.execute(
                    "SELECT 1 FROM ingestion_runs WHERE run_id = %s", (identity,)
                )
            ).fetchone()
            if exists is None:
                raise Refused(f"there is no ingestion run {run}")
            return await _read(connection, identity)
        finally:
            await connection.execute("ROLLBACK")


async def rendered_anew(pool: Pool, run: uuid.UUID) -> int | None:
    """Where a run's current revision does not render as it was recorded, as after an
    upgrade that renders the same claims otherwise: make a revision of what is rendered
    now, in one transaction of its own, under the lock every change of revision takes.
    Its time, digest and event are committed together and before any file is written;
    the earlier revisions keep their digests, so a file of theirs is still known for
    Relay's and replaced (I-4-B2.1, I-4-B3.1). The new revision, or None."""
    async with pool.connection() as connection, connection.transaction():
        about = await (
            await connection.execute(
                "SELECT project_id FROM ingestion_runs WHERE run_id = %s", (run,)
            )
        ).fetchone()
        assert about is not None
        await _lock(connection, about["project_id"])
        now = await _read(connection, run)
        if (
            not now["revisions"]
            or projections.digest(render(now)) == now["revisions"][-1]["digest"]
        ):
            return None
        at = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
        assert at is not None
        was: int = now["claims_revision"]
        await _revise(connection, run, was + 1, "rendering", None, at["at"])
        await append_event(
            connection, about["project_id"], "ingest.claims_rendered_anew",
            subject_id=str(run), payload={"run": str(run), "from_revision": was, "revision": was + 1},
        )  # fmt: skip
        return was + 1


async def published(
    pool: Pool, run: str, root: Path, identity: tuple[int, int] | None = None
) -> dict[str, Any]:
    """Write the run's current claims revision to `claims.md` in its own directory. Under
    the project's lock, and decided there: only the current revision is written, only
    over nothing or over a revision Relay made, whether or not that one's writing was
    ever acknowledged (I-2-R2.5, I-2-R3.2).

    What it returns is of the revision it had under the lock, and of nothing read
    before: the revision, whether the file there is now that revision, and what to tell
    the person where it is not (I-2-B2.5)."""
    found = await read(pool, run)
    run = str(found["run_id"])  # its directory is named by its identity as stored
    if found["claims_revision"] == 0:
        return {"claims_revision": 0, "in_place": False, "note": None}
    try:
        place = projections.Place(root, identity)
    except projections.Boundary as refused:
        raise BoundaryRefused(str(refused)) from None
    with place:
        try:
            mine = place.of_run(run)
        except projections.Boundary as refused:
            raise BoundaryRefused(str(refused)) from None
        # A revision Relay no longer renders as it recorded it is made anew first, and
        # that is committed before any file is touched: so that a file is never in
        # place whose digest the store does not hold (I-4-B3.1).
        await rendered_anew(pool, found["run_id"])
        async with pool.connection() as connection, connection.transaction():
            await _lock(connection, found["project_id"])
            # Under the lock every change of revision takes, proposals and `forget`
            # alike: what is read here is current until the file is in place.
            now = await _read(connection, found["run_id"])
            text = render(now)
            ours = {each["digest"] for each in now["revisions"]}
            if projections.digest(text) != now["revisions"][-1]["digest"]:
                # Not what this revision was recorded as, even now: it is not written,
                # since a later writer could not know it for Relay's.
                note = (
                    f".relay/ingest/runs/{run}/{CLAIMS} was not written: revision "
                    f"{now['claims_revision']} does not render as it was recorded"
                )
                return {"claims_revision": now["claims_revision"], "in_place": False, "note": note}
            left = projections.advance(mine, CLAIMS, text, ours)
    return {
        "claims_revision": now["claims_revision"],
        "in_place": left is None,
        "note": f".relay/ingest/runs/{run}/{left}" if left else None,
    }


async def publish(
    pool: Pool, run: str, root: Path, identity: tuple[int, int] | None = None
) -> str | None:
    """The same, for a caller that wants only what to tell the person, if anything."""
    note: str | None = (await published(pool, run, root, identity))["note"]
    return note
