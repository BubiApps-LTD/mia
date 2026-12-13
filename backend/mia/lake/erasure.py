# SPDX-License-Identifier: AGPL-3.0-only

"""Personal data erasure, ``mia purge --user-key`` (P7.09; the V-01 exception, ADR-0023).

``purge_user`` removes every record of one person from the data folder:

1. **Identity.** The warehouse is rebuilt from the lake (this also refuses while the writer holds
   ``mia.duckdb``, T-01, before anything changed). The erased ids are the user key, its RevenueCat aliases
   (``link.user_alias``, relation ``alias``: the same customer; a ``transfer`` is another person and is not
   followed) and the ids ``link.user_identity`` pairs with them: every id reported on one record with
   one of them, plus the other ids of a record whose own id (side A) was found that way, on either side of
   a pair (an AppsFlyer ID RevenueCat reports brings the IDFV AppsFlyer reports with it). Nothing beyond the
   source-reported links is followed: no similar, case-folded or co-located ids (V-07).
2. **Suppression list.** The ids go, as salted hashes, into ``<data dir>/erasure/suppression.json``
   (``mia.lake.suppression``) before the lake changes: the lake writer drops a re-pulled row that carries
   one (and adds the ids a later pull is the first to report linked to one through the same source-reported
   links, P17 review R0-2), and ``reapply_suppression`` erases them again after a restore of an older backup.
   Steps 1 and 2 run under ``erasure_lock``: they wait for every running pull, so the link scan sees its
   rows, and no pull starts until the ids are on the list (P17 review r2).
3. **Lake.** Every live file with a row that holds one of the ids (at any depth, exactly or as a JSON
   string) is rewritten without those rows as a new file listed by an erasure record
   (``_retention/erasure=…json``, ``mia.lake.manifest.ErasureRecord``), committed before the old files are
   deleted. Files no record keeps live (a compaction replaced them) that hold such a row are deleted.
4. **Derived data.** The warehouse is rebuilt from the rewritten lake and published as a new generation;
   every older generation is deleted. ``meta.retention_log`` gets one ``erasure`` row: counts and months,
   never an id or erased content.
5. **Caches, evidence and logs.** Everything under ``tmp/`` (query spill files and caches) is deleted. The
   text surfaces, the files under ``logs/`` and ``exports/`` and the MCP call audit (``mcp_calls``, the
   agent's arguments and the evidence it was shown) and the saved write proposals (``action_proposals``: the
   rationale and the evidence snapshots, P9.01), get every erased id
   and every value found only in erased rows (at least ``MIN_DERIVED`` characters) replaced by ``[erased]``;
   a word whose hash is on the suppression list is replaced too. ``state.sqlite`` is updated with
   ``secure_delete``. In-memory caches (MCP result pages, the panel log buffer) belong to the service
   process: ``purge_user`` and ``reapply_suppression`` hold the service lock exclusive
   (``mia.lake.barrier.offline``) and refuse before anything changed while the service runs, so those
   caches are gone already and a service started meanwhile waits until the erasure is complete.
6. **From MCP (P17.30).** ``person_purge`` asks the human on MIA's confirm page; the page runs
   ``purge_user_in_service`` in the service process, the writer (T-01), under the warehouse refresh lock: the
   same steps, then the service's in-memory caches are dropped (``forget``) instead of a stopped service.
7. **Owed by a pull (P17 review r2).** A pull that links an id to an erased person puts it on the list and
   owes the erasure of the rows the lake already held of it (``mia.lake.suppression.owe_erasure``).
   ``erase_pending_in_service`` runs it in the service's publisher thread: the same steps as 6, seeded with
   those ids (an id this process no longer knows is found by its hash in the lake under ``erasure_lock``, so
   no pull commits a row of it after that scan, P17.36), also following the source-reported links of every
   lake file of a linked stream (``lake_links``), with the setting ``identity link reported after an
   erasure``. The owed hashes go on the list with the ids, and every step runs even when no seed is left in
   the lake (a run killed after its lake step is finished after a restart; an owed hash no seed resolves is
   scrubbed as a whole id by its hash, ``scrub_text`` ``whole``, P17.35; after a restart every listed hash
   the run does not know as text is, too, so an id the killed run linked transitively and erased from the
   lake is still found in the saved evidence, P17.42); the hashes leave ``pending.json`` only after all
   steps.

The same key in two sources is treated as the same person: the purge errs on erasing more. A request that
finds nothing is still logged. ``make_store`` binds the ``erasure:test`` gate to this module.
"""

import bisect
import json
import os
import re
import shutil
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import Engine, select, update

from mia.lake.barrier import building, offline, publishing
from mia.lake.manifest import RETENTION_DIR, ErasureRecord, LakeFile, LakeIndex, Rewrite
from mia.lake.suppression import (
    IDENTITY_LINKS,
    IdentityLink,
    add_suppression,
    erasure_lock,
    hashed_values,
    id_hash,
    link_columns,
    linked_elsewhere,
    load_pending,
    load_suppression,
    matching_rows,
    pending_ids,
    row_values,
    settle_pending,
)
from mia.lake.writer import COMPRESSION, LakeWriter, commit_file, fsync_dir, sha256_file

if TYPE_CHECKING:
    from mia.state.generations import GenerationStore

PURGE_SETTING: Final = "mia purge --user-key"
RESTORE_SETTING: Final = "erasure suppression list"
LINK_SETTING: Final = "identity link reported after an erasure"
"""The setting of an erasure a pull owed (``erase_pending_in_service``, P17 review r2)."""
SCRUBBED: Final = "[erased]"
MIN_DERIVED: Final = 6
"""Values found only in erased rows are scrubbed from text when at least this long (ids, payloads)."""
TEXT_FOLDERS: Final = ("logs", "exports")
CACHE_FOLDER: Final = "tmp"
_STAMP: Final = "%Y%m%dT%H%M%S%fZ"
_TOKEN: Final = re.compile(r"[^\s,;'\"()\[\]{}<>=|]+")
_ID_CHARS: Final = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
"""The characters a mark never borders on (``scrub_text``): an id is replaced only as a whole id."""
MAX_WHOLE_ID: Final = 256
"""The longest id ``scrub_text`` finds by its hash alone at any position (``whole``, P17.35)."""
_ALIAS_ROUNDS: Final = 50


# --- identity ----------------------------------------------------------------------------------------------


def _usable(value: object) -> bool:
    return isinstance(value, str) and value.strip("0-") != ""  # the all-zero ad id is no identity


def _relations(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute("SELECT table_schema || '.' || table_name FROM information_schema.tables").fetchall()
    return {r[0] for r in rows}


def linked_ids(warehouse: Path, seeds: Collection[str]) -> set[str]:
    """``seeds`` plus the ids the identity links tie to them (see the module docstring)."""
    ids = {s for s in seeds if _usable(s)}
    if not ids or not warehouse.exists():
        return ids
    with duckdb.connect(str(warehouse), read_only=True) as conn:
        known = _relations(conn)

        def aliases() -> None:
            if "link.user_alias" not in known:
                return
            for _ in range(_ALIAS_ROUNDS):
                rows = conn.execute(
                    "SELECT user_key, alias_key FROM link.user_alias WHERE relation = 'alias'"
                    " AND (list_contains(?, user_key) OR list_contains(?, alias_key))",
                    [sorted(ids), sorted(ids)],
                ).fetchall()
                found = {v for row in rows for v in row if _usable(v)} - ids
                if not found:
                    return
                ids.update(found)

        aliases()
        if "link.user_identity" in known:
            pairs = (
                "SELECT coalesce(value_a, ad_value_a) AS a,"
                " coalesce(value_b, personal_value_b, ad_value_b) AS b FROM link.user_identity"
            )
            rows = conn.execute(
                f"SELECT a, b FROM ({pairs}) WHERE list_contains(?, a) OR list_contains(?, b)",  # noqa: S608
                [sorted(ids), sorted(ids)],
            ).fetchall()
            found = ids | {v for row in rows for v in row if _usable(v)}
            # Every id found on either side may be the own id (side A) of another record: its other ids
            # are the same person's and are expanded now, before the purge deletes the linking records
            # (P7 review rx: an AppsFlyer ID found through RevenueCat brings its IDFV).
            found |= {
                b
                for (b,) in conn.execute(
                    f"SELECT b FROM ({pairs}) WHERE list_contains(?, a)",  # noqa: S608
                    [sorted(found)],
                ).fetchall()
                if _usable(b)
            }
            ids |= found
            aliases()
    return ids


# --- lake ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LakeErasure:
    record: ErasureRecord | None
    """None when nothing was erased and no record was asked for."""
    texts: frozenset[str] = field(default=frozenset())
    """The values to scrub from text surfaces: the ids and the values found only in erased rows."""


def _commit_json(folder: Path, name: str, data: dict[str, Any]) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    final = folder / f"{name}.json"
    tmp = folder / f".{final.name}.tmp"
    tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    try:
        commit_file(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _month_of(path: Path) -> str | None:
    for part in path.parts:
        if part.startswith("month="):
            return part.removeprefix("month=")
    return None


def erase_lake(
    lake: Path,
    ids: Collection[str],
    *,
    setting: str,
    always_record: bool,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> LakeErasure:
    """Rewrite the lake without the rows that hold one of ``ids``; one erasure record (V-01 exception)."""
    index = LakeIndex.read(lake)
    items: list[tuple[LakeFile, str, str, str, tuple[str, ...]]] = []
    for r in index.pulls:
        items += [(f, r.source, r.stream, r.account_id, (r.pull_id,)) for f in index.live_pull_files(r)]
    items += [(c.file, c.source, c.stream, c.account_id, c.pull_ids) for c in index.live_compactions()]
    live = {f.path for f, *_ in items}
    now = clock().astimezone(UTC)
    erasure_id = new_id()
    stamp = now.strftime(_STAMP)
    erased_values: set[str] = set()
    kept_values: set[str] = set()
    rewrites: list[Rewrite] = []
    deleted: list[str] = []
    doomed: list[Path] = []
    written: list[Path] = []
    months: set[str] = set()
    rows = size = 0
    guard = ExitStack()  # P10.05: the record and its deletions land on one side of a backup snapshot
    try:
        for f, source, stream, account, pull_ids in sorted(items, key=lambda i: i[0].path):
            path = f.absolute(lake)
            if not path.exists():
                continue
            table = pq.read_table(path)
            hit = matching_rows(table, ids)
            if not hit:
                continue
            erased_values |= row_values(table, hit)
            kept_values |= row_values(table, set(range(table.num_rows)) - hit)
            kept = table.filter(pa.array([i not in hit for i in range(table.num_rows)]))
            replacement = None
            if kept.num_rows:
                final = path.parent / f"erase={stamp}-{erasure_id}-{len(written):04d}.parquet"
                tmp = final.with_name(f".{final.name}.tmp")
                pq.write_table(kept, tmp, compression=COMPRESSION)
                commit_file(tmp, final)
                written.append(final)
                replacement = LakeFile(
                    path=final.relative_to(lake).as_posix(),
                    month=f.month,
                    rows=kept.num_rows,
                    bytes=final.stat().st_size,
                    sha256=sha256_file(final),
                )
            rewrites.append(Rewrite(f.path, replacement, source, stream, account, pull_ids, len(hit)))
            doomed.append(path)
            months.add(f.month)
            rows += len(hit)
            size += f.bytes
        fresh = {p.resolve() for p in written}
        for path in sorted(lake.rglob("*.parquet")) if lake.is_dir() else []:
            rel = path.relative_to(lake).as_posix()
            if rel in live or path.resolve() in fresh:
                continue
            table = pq.read_table(path)
            hit = matching_rows(table, ids)
            if hit:
                erased_values |= row_values(table, hit)
                deleted.append(rel)
                doomed.append(path)
                size += path.stat().st_size
                month = _month_of(path.relative_to(lake))
                if month:
                    months.add(month)
        record = None
        if rewrites or deleted or always_record:
            record = ErasureRecord(
                erasure_id=erasure_id,
                at=now,
                setting=setting,
                rewrites=tuple(rewrites),
                deleted=tuple(deleted),
                months=tuple(sorted(months)),
                rows=rows,
                bytes=size,
            )
            guard.enter_context(publishing(lake.parent))
            _commit_json(lake / RETENTION_DIR, f"erasure={stamp}-{erasure_id}", record.to_json())
    except BaseException:
        guard.close()
        for path in written:  # never listed: not part of the lake
            path.unlink(missing_ok=True)
        raise
    with guard:
        for path in doomed:
            path.unlink(missing_ok=True)
        for folder in sorted({p.parent for p in doomed}):
            fsync_dir(folder)
    derived = {v for v in erased_values - kept_values if len(v) >= MIN_DERIVED}
    return LakeErasure(record, frozenset({*ids, *derived}))


def lake_links(lake: Path, ids: Collection[str]) -> set[str]:
    """The ids the live files of every stream with a source-reported identity link (``IDENTITY_LINKS``) report
    linked to ``ids``, followed from row to row and file to file, without ``ids`` (P17 review round 1).

    Reads every such file's link columns, once per pass: the erasure a pull owes runs it in a worker thread
    under ``erasure_lock``, never a pull on the event loop (P17 review r2, P17F-r1-P17-04)."""
    index = LakeIndex.read(lake)

    def stored() -> Iterator[tuple[IdentityLink, pa.Table]]:
        for f in index.live_files():
            parts = Path(f.path).parts
            if len(parts) < 2 or not (parts[0].startswith("source=") and parts[1].startswith("stream=")):
                continue
            link = IDENTITY_LINKS.get((parts[0].removeprefix("source="), parts[1].removeprefix("stream=")))
            if link is None:
                continue
            path = f.absolute(lake)
            try:
                names = set(pq.read_schema(path).names)
                yield link, pq.read_table(path, columns=[c for c in link_columns(link) if c in names])
            except FileNotFoundError:  # gone since the index was read: no rows left
                continue

    return linked_elsewhere(stored, ids)


def recover_ids(lake: Path, hashes: Collection[str]) -> set[str]:
    """The values in the lake whose hash is suppressed: the erased ids a restored lake holds again."""
    found: set[str] = set()
    if not hashes or not lake.is_dir():
        return found
    for path in sorted(lake.rglob("*.parquet")):
        found |= hashed_values(pq.read_table(path), hashes)
    return found


# --- text surfaces -----------------------------------------------------------------------------------------


def _whole_spans(text: str, whole: Collection[str]) -> list[tuple[int, int]]:
    """The non-overlapping spans of ``text`` whose hash is in ``whole`` and that a mark of the same id would
    match (no id character on either side), longest first; at most ``MAX_WHOLE_ID`` characters each."""
    starts = [i for i in range(len(text)) if i == 0 or text[i - 1] not in _ID_CHARS]
    ends = [j for j in range(1, len(text) + 1) if j == len(text) or text[j] not in _ID_CHARS]
    found = []
    for i in starts:
        for j in ends[bisect.bisect_right(ends, i) :]:
            if j - i > MAX_WHOLE_ID:
                break
            if id_hash(text[i:j]) in whole:
                found.append((i, j))
    chosen: list[tuple[int, int]] = []
    for i, j in sorted(found, key=lambda s: (s[0] - s[1], s[0])):
        if all(j <= a or i >= b for a, b in chosen):
            chosen.append((i, j))
    return sorted(chosen)


def scrub_text(
    text: str, marks: Collection[str], hashes: Collection[str] = (), *, whole: Collection[str] = ()
) -> str:
    """``text`` with every mark (as a whole id) and every suppressed word replaced by ``[erased]``.

    ``whole``: hashes of ids whose plain text is not known (an owed erasure after a restart, P17.35). Each
    is replaced as its mark would be, whatever characters it holds or borders on, unlike the per-word
    ``hashes`` that miss an id inside a longer word (``user:id``, ``id's``) or one with a separator."""
    if whole and text:
        spans = _whole_spans(text, set(whole))
        for i, j in reversed(spans):
            text = text[:i] + SCRUBBED + text[j:]
    wanted = sorted((m for m in marks if m), key=len, reverse=True)
    if wanted:
        pattern = re.compile(
            r"(?<![A-Za-z0-9_\-])(?:" + "|".join(re.escape(m) for m in wanted) + r")(?![A-Za-z0-9_\-])"
        )
        text = pattern.sub(SCRUBBED, text)
    if hashes:
        suppressed = set(hashes)

        def word(m: re.Match[str]) -> str:
            token = m.group(0)
            if id_hash(token) in suppressed or id_hash(token.strip(":.!?")) in suppressed:
                return SCRUBBED
            return token

        text = _TOKEN.sub(word, text)
    return text


def _scrub_files(folder: Path, scrub: Callable[[str], str]) -> int:
    changed = 0
    if not folder.is_dir():
        return changed
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # not a text file: MIA writes text logs and exports only
        clean = scrub(text)
        if clean == text:
            continue
        tmp = path.with_name(f".{path.name}.erasure.tmp")
        tmp.write_text(clean, encoding="utf-8")
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
        changed += 1
    return changed


def _scrub_audit(engine: Engine, scrub: Callable[[str], str]) -> int:
    from mia.state.schema import mcp_calls

    changed = 0
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA secure_delete = ON")
        rows = conn.execute(select(mcp_calls.c.call_id, mcp_calls.c.arguments, mcp_calls.c.error)).fetchall()
        for call_id, arguments, error in rows:
            clean_args = _scrub_json_text(arguments, scrub)
            clean_error = None if error is None else scrub(error)
            if clean_args != arguments or clean_error != error:
                conn.execute(
                    update(mcp_calls)
                    .where(mcp_calls.c.call_id == call_id)
                    .values(arguments=clean_args, error=clean_error)
                )
                changed += 1
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    return changed


def _scrub_json(value: Any, scrub: Callable[[str], str]) -> Any:
    """``value`` (parsed JSON) with every string scrubbed; keys and structure stay. A number is an id cell
    too (``_cell`` keeps int and float evidence as JSON numbers, P9.15): it is matched by its JSON text and,
    when it is a whole float, by its integer text, and a match turns the cell into the ``[erased]`` string."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, int | float) and not isinstance(value, bool):
        texts = {json.dumps(value)}
        if isinstance(value, float) and value.is_integer():
            texts.add(str(int(value)))
        if any(scrub(t) != t for t in texts):
            return SCRUBBED
        return value
    if isinstance(value, list):
        return [_scrub_json(v, scrub) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_json(v, scrub) for k, v in value.items()}
    return value


def _scrub_json_text(text: str, scrub: Callable[[str], str]) -> str:
    """A JSON document (the MCP audit's argument summary) scrubbed inside its parsed values and keys, so it
    stays valid JSON and a whole-id match never spans a value's closing quote (P17 review r1); text that is
    not JSON is scrubbed as text. Unchanged content is returned as it was."""
    try:
        parsed = json.loads(text)
    except ValueError:
        return scrub(text)

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {scrub(k): walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return _scrub_json(value, scrub)

    clean = walk(parsed)
    return text if clean == parsed else json.dumps(clean, ensure_ascii=False, sort_keys=True)


def _scrub_proposals(engine: Engine, scrub: Callable[[str], str]) -> int:
    """Scrub the saved write proposals: the agent's rationale and the evidence snapshots (P9.01). Each
    evidence string is scrubbed inside the parsed JSON, so the record stays valid JSON; the payload of the
    proposed actions is the approval's signed record and holds platform entities, not personal data."""
    from mia.actions.store import dumps
    from mia.state.schema import action_proposals

    changed = 0
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA secure_delete = ON")
        query = select(
            action_proposals.c.proposal_id, action_proposals.c.rationale, action_proposals.c.evidence
        )
        for proposal_id, rationale, evidence in conn.execute(query).fetchall():
            clean_rationale = scrub(rationale)
            try:
                parsed = json.loads(evidence)
            except ValueError:  # not JSON: scrub it as text
                clean_evidence = scrub(evidence)
            else:
                scrubbed = _scrub_json(parsed, scrub)
                clean_evidence = evidence if scrubbed == parsed else dumps(scrubbed)
            if clean_rationale != rationale or clean_evidence != evidence:
                conn.execute(
                    update(action_proposals)
                    .where(action_proposals.c.proposal_id == proposal_id)
                    .values(rationale=clean_rationale, evidence=clean_evidence)
                )
                changed += 1
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    return changed


def clear_cache(data_dir: Path) -> None:
    """Delete everything under ``tmp/``: spill files and caches, all regenerable."""
    folder = data_dir / CACHE_FOLDER
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink(missing_ok=True)


def scrub_surfaces(
    data_dir: Path,
    engine: Engine,
    marks: Collection[str],
    hashes: Collection[str],
    *,
    whole: Collection[str] = (),
) -> int:
    """Clear the caches and scrub logs, exports, the MCP audit and the saved proposals' rationale and
    evidence (``scrub_text``); returns the number of changed items."""
    wanted, suppressed, unknown = list(marks), frozenset(hashes), frozenset(whole)

    def scrub(text: str) -> str:
        return scrub_text(text, wanted, suppressed, whole=unknown)

    clear_cache(data_dir)
    changed = sum(_scrub_files(data_dir / name, scrub) for name in TEXT_FOLDERS)
    return changed + _scrub_audit(engine, scrub) + _scrub_proposals(engine, scrub)


# --- warehouse ----------------------------------------------------------------------------------------------


def _rebuild(data_dir: Path, engine: Engine) -> Path:
    from mia.datadir import WAREHOUSE_FILE
    from mia.state.action_log import applied_changes
    from mia.state.live_reads import live_reads
    from mia.state.projects import ProjectStore
    from mia.warehouse.catalog import catalog_dir, load_catalog
    from mia.warehouse.graph import load_models, models_dir
    from mia.warehouse.raw import rebuild_warehouse

    result = rebuild_warehouse(
        data_dir / "lake",
        data_dir / WAREHOUSE_FILE,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        ProjectStore(engine).snapshot(),
        actions=applied_changes(engine),
        live_reads=live_reads(engine),
    )
    return result.path


def _republish(data_dir: Path, engine: Engine, warehouse: Path) -> None:
    """Publish the rebuilt warehouse and delete every other generation: they hold the erased rows."""
    from mia.state.generations import GenerationStore
    from mia.warehouse.generations import publish_warehouse

    store = GenerationStore(engine)
    current = publish_warehouse(warehouse, data_dir, store)
    keep = current.path(data_dir).resolve()
    with publishing(data_dir):
        _drop_generations(data_dir, store, current.n, keep)


def _drop_generations(data_dir: Path, store: "GenerationStore", current: int, keep: Path) -> None:
    from mia.state.generations import PUBLISHED_DIR

    for generation in store.live():
        if generation.n != current:
            path = generation.path(data_dir)
            path.unlink(missing_ok=True)
            path.with_name(path.name + ".wal").unlink(missing_ok=True)
            store.mark_pruned(generation.n)
    published = data_dir / PUBLISHED_DIR
    for path in published.iterdir() if published.is_dir() else []:
        if path.is_file() and path.resolve() != keep:
            path.unlink(missing_ok=True)


# --- entry points -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PurgeReport:
    erasure_id: str | None
    ids: int
    """Number of erased ids (the user key and its linked ids); the ids themselves are never reported."""
    rows: int
    files: int
    texts_scrubbed: int


def _erase(
    data_dir: Path,
    engine: Engine,
    seeds: Collection[str],
    *,
    setting: str,
    always_record: bool,
    clock: Callable[[], datetime],
    new_id: Callable[[], str],
    follow_lake: bool = False,
    owed: Collection[str] = (),
    recover: Collection[str] = (),
) -> PurgeReport:
    """The erasure steps of the module docstring. ``owed``: hashes put on the list with the ids (an owed
    erasure's, which a kill may have left owed but not yet suppressed, P17 review r2). ``recover``: hashes
    whose ids are found again in the lake (``recover_ids``) and added to ``seeds`` under ``erasure_lock``, so
    a pull cannot commit a row of one between the scan and the list (P17.36). Every step after the
    list is safe to run again: a run with no id still rebuilds, republishes without the older generations
    and scrubs every word whose hash is suppressed, which finishes one that stopped after its lake step."""
    from mia.datadir import WAREHOUSE_FILE

    lake = data_dir / "lake"
    # P17 review r2: no pull runs from the link scan until the ids are on the list, so the scan sees every
    # running pull's rows (an alias it is the first to report) and every later pull drops the ids
    with erasure_lock(data_dir):
        with building(data_dir):  # P17 review r1: no other build replaces mia.duckdb before the link scan
            _rebuild(data_dir, engine)  # fresh identity links (T-01)
            if recover:  # under the lock: no pull commits a row of a recovered id after this scan (P17.36)
                seeds = set(seeds) | recover_ids(lake, recover)
            ids = linked_ids(data_dir / WAREHOUSE_FILE, seeds)
        if follow_lake and ids:  # an owed erasure (P17 review r2): the writer's links, in every account
            ids |= lake_links(lake, ids)
        wanted = {id_hash(i) for i in ids} | set(owed)
        hashes = add_suppression(data_dir, wanted, held=True) if wanted else load_suppression(data_dir)
    erased = erase_lake(lake, ids, setting=setting, always_record=always_record, clock=clock, new_id=new_id)
    LakeWriter(lake).sweep()  # waits for running pulls: their staged parts are no crash leftovers
    with building(data_dir):
        _republish(data_dir, engine, _rebuild(data_dir, engine))
    # P17.35: an owed hash whose id no run of this process knows (killed after its lake step, restarted) is
    # scrubbed as a whole id by its hash, as its plain id would be; the per-word hashes miss it in a word
    known = {id_hash(i) for i in ids}
    unknown = set(owed) - known
    if recover:  # P17.42: an owed id this process lost (a restart) may have taken transitively linked ids
        # onto the list in the killed run, rows erased and plain text gone: every listed hash it does not
        # know is scanned whole too, so an id such as alias C inside a URL is scrubbed like its owed seed
        unknown |= set(hashes) - known
    scrubbed = scrub_surfaces(data_dir, engine, erased.texts, hashes, whole=unknown)
    record = erased.record
    return PurgeReport(
        erasure_id=record.erasure_id if record else None,
        ids=len(ids),
        rows=record.rows if record else 0,
        files=len(record.rewrites) + len(record.deleted) if record else 0,
        texts_scrubbed=scrubbed,
    )


def purge_user(
    data_dir: Path,
    user_key: str,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> PurgeReport:
    """``mia purge --user-key``: erase every record of ``user_key`` and its linked ids (module docstring)."""
    from mia.state import open_state, state_path

    if not user_key or not _usable(user_key):
        raise ValueError("the user key is empty")
    with offline(data_dir):  # the service's in-memory caches cannot be erased: it must be stopped
        engine = open_state(state_path(data_dir))
        try:
            return _erase(
                data_dir, engine, {user_key}, setting=PURGE_SETTING, always_record=True, clock=clock,
                new_id=new_id,
            )  # fmt: skip
        finally:
            engine.dispose()


def purge_user_in_service(
    data_dir: Path,
    engine: Engine,
    user_key: str,
    *,
    lock: AbstractContextManager[Any] | None,
    forget: Callable[[], None],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> PurgeReport:
    """The confirmed ``person_purge`` job (P17.30): ``mia purge --user-key`` inside the running service.

    The same erasure as ``purge_user`` (module docstring), run in the writer process (T-01) after the human
    confirmed it on MIA's page. ``lock`` is the writer's warehouse refresh lock: no rebuild, compaction or
    retention runs meanwhile, so the erasure's own rebuilds may write ``mia.duckdb``. ``forget`` drops the
    service's in-memory copies the CLI purge finds gone with the stopped service (MCP result pages, the
    panel log buffer, the query worker's open generation); it runs even when the erasure fails part way."""
    if not user_key or not _usable(user_key):
        raise ValueError("the user key is empty")
    try:
        with lock if lock is not None else nullcontext():
            return _erase(
                data_dir, engine, {user_key}, setting=PURGE_SETTING, always_record=True, clock=clock,
                new_id=new_id,
            )  # fmt: skip
    finally:
        forget()


def erase_pending_in_service(
    data_dir: Path,
    engine: Engine,
    *,
    lock: AbstractContextManager[Any] | None,
    forget: Callable[[], None],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> PurgeReport | None:
    """The erasure a pull owes (P17 review r2): ``None`` at once when none is owed (one file check).

    A pull that linked an id to an erased person dropped that id's rows from its own data and put it on the
    list, but the lake may already hold rows of it, and of the ids the lake links to it, from earlier pulls
    (``mia.lake.suppression.owe_erasure``). This erases them as ``person_purge`` erases a person: the same
    steps (``purge_user_in_service``: under ``lock``, then ``forget``), seeded with the owed ids (known in
    this process, else found by their hash in the lake) and following the lake's source-reported links in
    every account too (``lake_links``). The service's publisher runs it in its worker thread every tick,
    never on the event loop; the ids it settles leave ``erasure/pending.json`` only after it succeeded.

    It runs every step even when no seed is found (P17 review r2, P17F-r2-erasure-restart): after a restart
    an owed id whose rows a killed run already erased from the lake has no row left to recover it from, but
    an older generation and the saved evidence may still hold it. The run puts the owed hashes on the list,
    republishes without the older generations and scrubs every suppressed word before it settles them."""
    if not load_pending(data_dir):
        return None
    ran = False
    try:
        with lock if lock is not None else nullcontext():
            owed = load_pending(data_dir)
            if not owed:  # another run settled them meanwhile
                return None
            known = pending_ids(owed)
            # linked before a restart: the ids are found again by their hash in the lake, under the
            # erasure lock (``_erase``), so a pull cannot commit one's first row after the scan (P17.36)
            missing = owed - known.keys()
            ran = True
            report = _erase(
                data_dir, engine, set(known.values()), setting=LINK_SETTING, always_record=False,
                clock=clock, new_id=new_id, follow_lake=True, owed=owed, recover=missing,
            )  # fmt: skip
            settle_pending(data_dir, owed)
            return report
    finally:
        if ran:
            forget()


def reapply_suppression(
    data_dir: Path,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> PurgeReport | None:
    """Erase the suppressed ids again after a restore ("suppress on restore"); None without a list.

    The restore (P10.05) keeps the union of the current list and the backup's list (and of the owed hashes),
    then calls this. The owed hashes seed it as well as the list's (P17.34): a backup taken after a pull owed
    an id's erasure and before it put the id on the list holds the hash only in ``pending.json``, so the
    restored list lacks it and no process remembers the id; it is found again by its hash in the lake.
    """
    from mia.state import open_state, state_path

    with offline(data_dir):  # as for a purge: the service must be stopped
        hashes = load_suppression(data_dir)
        owed = load_pending(data_dir)  # on the list too: this erases them (P17 review r2)
        if not hashes and not owed:
            return None
        engine = open_state(state_path(data_dir))
        try:
            seeds = recover_ids(data_dir / "lake", hashes | owed) | set(pending_ids(owed).values())
            report = _erase(
                data_dir, engine, seeds, setting=RESTORE_SETTING, always_record=False, clock=clock,
                new_id=new_id, follow_lake=bool(owed), owed=owed,
            )  # fmt: skip
            settle_pending(data_dir, owed)
            return report
        finally:
            engine.dispose()


# --- erasure:test binding ----------------------------------------------------------------------------------

_PROJECT: Final = "prj-erasure"
_AF_APP: Final = "id1500000001"
_RC_PROJECT: Final = "proj-erasure"
_DAY: Final = date(2026, 1, 5)
_T0: Final = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class DataFolderStore:
    """The ``erasure:test`` store over a real data folder.

    A record is an AppsFlyer raw install (``appsflyer_id`` = the device, ``customer_user_id`` = the user key,
    ``campaign`` = the payload); a link is a RevenueCat ``$idfv`` customer attribute, so both reach
    ``link.user_identity`` through the real models. Cache entries are files under ``tmp/``, log lines go to
    ``logs/mia.log`` and evidence is both an MCP audit row (``mcp_calls``) and a saved write proposal
    (``action_proposals``: the rationale and an evidence snapshot row, P9.01). A backup
    is a full ``mia backup`` archive and a restore is ``mia restore`` (P10.05).
    """

    def __init__(self, data_dir: Path) -> None:
        from mia.state import open_state, state_path
        from mia.state.projects import ProjectStore

        self.data_dir = data_dir
        for name in ("lake", "published", "tmp", "logs", "exports", "backups"):
            (data_dir / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        self._clock = _Clock()
        self._backups = 0
        engine = open_state(state_path(data_dir))
        try:
            store = ProjectStore(engine)
            store.create_project("Erasure", project_id=_PROJECT)
            store.add_app(_PROJECT, platform="ios", name="Erasure", bundle_id="com.example.erasure",
                          apple_adam_id="1500000001", app_id="app-erasure-ios")  # fmt: skip
            store.add_connection("conn-af", source="appsflyer", level="account", display_name="AF")
            store.bind(_PROJECT, "conn-af", "mmp_app", _AF_APP)
            store.add_connection(
                "conn-rc", source="revenuecat", level="project", display_name="RC", owner_project_id=_PROJECT
            )
            store.bind(_PROJECT, "conn-rc", "rc_project", _RC_PROJECT)
        finally:
            engine.dispose()

    def _engine(self) -> Engine:
        from mia.state import open_state, state_path

        return open_state(state_path(self.data_dir))

    def _pull(
        self, source: str, stream: str, account: str, schema: pa.Schema, rows: list[dict[str, Any]]
    ) -> None:
        from mia.lake.writer import PullMeta

        meta = PullMeta(source=source, stream=stream, account_id=account, api_version="v1",
                        window_start=_DAY, window_end=_DAY)  # fmt: skip
        filled = [{f.name: r.get(f.name) for f in schema} for r in rows]
        writer = LakeWriter(self.data_dir / "lake", clock=self._clock)
        writer.write_pull(meta, schema, [pa.RecordBatch.from_pylist(filled, schema=schema)])

    def _build(self) -> None:
        engine = self._engine()
        try:
            with building(self.data_dir):
                _republish(self.data_dir, engine, _rebuild(self.data_dir, engine))
        finally:
            engine.dispose()

    def ingest(self, records: Iterable[Any]) -> None:
        from mia.connectors.appsflyer.reports import RAW_SCHEMA

        base = {
            "source_date": _DAY,
            "source_tz": "UTC",
            "app_id": _AF_APP,
            "report": "installs_report",
            "install_time": _T0,
            "event_time": _T0,
            "platform": "ios",
            "media_source": "googleadwords_int",
        }
        rows = [
            {**base, "appsflyer_id": r.device_id, "customer_user_id": r.user_key, "campaign": r.payload}
            for r in records
        ]
        self._pull("appsflyer", "installs", _AF_APP, RAW_SCHEMA, rows)
        self._build()

    def link(self, user_key: str, device_id: str) -> None:
        from mia.connectors.revenuecat.connector import SCHEMAS

        row = {"customer_id": user_key, "name": "$idfv", "value": device_id, "updated_at": _T0}
        self._pull("revenuecat", "customer_attributes", _RC_PROJECT, SCHEMAS["customer_attributes"], [row])

    def remember(self, place: str, text: str) -> None:
        if place == "cache":
            folder = self.data_dir / CACHE_FOLDER / "query"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"result-{len(list(folder.iterdir()))}.txt").write_text(text, encoding="utf-8")
        elif place == "logs":
            with (self.data_dir / "logs" / "mia.log").open("a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        elif place == "evidence":
            from mia.mcp.audit import AuditLog

            engine = self._engine()
            try:
                audit = AuditLog(engine)
                audit.record(tool="sql", arguments={"evidence": text}, token_id=None, duration_ms=1)
                self._propose(engine, text)
            finally:
                engine.dispose()
        else:
            raise ValueError(f"unknown place {place!r}")

    def _propose(self, engine: Engine, text: str) -> None:
        from mia.state.schema import action_proposals

        snapshot = [{"label": "evidence", "sql": "SELECT 1", "columns": ["value"], "rows": [[text]]}]
        with engine.begin() as conn:
            n = len(conn.execute(select(action_proposals.c.proposal_id)).fetchall())
            conn.execute(
                action_proposals.insert().values(
                    proposal_id=f"prop_erasure_{n}", project_id=_PROJECT, token_id="tok-erasure",  # noqa: S106 - a token ID, not a secret
                    rationale=f"why: {text}", evidence=json.dumps(snapshot), created_at=_T0.isoformat(),
                    expires_at=_T0.isoformat(),
                )
            )  # fmt: skip

    def purge(self, user_key: str) -> None:
        purge_user(self.data_dir, user_key)

    def backup(self) -> object:
        """A full ``mia backup --out FILE`` archive (P10.05)."""
        from mia.backup import create_backup

        self._backups += 1
        return create_backup(self.data_dir, self.data_dir / "backups" / f"backup-{self._backups}.tar").path

    def restore(self, backup: object) -> None:
        """``mia restore``: the suppression list becomes the union, then ``reapply_suppression`` runs."""
        from mia.backup import restore_backup

        if not isinstance(backup, Path):
            raise TypeError("a backup of this store is an archive file")
        restore_backup(self.data_dir, backup)

    # -- what the gate inspects ------------------------------------------------------------------------------

    def _files_text(self, folder: Path) -> list[str]:
        out = []
        for path in sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []:
            if path.suffix == ".parquet":
                out += [json.dumps(r, default=str) for r in pq.read_table(path).to_pylist()]
            else:
                out.append(path.read_text(encoding="utf-8", errors="replace"))
        return out

    def _database_text(self, path: Path) -> list[str]:
        out = []
        with duckdb.connect(str(path), read_only=True) as conn:
            relations = conn.execute(
                "SELECT table_schema, table_name FROM information_schema.tables"
                " WHERE table_catalog = current_database()"
            ).fetchall()
            for schema, name in relations:
                rows = conn.execute(f'SELECT * FROM "{schema}"."{name}"').fetchall()  # noqa: S608 - catalog names
                out += [f"{schema}.{name}: {row}" for row in rows]
        return out

    def surfaces(self) -> dict[str, list[str]]:
        from mia.datadir import WAREHOUSE_FILE

        core: list[str] = []
        databases = [self.data_dir / WAREHOUSE_FILE, *sorted((self.data_dir / "published").glob("*.duckdb"))]
        for db in databases:
            if db.exists():
                core += self._database_text(db)
        engine = self._engine()
        try:
            from mia.state.schema import action_proposals, mcp_calls

            with engine.connect() as conn:
                calls = conn.execute(select(mcp_calls.c.arguments, mcp_calls.c.error)).fetchall()
                proposals = conn.execute(
                    select(action_proposals.c.rationale, action_proposals.c.evidence)
                ).fetchall()
            evidence = [f"{a} {e or ''}" for a, e in calls] + [f"{r} {e}" for r, e in proposals]
        finally:
            engine.dispose()
        return {
            "lake": self._files_text(self.data_dir / "lake"),
            "core": core,
            "cache": self._files_text(self.data_dir / CACHE_FOLDER),
            "evidence": evidence,
            "logs": self._files_text(self.data_dir / "logs") + self._files_text(self.data_dir / "exports"),
            "retention_log": self.retention_log(),
        }

    def retention_log(self) -> list[str]:
        from mia.datadir import WAREHOUSE_FILE

        path = self.data_dir / WAREHOUSE_FILE
        if not path.exists():
            return []
        with duckdb.connect(str(path), read_only=True) as conn:
            sql = "SELECT * FROM meta.retention_log ORDER BY deleted_at, retention_id"
            rows = conn.execute(sql).fetchall()
        return [str(r) for r in rows]


def make_store(data_dir: Path) -> DataFolderStore:
    """The ``erasure:test`` entry point: a real data folder under ``data_dir``."""
    return DataFolderStore(data_dir)


__all__ = [
    "LINK_SETTING",
    "MIN_DERIVED",
    "PURGE_SETTING",
    "RESTORE_SETTING",
    "SCRUBBED",
    "DataFolderStore",
    "LakeErasure",
    "PurgeReport",
    "clear_cache",
    "erase_lake",
    "erase_pending_in_service",
    "lake_links",
    "linked_ids",
    "make_store",
    "purge_user",
    "purge_user_in_service",
    "reapply_suppression",
    "recover_ids",
    "scrub_surfaces",
    "scrub_text",
]
