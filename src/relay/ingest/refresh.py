"""Incremental refresh (slice I-8): a new run of the checkout that knows the theory version
it refreshes, what changed since, and what of that version still stands.

Step 1 of the build contract: pin a baseline, compare the two snapshots down to the lines
evidence cites, find what is stale or of unknown impact by provenance, and carry the
baseline's records into the new run, stale ones kept as history. Nothing here calls a
model, and nothing here changes the baseline or its theory."""

from __future__ import annotations

import asyncio
import dataclasses
import difflib
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from relay.ingest import claims, classify, git, inventory, runs, theory, verify
from relay.ingest.runs import Refused
from relay.persistence.database import Connection, Pool
from relay.persistence.ledger import append_event

# Kinds of file whose change Relay cannot trace from the file to what depends on it.
WIDE = ("manifest", "lockfile", "build", "ci", "configuration")
# Relations along which doubt travels: a claim resting on another, or narrowing it.
CARRIES_DOUBT = ("depends_on", "refines")
DELETED, RETYPED, LINES, FORGOTTEN, NOT_LISTED = (
    "its file was deleted",
    "its file changed type",
    "its lines changed",
    "its bytes at the baseline were forgotten: it cannot be compared",
    "its file was not listed at the new snapshot: a limit or a gap left it out",
)
STALE, UNKNOWN = "stale", "unknown"
# A citation whose file the new run did not list: not shown to have changed, nor to hold.
UNLISTED = "unlisted"
# What one inventory left out, the other listing: coverage, and not a change.
COVERAGE = ("not listed", "newly listed")
# A line as I-2 counts them: a newline ends one, and its bytes are kept, `\r` with them.
_LINE = re.compile(rb"[^\n]*\n|[^\n]+$")


def component_of(path: str) -> str:
    """The component a path is in: its top directory, or the root (`.`) for a root file."""
    return path.split("/", 1)[0] if "/" in path else "."


def scope_component(scope: str, root_files: set[str]) -> str:
    """The component a claim's scope is in. A scope names a directory or a file: `billing`
    is the component `billing`, and only a file at the root, or `.`, is the root's."""
    if scope == "." or scope in root_files:
        return "."
    return scope.split("/", 1)[0]


def in_component(scope: str, component: str) -> bool:
    if component == ".":
        return scope == "." or "/" not in scope
    return scope == component or scope.startswith(component + "/")


def span(old: bytes, new: bytes, lines: list[int]) -> list[int] | None:
    """Where an identical, contiguous run of cited lines is in the new version: the lines
    the diff maps one for one from the old range, with nothing inserted inside it. None
    where there is no such run (I-8-R1.2)."""
    first, last = lines
    # Lines as I-2 counts them, each with its own bytes: a carriage return, or a change
    # from CRLF to LF, is a change to that line (I-8-B1.2).
    before = _LINE.findall(old)
    after = _LINE.findall(new)
    for tag, i1, i2, j1, _ in difflib.SequenceMatcher(
        None, before, after, autojunk=False
    ).get_opcodes():
        if tag == "equal" and i1 <= first - 1 and last <= i2:
            return [j1 + (first - 1 - i1) + 1, j1 + (last - 1 - i1) + 1]
    return None


async def baseline_of(connection: Connection, project: str, since: str | None) -> dict[str, Any]:
    """The theory version a refresh starts from: the accepted one, or with `since` the
    latest accepted version whose snapshot is that commit. A failed candidate keeps no
    content and is never a baseline (I-8-R2.1)."""
    if since is None:
        found = await theory.accepted_of(connection, project)
        if found is None:
            raise Refused(f"no theory of {project} is accepted: run `relay ingest .`, then publish")
        return found
    rows = await (
        await connection.execute(
            "SELECT * FROM ingest_theories WHERE project_id = %s AND state = 'accepted' "
            "ORDER BY version DESC",
            (project,),
        )
    ).fetchall()
    for row in rows:
        if row["content"]["snapshot"]["commit"].startswith(since):
            return dict(row)
    known = ", ".join(sorted({row["content"]["snapshot"]["commit"][:12] for row in rows})) or "none"
    raise Refused(
        f"no accepted theory of {project} is of {since}: the commits that have one are {known}"
    )


def _changed(root: Path, before: str, after: str) -> dict[str, str]:
    """Each path Git says changed between two commits, with how; a rename maps its old
    path to its new one as `renamed:NEW` (Git's rename detection, at its default)."""
    if before == after:
        return {}
    said = git._run(root, "diff", "--name-status", "-M", "-z", before, after)
    parts = said.decode("utf-8", "surrogateescape").split("\0")
    changed: dict[str, str] = {}
    at = 0
    while at < len(parts) and parts[at]:
        status = parts[at]
        if status.startswith(("R", "C")):
            changed[parts[at + 1]] = f"renamed:{parts[at + 2]}"
            at += 3
        else:
            changed[parts[at + 1]] = {"A": "added", "D": "deleted", "T": "retyped"}.get(
                status[0], "modified"
            )
            at += 2
    return changed


async def compare(
    connection: Connection, base: dict[str, Any], new: dict[str, Any], content: dict[str, Any],
    given: dict[str, list[str]], origins: dict[str, Any], outstanding: dict[str, Any],
) -> dict[str, Any]:  # fmt: skip
    """What changed between the baseline's snapshot and the new one, and what of the
    baseline's theory it makes stale or of unknown impact, each with its reasons
    (I-8.2, I-8.3, I-8-R1.2, I-8-R1.4, I-8-R2.2, I-8-R2.3).

    `content` is the baseline theory's content; `given`, the paths each authoring call
    was supplied; `origins`, each claim's authoring call; `outstanding`, the impact each
    claim already carried, which a change elsewhere does not clear."""
    old_rows = {each["path"]: each for each in base["rows"]}
    new_rows = {each["path"]: each for each in new["rows"]}
    by_git = await asyncio.to_thread(
        _changed, Path(new["root"]), base["commit_hash"], new["commit_hash"]
    )
    renamed = {
        path: how.removeprefix("renamed:")
        for path, how in by_git.items()
        if how.startswith("renamed:")
    }
    git_deleted = {path for path, how in by_git.items() if how == "deleted"}
    gaps = new.get("gaps") or []

    def unlisted(path: str) -> bool:
        """Absent from the new inventory without being shown deleted: Git does not say
        it was, and the new run left something unlisted (a limit stops at a path and
        leaves out every path after it, in whichever directory), so its absence says
        nothing of the file (I-8-B1.3)."""
        return path not in git_deleted and bool(gaps)

    git_added = {path for path, how in by_git.items() if how == "added"}
    gaps_before = base.get("gaps") or []

    changed: dict[str, str] = {}
    for path in set(old_rows) | set(new_rows):
        if path == inventory.OURS or path.startswith(inventory.OURS + "/"):
            continue  # Relay's own projections are not the project's evidence
        was, now = old_rows.get(path), new_rows.get(path)
        if path in renamed:
            changed[path] = f"renamed to {renamed[path]}"
        elif now is None and unlisted(path):
            changed[path] = "not listed"
        elif now is None or now["state"] == "absent":
            changed[path] = "deleted"
        elif was is None and gaps_before and by_git.get(path) in ("modified", "retyped"):
            # Left out of the baseline's inventory, and Git says it changed: that is
            # established, whatever either inventory listed (I-8-B3.5).
            changed[path] = "modified" if by_git[path] == "modified" else "changed type"
        elif was is None and gaps_before and path not in git_added:
            # Listed now, and left out of the baseline's inventory: not shown to be new,
            # nor to have changed (I-8-B2.10).
            changed[path] = "newly listed"
        elif was is None or was["state"] == "absent":
            changed[path] = "added"
        elif (was["kind"] in ("symlink", "submodule")) != (now["kind"] in ("symlink", "submodule")):
            changed[path] = "changed type"
        elif (was["version"], was["content"]) != (now["version"], now["content"]):
            changed[path] = "modified"
    # A change established on both sides: a path one inventory left out says nothing of
    # what changed, and makes nothing of its component doubtful (I-8-B2.10).
    # Where the new run did not list a path and Git says it changed, the change is
    # established all the same (I-8-B3.5).
    established = {
        path for path, how in changed.items()
        if how not in COVERAGE or by_git.get(path) in ("modified", "retyped")
    }  # fmt: skip
    wide = sorted(
        component_of(path) for path in established
        if (old_rows.get(path) or new_rows.get(path) or {}).get("kind") in WIDE
    )  # fmt: skip
    wide_everywhere = "." in wide
    root_files = {path for path in set(old_rows) | set(new_rows) if "/" not in path}
    changed_components = {component_of(path) for path in established} | {
        component_of(path) for path in renamed.values()
    }

    citations: dict[str, list[dict[str, Any]]] = {}
    verdicts: dict[str, dict[str, Any]] = {}
    contents: dict[tuple[str, str], bytes | str] = {}

    async def read(run: dict[str, Any], row: dict[str, Any]) -> bytes | str:
        key = (str(run["run_id"]), row["path"])
        held = (run.get("held") or {}).get(row["path"])
        if held is not None and row["version"] == inventory.WORKING:
            # A dry run's working bytes, read by it and never stored (I-8-B2.12).
            return bytes(held)
        if key not in contents:
            contents[key] = await claims._content(connection, run, row)
        return contents[key]

    for claim in content["claims"]:
        outcomes = []
        for cited in claim["citations"]:
            path, lines = cited["path"], cited["lines"]
            target = renamed.get(path, path)
            if cited.get("stale") and cited["stale"] != NOT_LISTED:
                # Already history: it stays of the snapshot where it was last checked.
                outcomes.append({**cited, "outcome": STALE, "why": cited["stale"]})
                continue
            # One an earlier run could not list is compared again, as it was cited: its
            # not being listed was never a change (I-8-B2.8).
            now = new_rows.get(target)
            why = None
            if changed.get(path) == "not listed" or (
                # Listed by neither run: what neither could list is still unknown, never
                # stale (I-8-B3.6).
                now is None and path not in changed and unlisted(target)
            ):
                outcomes.append({**cited, "outcome": UNLISTED, "why": NOT_LISTED})
                continue
            if changed.get(path) == "deleted" and path not in renamed:
                why = DELETED
            elif changed.get(path) == "changed type":
                why = RETYPED
            else:
                row, refused = claims._eligible(
                    # Asked of the new row as it is: whether it may be cited at all. Whether
                    # its bytes say the same is decided below, by content and by lines.
                    new, new_rows, {"path": target, "relationship": cited["relationship"],
                                    "rationale": cited.get("rationale", ""),
                                    "content": None if now is None else now["content"],
                                    **({} if lines is None else {"lines": lines})},
                )  # fmt: skip
                if row is None:
                    why = refused or "it may not be cited at the new snapshot"
                elif (row["version"], row["content"]) == (cited["version"], cited["content"]):
                    pass  # the same bytes: carried as they are, at their new path
                elif lines is None:
                    why = LINES  # a whole-file citation is carried only where identical
                else:
                    was = old_rows.get(path)
                    if was is None and cited["version"] == inventory.COMMIT:
                        # Not in the baseline's inventory: the bytes it cites, from Git.
                        was = {
                            "path": path,
                            "version": cited["version"],
                            "content": cited["content"],
                        }
                    old = await read(base, was) if was else "not in the baseline"
                    if isinstance(old, str):
                        why = FORGOTTEN if cited["version"] == inventory.WORKING else old
                    else:
                        fresh = await read(new, row)
                        moved = None if isinstance(fresh, str) else span(old, fresh, lines)
                        if moved is None:
                            why = LINES
                        else:
                            lines = moved
            if why is None and now is not None:
                outcomes.append({**cited, "path": target, "lines": lines, "version": now["version"],
                                 "content": now["content"], "outcome": "carried"})  # fmt: skip
            else:
                outcomes.append({**cited, "outcome": STALE, "why": why or DELETED})
        citations[claim["claim"]] = outcomes
        causes = sorted({
            f"{each['path']}: {each['why']}" for each in outcomes
            if each["outcome"] == STALE and each["relationship"] in ("supports", "contradicts")
        })  # fmt: skip
        if changed.get(claim["scope"]) == "deleted":
            causes.append(f"its scope {claim['scope']} was deleted")
        verdict: dict[str, Any] = (
            {"state": STALE, "causes": causes} if causes else {"state": "current", "causes": []}
        )
        if claim.get("lifecycle") == STALE:
            # Stale at the baseline, superseded or not: it stays as it was recorded, and
            # never becomes current again by being carried (I-8-B1.12).
            kept = claim.get("impact") or {}
            verdict = {"state": STALE, "causes": sorted({*kept.get("causes", []), *causes})
                       or ["stale at the baseline"], "kept": kept}  # fmt: skip
        if verdict["state"] == "current":
            # Doubt outstanding stays until settled, except that a file was not listed:
            # that is asked again of this snapshot, above (I-8-B2.8).
            doubts = [
                each for each in (outstanding.get(claim["claim"]) or {}).get("causes", [])
                if not each.endswith(NOT_LISTED)
            ]  # fmt: skip
            doubts += [
                f"{each['path']}: {each['why']}" for each in outcomes
                if each["outcome"] == UNLISTED and each["relationship"] in ("supports", "contradicts")
            ]  # fmt: skip
            home = scope_component(claim["scope"], root_files)
            if wide_everywhere or home in wide:
                doubts.append(
                    "a configuration, manifest, lock, build or CI file it may depend on changed"
                )
            supplied = sorted(set(given.get(str(origins.get(claim["claim"])), [])) & set(changed))
            if supplied:
                doubts.append(
                    f"its author was supplied files that changed: {', '.join(supplied[:5])}"
                )
            if doubts:
                verdict = {"state": UNKNOWN, "causes": sorted(set(doubts))}
        verdicts[claim["claim"]] = verdict

    # Doubt travels along `depends_on` and `refines`, transitively; stale dominates.
    edges = [
        (claim["claim"], relation["claim"]) for claim in content["claims"]
        for relation in claim.get("relations", []) if relation["type"] in CARRIES_DOUBT
    ]  # fmt: skip
    spreading = True
    while spreading:
        spreading = False
        for source, target in edges:
            behind, here = verdicts.get(target), verdicts.get(source)
            if behind is None or here is None or behind["state"] == "current":
                continue
            rank = {"current": 0, UNKNOWN: 1, STALE: 2}
            cause = f"it rests on claim {target}, which is {behind['state']}"
            if rank[behind["state"]] > rank[here["state"]] or (
                rank[behind["state"]] == rank[here["state"]] and cause not in here["causes"]
            ):
                state = (
                    behind["state"]
                    if rank[behind["state"]] > rank[here["state"]]
                    else here["state"]
                )
                verdicts[source] = {
                    **here,
                    "state": state,
                    "causes": sorted({*here["causes"], cause}),
                }
                spreading = True

    affected = sorted(
        {component_of(path) for path in established}
        | {scope_component(c["scope"], root_files) for c in content["claims"]
           if verdicts[c["claim"]]["state"] != "current"}
    )  # fmt: skip
    return {
        "changed": dict(sorted(changed.items())),
        "wide": sorted(set(wide)),
        "citations": citations,
        "claims": verdicts,
        "affected_components": affected,
        "changed_components": sorted(changed_components),
    }


def snapshot_of(run: dict[str, Any]) -> dict[str, tuple[str, str | None]]:
    return {each["path"]: (each["version"], each["content"]) for each in run["rows"]}


async def _inputs(connection: Connection, accepted: dict[str, Any]) -> dict[str, Any]:
    """What a carry reads of the baseline: its theory's content, checked against its
    digest; its run's inventory, checked against the run's digest; the paths each
    authoring call was supplied; and each claim's authoring call (I-8-R2.1)."""
    content = accepted["content"]
    if (
        hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()
        != accepted["digest"]
    ):
        raise Refused(
            f"theory version {accepted['version']} is not what was stored: its digest differs"
        )
    base = await runs.read_in(connection, str(accepted["run_id"]))
    if base is None:
        raise Refused("the baseline's run is not there")
    fields = inventory.Row.__dataclass_fields__
    rows = [inventory.Row(**{name: each[name] for name in fields}) for each in base["rows"]]
    if inventory.digest_of(rows) != base["inventory_digest"]:
        raise Refused("the baseline run's inventory is not what was recorded: its digest differs")
    origins = {
        str(each["claim_id"]): each["origin"]
        for each in await (
            await connection.execute(
                "SELECT c.claim_id, coalesce(c.origin_call, p.origin_call) AS origin "
                "FROM ingest_claims c JOIN ingest_proposals p USING (proposal_id) WHERE c.run_id = %s",
                (base["run_id"],),
            )
        ).fetchall()
    }
    given: dict[str, list[str]] = {}
    calls = {str(each) for each in origins.values() if each is not None}
    if calls:
        for each in await (
            await connection.execute(
                "SELECT call_id, path FROM ingest_call_files WHERE given AND call_id::text = ANY(%s)",
                (sorted(calls),),
            )
        ).fetchall():
            given.setdefault(str(each["call_id"]), []).append(each["path"])
    impacts = {
        str(each["claim_id"]): each["impact"]
        for each in await (
            await connection.execute(
                "SELECT claim_id, impact FROM ingest_claims WHERE run_id = %s AND impact IS NOT NULL",
                (base["run_id"],),
            )
        ).fetchall()
    }
    return {
        "content": content,
        "base": base,
        "origins": origins,
        "given": given,
        "outstanding": impacts,
    }


async def carry(
    connection: Connection, new: dict[str, Any], inputs: dict[str, Any], compared: dict[str, Any],
    by: str,
) -> dict[str, Any]:  # fmt: skip
    """Copy the baseline theory's records into the new run, in the caller's transaction:
    each claim current or stale with its causes, its citations carried at their new
    path and lines or kept as stale history of the snapshot where they were checked, its
    origin and its lineage; relations; behaviours with their parts; the questions about
    parts and claims, with the decision in force, reopened where their subject is no
    longer current; and verification proposals, detected again (I-8.4, I-8-R1.1 to
    I-8-R1.5, I-8-R2.1, I-8-R2.2, I-8-R2.5). What it carried."""
    content, base = inputs["content"], inputs["base"]
    run = new["run_id"]
    stale = {claim for claim, verdict in compared["claims"].items() if verdict["state"] == STALE}
    unknown = {
        claim for claim, verdict in compared["claims"].items() if verdict["state"] == UNKNOWN
    }
    receipt = {"schema": "relay.ingest.carried/1", "from_theory": str(inputs["theory"]),
               "claims": len(content["claims"]), "stale": len(stale), "unknown": len(unknown)}  # fmt: skip
    # One carried proposal for each proposal the baseline's records came from: a key is
    # its proposal's own, and two proposals may each have a `c1` (I-8-B1.1).
    sources: dict[str, Any] = {}
    for table, column, ids in (
        ("ingest_claims", "claim_id", [c["claim"] for c in content["claims"]]),
        ("ingest_behaviours", "behaviour_id", [b["behaviour"] for b in content["behaviours"]]),
    ):
        if ids:
            for each in await (
                await connection.execute(
                    f"SELECT {column} AS id, proposal_id FROM {table} WHERE {column}::text = ANY(%s)",
                    (ids,),
                )
            ).fetchall():
                sources[str(each["id"])] = each["proposal_id"]
    proposals: dict[Any, uuid.UUID] = {}

    async def proposal_for(record: str) -> uuid.UUID:
        source = sources.get(record)
        if source not in proposals:
            proposals[source] = uuid.uuid7()
            await connection.execute(
                "INSERT INTO ingest_proposals (proposal_id, run_id, digest, handed_in_by, revision, "
                "receipt) VALUES (%s, %s, %s, %s, 1, %s)",
                (proposals[source], run, f"carried:{inputs['theory']}:{source}", by,
                 Jsonb({**receipt, "proposal_carried": None if source is None else str(source)})),
            )  # fmt: skip
        return proposals[source]

    claim_ids = {claim["claim"]: uuid.uuid7() for claim in content["claims"]}
    behaviour_ids = {each["behaviour"]: uuid.uuid7() for each in content["behaviours"]}
    renamed = {**{old: str(new_id) for old, new_id in claim_ids.items()},
               **{old: str(new_id) for old, new_id in behaviour_ids.items()}}  # fmt: skip

    def remapped(value: Any) -> Any:
        said = json.dumps(value, default=str)
        for old, fresh in renamed.items():
            said = said.replace(old, fresh)
        return json.loads(said)

    outstanding = inputs["outstanding"]
    now = await (await connection.execute("SELECT clock_timestamp() AS at")).fetchone()
    assert now is not None
    for position, claim in enumerate(content["claims"]):
        verdict = compared["claims"][claim["claim"]]
        origin = inputs["origins"].get(claim["claim"])
        if "kept" in verdict:
            # As it was recorded: a superseded claim keeps what superseded it, and when.
            impact = remapped({**verdict["kept"], "causes": verdict["causes"]})
            impact.setdefault("since", {"run": str(base["run_id"]), "commit": base["commit_hash"]})
        elif verdict["state"] == "current":
            impact = None
        else:
            before = outstanding.get(claim["claim"]) or {}
            # Doubt that was there before keeps the snapshot it began at (I-8-B1.12).
            impact = {"state": verdict["state"], "causes": verdict["causes"],
                      "since": before.get("since") if before.get("state") == verdict["state"]
                      and before.get("since") else {"run": str(base["run_id"]), "commit": base["commit_hash"]}}  # fmt: skip
        await connection.execute(
            "INSERT INTO ingest_claims (claim_id, run_id, proposal_id, position, key, kind, statement, "
            "scope, basis, asserted_status, asserted_by, confidence, confidence_rationale, lifecycle, "
            "carried_from, origin_call, impact) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s, %s)",
            (claim_ids[claim["claim"]], run, await proposal_for(claim["claim"]), position, claim["key"], claim["kind"],
             claim["statement"], claim["scope"], claim["basis"], claim["asserted_status"],
             claim["asserted_by"], claim["confidence"], claim["confidence_rationale"],
             STALE if verdict["state"] == STALE else "current", uuid.UUID(claim["claim"]),
             origin, None if impact is None else Jsonb(impact)),
        )  # fmt: skip
        for cited in compared["citations"][claim["claim"]]:
            history = cited["outcome"] != "carried"
            evidence = uuid.uuid7()
            lines = cited["lines"]
            # A stale citation stays of the snapshot where its bytes were last checked,
            # whichever refresh carries it: its own run, and when it was checked there
            # (I-8-B2.8). History is its own evidence, never shared with what is current
            # (I-8-B2.9).
            of_run = None if not history else uuid.UUID(cited.get("run") or str(base["run_id"]))
            row = await (
                await connection.execute(
                    "INSERT INTO ingest_evidence (evidence_id, run_id, type, path, version, first_line, "
                    "last_line, content, stale, of_run) VALUES (%s, %s, 'file', %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING evidence_id"
                    if history else
                    "INSERT INTO ingest_evidence (evidence_id, run_id, type, path, version, first_line, "
                    "last_line, content, stale, of_run) VALUES (%s, %s, 'file', %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (run_id, path, version, first_line, last_line, content) WHERE stale IS NULL "
                    "DO UPDATE SET path = EXCLUDED.path RETURNING evidence_id",
                    (evidence, run, cited["path"], cited["version"],
                     None if lines is None else lines[0], None if lines is None else lines[1],
                     cited["content"], cited.get("why") if history else None, of_run),
                )
            ).fetchone()  # fmt: skip
            assert row is not None
            await connection.execute(
                "INSERT INTO ingest_support (claim_id, evidence_id, relationship, rationale, checked_at) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (claim_ids[claim["claim"]], row["evidence_id"], cited["relationship"],
                 cited.get("rationale") or "",
                 cited.get("citations_checked_at") if history and cited.get("citations_checked_at") else now["at"]),
            )  # fmt: skip
    for claim in content["claims"]:
        for relation in claim.get("relations", []):
            if relation["claim"] in claim_ids:
                await connection.execute(
                    "INSERT INTO ingest_claim_relations (source_claim, target_claim, type) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (claim_ids[claim["claim"]], claim_ids[relation["claim"]], relation["type"]),
                )
    for position, behaviour in enumerate(content["behaviours"]):
        await connection.execute(
            "INSERT INTO ingest_behaviours (behaviour_id, run_id, proposal_id, position, key, "
            "capability, component, carried_from, origin_call) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (behaviour_ids[behaviour["behaviour"]], run, await proposal_for(behaviour["behaviour"]),
             position, behaviour["key"],
             behaviour["capability"], behaviour["component"], uuid.UUID(behaviour["behaviour"]),
             None if behaviour["call"] is None else uuid.UUID(behaviour["call"])),
        )  # fmt: skip
        for part in behaviour["parts"]:
            # What an earlier refresh's reanalysis made of it stays with it, of the snapshot
            # it was made at, through every later carry (I-8-B1.12).
            changed_by = part.get("resolution")
            if changed_by is not None and "at" not in changed_by:
                changed_by = {**changed_by, "at": {"run": content["run"],
                                                   "commit": content["snapshot"]["commit"]}}  # fmt: skip
            await connection.execute(
                "INSERT INTO ingest_behaviour_parts (behaviour_id, kind, position, text, resolution) "
                "VALUES (%s, %s, %s, %s, %s)",
                # Stored from nought; a theory shows them from one.
                (behaviour_ids[behaviour["behaviour"]], part["kind"], part["position"] - 1,
                 part["text"], None if changed_by is None else Jsonb(changed_by)),
            )  # fmt: skip
            for under in part["claims"]:
                await connection.execute(
                    "INSERT INTO ingest_behaviour_part_claims (behaviour_id, kind, position, claim_id) "
                    "VALUES (%s, %s, %s, %s)",
                    (behaviour_ids[behaviour["behaviour"]], part["kind"], part["position"] - 1,
                     claim_ids[under["claim"]]),
                )  # fmt: skip
    doubtful = stale | unknown
    reopened = 0
    for question in content["questions"]:
        if question["about"] not in ("part", "claim"):
            continue  # of a review or a baseline at the baseline's snapshot: not carried
        row = await (
            await connection.execute(
                "SELECT * FROM ingest_questions WHERE question_id = %s",
                (uuid.UUID(question["question"]),),
            )
        ).fetchone()
        assert row is not None
        subject = remapped(row["subject"])
        # A part's question names the claims in its conflict; a claim's, its claim.
        named = question["subject"].get("claims")
        under = {
            each if isinstance(each, str) else each.get("claim")
            for each in (named if isinstance(named, list) else [])
        } | {question["subject"].get("claim")}
        about_doubt = sorted(str(each) for each in under if each in doubtful)
        if question["about"] == "part":
            behaviour = question["subject"].get("behaviour")
            parts = [p for b in content["behaviours"] if b["behaviour"] == behaviour for p in b["parts"]
                     if p["kind"] == question["subject"].get("kind") and p["position"] == question["subject"].get("position")]  # fmt: skip
            about_doubt += sorted(
                c["claim"] for p in parts for c in p["claims"] if c["claim"] in doubtful
            )
        fresh = uuid.uuid7()
        await connection.execute(
            "INSERT INTO ingest_questions (question_id, run_id, project_id, subject_kind, subject_key, "
            "subject, prompt, reason, consequence, scopes, priority, asked_by, carried_from, reopened) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (fresh, run, new["project_id"], row["subject_kind"], remapped(row["subject_key"]),
             Jsonb(subject), row["prompt"], row["reason"], row["consequence"], Jsonb(row["scopes"]),
             row["priority"], row["asked_by"], row["question_id"],
             None if not about_doubt else Jsonb({
                 "why": "what it is about is no longer current: "
                        + ", ".join(sorted(set(about_doubt))[:5]),
                 "since": {"run": str(base["run_id"]), "commit": base["commit_hash"]},
             })),
        )  # fmt: skip
        reopened += bool(about_doubt)
        decision = question.get("decision")
        if decision is not None:
            earlier = await (
                await connection.execute(
                    "SELECT * FROM ingest_decisions WHERE decision_id = %s",
                    (uuid.UUID(decision["decision"]),),
                )
            ).fetchone()
            assert earlier is not None
            await connection.execute(
                "INSERT INTO ingest_decisions (decision_id, question_id, revision, kind, text, "
                "intended_claim, affected, decided_by, decided_at, accepts_limitation, carried_from) "
                "VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s)",
                (uuid.uuid7(), fresh, earlier["kind"], earlier["text"],
                 None if earlier["intended_claim"] is None else claim_ids.get(str(earlier["intended_claim"])),
                 Jsonb(remapped(earlier["affected"])), earlier["decided_by"], earlier["decided_at"],
                 earlier["accepts_limitation"], earlier["decision_id"]),
            )  # fmt: skip
    commands = await _carry_commands(connection, new, base, content, by)
    await claims._revise(
        connection, run, 1, "refresh", next(iter(proposals.values()), None), now["at"]
    )
    return {"claims": len(claim_ids), "stale": len(stale), "unknown": len(unknown),
            "behaviours": len(behaviour_ids), "questions_reopened": reopened, "commands": commands}  # fmt: skip


async def _carry_commands(
    connection: Connection, new: dict[str, Any], base: dict[str, Any], content: dict[str, Any],
    by: str,
) -> dict[str, Any]:  # fmt: skip
    """Verification proposals: those the accepted theory shows, never one added to its run
    after it was published. One a detection rule made is carried only where that rule,
    run again against the new snapshot's export, makes it again; otherwise it is history,
    no longer detected. A person's is carried, its availability not known until it is
    run (I-8-R2.5). What the rules detect at the new snapshot that the theory did not have
    is proposed as new (I-8-B1.13). Grants and executions are never carried (D-37)."""
    shown = [each["command"] for each in content.get("verification") or []]
    proposals = (
        await (
            await connection.execute(
                "SELECT * FROM ingest_verify_proposals WHERE run_id = %s AND proposal_id::text = ANY(%s) "
                "ORDER BY proposed_at",
                (base["run_id"], shown),
            )
        ).fetchall()
        if shown
        else []
    )
    # Where the new snapshot can have no export, verification is unavailable there: said,
    # and every proposal kept as history, while the claims are carried all the same
    # (I-8-B3.12).
    unavailable = None
    try:
        export = verify.export_of(new)
        detected, _ = verify.detect(new, export)
    except Refused as refused:
        unavailable, detected = str(refused), []
    found = {(each["rule"], json.dumps(each["argv"]), each["directory"]): each for each in detected}
    carried = gone = 0
    for each in proposals:
        again = found.get((each["rule"], json.dumps(each["argv"]), each["directory"]))
        no_longer = None
        if unavailable is not None:
            no_longer = f"verification is unavailable at the new snapshot: {unavailable}"
        elif each["origin"] == "rule" and again is None:
            no_longer = "no longer detected at the new snapshot"
        await connection.execute(
            "INSERT INTO ingest_verify_proposals (proposal_id, run_id, project_id, origin, rule, argv, "
            "directory, needs, cited, digest, proposed_by, carried_from, no_longer) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (uuid.uuid7(), new["run_id"], new["project_id"], each["origin"], each["rule"],
             Jsonb(each["argv"]), each["directory"],
             Jsonb(again["needs"] if again else each["needs"]),
             Jsonb(again["cited"] if again else each["cited"]) if (again or each["cited"]) else None,
             each["digest"], by, each["proposal_id"], no_longer),
        )  # fmt: skip
        carried += no_longer is None
        gone += no_longer is not None
    if unavailable is not None:
        return {"carried": carried, "no_longer_detected": gone, "detected_anew": 0,
                "unavailable": unavailable}  # fmt: skip
    # New: what the rules detect at the new snapshot and did not at the baseline's. One the
    # baseline could have had and was never asked for stays the operator's to ask for.
    try:
        before, _ = verify.detect(base, verify.export_of(base))
    except Refused:
        before = []
    known = {(each["rule"], json.dumps(each["argv"]), each["directory"]) for each in before}
    added = 0
    for each in detected:
        if (each["rule"], json.dumps(each["argv"]), each["directory"]) in known:
            continue
        try:
            _, fresh = await verify.propose_in(
                connection, new, export, each["argv"], each["directory"], by, origin="rule",
                rule=each["rule"], needs=each["needs"], cited=each["cited"],
            )  # fmt: skip
        except Refused:
            continue
        added += fresh
    return {"carried": carried, "no_longer_detected": gone, "detected_anew": added}


async def start(
    pool: Pool, asked: runs.Asked, *, since: str | None = None, dry_run: bool = False,
    full: bool = False, environ_project: str | None = None, by: str = "relay: refresh",
    scope: tuple[str, ...] = (), expect: dict[str, Any] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """`relay ingest refresh`, step 1: pin the baseline, make the new run of the checkout,
    compare, and carry; or with `dry_run`, say all of it and record nothing. `--full` and
    the scope bounding reanalysis are recorded with the run, and its plan is made from
    them (I-8-B1.4). With `expect`, the snapshot pinned must be that run's, path for path,
    or nothing is recorded (I-8-B1.11)."""
    source = await runs.source_of(pool, asked, environ_project)
    async with pool.connection() as connection, connection.transaction():
        # The baseline, its inputs and whether it is the accepted version, in one
        # snapshot: an acceptance in between cannot make it look displaced (I-8-B3.3).
        await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        accepted = await baseline_of(connection, source.project, since)
        inputs = await _inputs(connection, accepted)
        # Whether it is the accepted version when it is selected: later acceptances do
        # not change what this refresh began from (I-8-B2.11).
        pointer = await theory.accepted_of(connection, source.project)
        was_accepted = pointer is not None and pointer["theory_id"] == accepted["theory_id"]
    inputs["theory"] = accepted["theory_id"]
    base = inputs["base"]
    try:
        head, taken = await asyncio.to_thread(runs.pin, asked, source)
    except git.GitFailed as failed:
        raise Refused(f"Git could not be asked about {source.root}: {failed}") from None
    target = {each.path: (each.version, each.content) for each in taken.rows}
    if expect is not None and (
        head.commit != expect["commit_hash"] or target != snapshot_of(expect)
    ):
        raise Refused(
            f"reconciling is onto the snapshot of run {expect['run_id']}, and the checkout is not "
            f"that snapshot now: check out {expect['commit_hash'][:12]}, as it was, first"
        )
    if not full and head.commit == base["commit_hash"] and target == snapshot_of(base):
        raise Refused(
            f"nothing changed since theory version {accepted['version']}: the snapshot is the same. "
            "`--full` reanalyses it all the same"
        )
    if dry_run:
        fake = {**base, "run_id": None, "root": str(source.root), "commit_hash": head.commit,
                "rows": [dict(vars(each)) for each in taken.rows], "gaps": [vars(each) for each in taken.gaps],
                "configuration": runs.configuration_of(asked, source),
                # The working bytes it read, to compare as the real refresh will (I-8-B2.12).
                "held": {path: taken.kept[digest] for path, digest in taken.kept_by_path.items()
                         if digest in taken.kept}}  # fmt: skip
        async with pool.connection() as connection:
            compared = await compare(connection, base, fake, inputs["content"], inputs["given"],
                                     inputs["origins"], inputs["outstanding"])  # fmt: skip
        return {"dry_run": True, "baseline": {"version": accepted["version"], "commit": base["commit_hash"]},
                "commit": head.commit, **_summary(compared), "written": "nothing"}  # fmt: skip

    async def as_a_refresh(connection: Connection, made: uuid.UUID) -> None:
        # With the run, in the transaction that records it: there is never a moment when
        # it is an ordinary run that ordinary resume could publish (I-8-B2.11).
        await connection.execute(
            "UPDATE ingestion_runs SET refreshes = %s, refreshes_identity = %s, refresh_state = 'pinned', "
            "refresh_asked = %s WHERE run_id = %s",
            (accepted["theory_id"], accepted["input_identity"],
             Jsonb({"full": full, "scope": list(scope), "was_accepted": was_accepted}), made),
        )  # fmt: skip

    run = await runs.record(pool, asked, source, head, taken, as_a_refresh)
    await runs.publish(pool, run, source.root, source.identity)
    return await finish_carry(pool, run, by=by)


def displaces(
    selectors: tuple[str, ...], whole: bool, selection: list[str], paths: tuple[str, ...] = ()
) -> bool:
    """Whether a refresh whose reanalysis asks for these selectors (its plan's, `.` as
    the root's files) replaces a discovery of this selection. A refresh of the whole
    run, `--full` with no bound, replaces every one (I-10-B3.11). Otherwise each
    selector of it is replaced where every file of the run (`paths`) it selects lies
    within the plan's selectors, a glob among them; or, where it selects none, where
    it lies within one of them as written. A discovery of the whole run is replaced only
    by a refresh of the whole run (I-10, C-4, I-10-B1.5, I-10-B2.11)."""
    if whole:
        return True
    if not selection:
        return False

    def within(path: str) -> bool:
        return any(path == each or path.startswith(each + "/") for each in selectors)

    def replaced(selector: str) -> bool:
        selected = [path for path in paths if inventory._selects((selector,), path)]
        return all(within(path) for path in selected) if selected else within(selector)

    return all(replaced(selector) for selector in selection)


async def finish_carry(pool: Pool, run: str, *, by: str = "relay: refresh") -> dict[str, Any]:
    """Compare and carry a pinned refresh run, once: under the project's ingest lock, in
    one transaction, and only while it is pinned. A run whose carry committed is
    `carried`; asked again, this says what it carried (I-8-R1.7)."""
    async with pool.connection() as connection, connection.transaction():
        new = await runs.read_in(connection, run)
        if new is None or new["refreshes"] is None:
            raise Refused(f"{run} is not a refresh run")
        await runs._lock(connection, new["project_id"])
        new = await runs.read_in(connection, run)
        assert new is not None
        if new["refresh_state"] == "carried":
            return {"run": run, "carried": new["refresh"]["carried"], **new["refresh"]["summary"],
                    "baseline": new["refresh"]["baseline"], "replayed": True}  # fmt: skip
        if new.get("abandoned_at") is not None:
            # Abandoned while pinned: its carry would displace another run's work, a new
            # effect after its end (C-9, I-10-B1.8).
            raise Refused(f"refresh run {run} was abandoned: it is not carried")
        accepted = await (
            await connection.execute(
                "SELECT * FROM ingest_theories WHERE theory_id = %s", (new["refreshes"],)
            )
        ).fetchone()
        assert accepted is not None
        inputs = await _inputs(connection, dict(accepted))
        inputs["theory"] = accepted["theory_id"]
        compared = await compare(connection, inputs["base"], new, inputs["content"], inputs["given"],
                                 inputs["origins"], inputs["outstanding"])  # fmt: skip
        carried = await carry(connection, new, inputs, compared, by)
        asked = new.get("refresh_asked") or {}
        if "was_accepted" in asked:
            was_accepted = bool(asked["was_accepted"])
        else:
            pointer = await theory.accepted_of(connection, new["project_id"])
            was_accepted = pointer is not None and pointer["theory_id"] == accepted["theory_id"]
        baseline = {"theory": str(accepted["theory_id"]), "version": accepted["version"],
                    "run": str(accepted["run_id"]), "commit": inputs["base"]["commit_hash"],
                    # Whether it was the accepted version when the refresh selected it.
                    "was_accepted": was_accepted}  # fmt: skip
        root_files = {each["path"] for each in new["rows"] if "/" not in each["path"]}
        record = {
            "baseline": baseline, "compared": compared, "carried": carried, "summary": _summary(compared),
            # What the reanalysis scope is drawn from: each claim's component, and the
            # recorded relations between claims (I-8-R3.7).
            "scopes_of_claims": {
                c["claim"]: scope_component(c["scope"], root_files) for c in inputs["content"]["claims"]
            },
            "relations": [
                [c["claim"], r["claim"], r["type"]]
                for c in inputs["content"]["claims"] for r in c.get("relations", [])
            ],
        }  # fmt: skip
        await connection.execute(
            "UPDATE ingestion_runs SET refresh_state = 'carried', refresh = %s WHERE run_id = %s",
            (Jsonb(json.loads(json.dumps(record, default=str))), new["run_id"]),
        )
        if was_accepted:
            # What the run of the accepted version still owed of what this refresh
            # reanalyses is displaced by this carry: that work is now this run's. Work
            # outside it stays the accepted run's. A comparison with an older
            # publication, not the accepted one, displaces nothing (I-10, C-4,
            # I-10-B1.5).
            from relay.ingest import refresh_flow

            reanalysed = refresh_flow.reanalysis_scope({**new, "refresh": record})
            selectors = refresh_flow.as_selectors(
                reanalysed["components"], refresh_flow.root_files(new)
            )
            # `--full` bounded by nothing, or by `.`, is the whole run (I-10-B3.11).
            whole = bool(asked.get("full")) and (
                not asked.get("scope") or "." in asked.get("scope", [])
            )
            earlier = await runs.read_in(connection, str(accepted["run_id"]))
            paths = tuple(each["path"] for each in (earlier or {}).get("rows", []))
            outstanding = await (
                await connection.execute(
                    "SELECT operation_id, selection FROM ingest_operations WHERE run_id = %s "
                    "AND state IN ('requested', 'owed', 'bound', 'kept')",
                    (accepted["run_id"],),
                )
            ).fetchall()
            displaced = [
                each["operation_id"]
                for each in outstanding
                if displaces(selectors, whole, each["selection"], paths)
            ]
            await connection.execute(
                "UPDATE ingest_operations SET state = 'superseded', superseded_by = %s, why = %s, "
                "updated_at = clock_timestamp() WHERE operation_id = ANY(%s)",
                (new["run_id"], f"refresh {run} reanalyses what it covers", displaced),
            )
        await append_event(
            connection, new["project_id"], "ingest.refresh.carried", subject_id=run,
            payload={"run": run, "baseline": baseline, "carried": carried},
        )  # fmt: skip
    return {
        "run": run,
        "carried": carried,
        **_summary(compared),
        "baseline": baseline,
        "replayed": False,
    }


def _summary(compared: dict[str, Any]) -> dict[str, Any]:
    return {
        "changed": compared["changed"],
        "stale": sorted(c for c, v in compared["claims"].items() if v["state"] == STALE),
        "unknown": sorted(c for c, v in compared["claims"].items() if v["state"] == UNKNOWN),
        "affected_components": compared["affected_components"],
        "wide": compared["wide"],
    }


async def reconcile(
    pool: Pool, displaced: str, asked: runs.Asked, *, environ_project: str | None = None,
    by: str = "relay: refresh",
) -> dict[str, Any]:  # fmt: skip
    """A refresh whose baseline was displaced, made again from the version accepted now,
    onto the same snapshot: so the owner's later word is what is carried. Nothing of the
    displaced run is reused; it, its plan and its charges stay as they were and remain
    its own (I-8-R2.1, I-8-R3.3)."""
    found = await runs.read(pool, displaced)
    if found is None or found["refreshes"] is None:
        raise Refused(f"{displaced} is not a refresh run")
    async with pool.connection() as connection:
        accepted = await theory.accepted_of(connection, found["project_id"])
        published = await (
            await connection.execute(
                "SELECT outcome FROM ingest_refresh_operations WHERE run_id = %s AND kind = 'publish'",
                (found["run_id"],),
            )
        ).fetchone()
    if accepted is None or accepted["theory_id"] == found["refreshes"]:
        raise Refused(
            f"refresh run {displaced} was not displaced: the version it refreshes is accepted"
        )
    if published is None or (published["outcome"] or {}).get("state") != "baseline_displaced":
        raise Refused(f"refresh run {displaced} has not been refused as displaced: resume it first")
    # As the displaced run was pinned: its uncommitted files or not, its limits and its
    # sensitive-file rules; and onto its snapshot, path for path (I-8-B1.11). And of its
    # project: a checkout of another is refused before anything is pinned (I-8-B3.4).
    configuration = found["configuration"]
    asked = dataclasses.replace(
        asked, project=found["project_id"], scopes=tuple(configuration["scopes"]), include_dirty=configuration["include_dirty"],
        limits=inventory.Limits(**configuration["limits"]), sensitive=tuple(configuration["sensitive"]),
    )  # fmt: skip
    same = accepted["content"]["snapshot"]["commit"] == found["commit_hash"]
    earlier = found.get("refresh_asked") or {}
    done = await start(
        pool, asked, full=same or bool(earlier.get("full")), environ_project=environ_project, by=by,
        scope=tuple(earlier.get("scope") or ()), expect=found,
    )  # fmt: skip
    async with pool.connection() as connection:
        await connection.execute(
            "UPDATE ingestion_runs SET reconciles = %s WHERE run_id = %s",
            (found["run_id"], uuid.UUID(done["run"])),
        )
    return {**done, "reconciles": displaced}


async def live(
    connection: Connection, accepted: dict[str, Any], head: str | None, why_not_read: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    """What the accepted theory's snapshot would make stale or doubtful if it were
    refreshed to the trunk as observed: the same comparison as a refresh, from Git's
    objects, recording nothing. Unknown, and why, where it cannot be said (I-8-R1.8,
    I-8-R2.7)."""
    content = accepted["content"]
    snapshot = content["snapshot"]["commit"]
    said = {"theory": str(accepted["theory_id"]), "version": accepted["version"],
            "snapshot": snapshot, "observed_head": head}  # fmt: skip
    if head is None:
        return {**said, "state": "unknown", "why": why_not_read or "the trunk could not be read"}
    inputs = await _inputs(connection, accepted)
    base = inputs["base"]
    if base["include_dirty"]:
        return {**said, "state": "unknown",
                "why": "the theory's snapshot holds uncommitted files: what changed since cannot be said from commits"}  # fmt: skip
    if head == snapshot:
        return {**said, "state": "current", "changed": {}, "stale": [], "unknown": []}
    root = Path(base["root"])
    try:
        listed = await asyncio.to_thread(
            git._run, root, "ls-tree", "-r", "-z", "-l", "--full-tree", head
        )
    except git.GitFailed:
        return {
            **said,
            "state": "unknown",
            "why": f"the objects of {head[:12]} are not available here",
        }
    # The head's own sensitive-file rules, with those the snapshot was taken under: a
    # path that is sensitive at the head is not read, cited or named (I-8-B1.5).
    try:
        written = await asyncio.to_thread(git._run, root, "show", f"{head}:{inventory.RULES}")
        added = tuple(
            line.strip() for line in written.decode("utf-8", "replace").splitlines()
            if line.strip() and not line.startswith("#")
        )  # fmt: skip
    except git.GitFailed:
        added = ()
    sensitive = (*base["configuration"]["sensitive"], *added)
    rows = []
    restricted: list[str] = []
    for entry in listed.decode("utf-8", "surrogateescape").split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        mode, kind, oid, size = meta.split()
        by_path = classify.of_path(path)
        hidden = inventory.is_sensitive(path, sensitive)
        if hidden:
            restricted.append(path)
        rows.append({
            "path": path, "version": inventory.COMMIT, "content": f"git:{oid}",
            "state": "metadata only" if hidden or kind != "blob" or mode == "120000" else "classified",
            "reason": "it matches the project's sensitive-file rules: not read" if hidden else None,
            "kind": "submodule" if kind != "blob" else "symlink" if mode == "120000" else by_path.kind,
            "language": by_path.language, "decided_by": by_path.by,
            "size": None if size == "-" else int(size), "link_target": None,
        })  # fmt: skip
    observed = {"run_id": None, "root": str(root), "commit_hash": head, "rows": rows, "gaps": [],
                "configuration": base["configuration"], "forgotten_at": None, "project_id": base["project_id"]}  # fmt: skip
    try:
        compared = await compare(connection, base, observed, content, inputs["given"], inputs["origins"],
                                 inputs["outstanding"])  # fmt: skip
    except git.GitFailed:
        return {
            **said,
            "state": "unknown",
            "why": f"the objects of {head[:12]} are not available here",
        }
    summary = _summary(compared)
    state = "stale" if summary["stale"] else "unknown" if summary["unknown"] else "current"
    # Which paths are sensitive at the head: for a reader deciding what it may name. Never
    # shown as they are.
    return {**said, "state": state, **summary, "restricted_at_head": sorted(restricted)}
