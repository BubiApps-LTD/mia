# SPDX-License-Identifier: AGPL-3.0-only

"""Compaction and retention of the raw lake (P1.15; V-01, V-08).

**Compaction** (on by default, ``mia compact``): for every source, stream, account and *closed* month, the
live Parquet files of the complete pulls of that month (and an earlier compaction file of it) are merged
into one new file ``month=<YYYY-MM>/compact=<at>-<uuid>.parquet``. Every row is kept with its provenance
columns (``pull_id``, ``pulled_at``, ``source_revision``…), so the ``raw`` views, ``core`` and ``hist`` are
the same before and after. The merged file is a new object listed by a compaction record, committed before
the replaced files stop being live. The replaced files stay on disk: an existing warehouse and every
published generation read them through ``raw`` views with explicit paths. ``release_replaced`` deletes
them once no reader names them any more (``mia.warehouse.raw.lake_files_in_use``); the daily maintenance
job (``mia.lake.maintenance``), ``mia compact`` and ``mia rebuild-warehouse`` call it. ``sweep`` never does.
Raw rows are never rewritten in place (V-01). Truncated pulls are never merged: they are never published.

A month is closed when its last day plus the stream's close window lies before today: its restatement
window (``close_after_days``) but never less than ``DEFAULT_CLOSE_DAYS`` (P11.30). A pull that arrives
later for a closed month (a deep reconcile) writes its own file; the next compaction merges it with the
month's compaction file.

**Open months** (P11.31, ADR-0040): a month that has not closed is merged the same way only when it has
more than ``open_threshold`` live files (``OPEN_MONTH_FILE_THRESHOLD``): a source that rewrites the current
and the previous month daily (Google Play report files, one pull per new object generation) would otherwise
grow one file per object a day until the month closes. The new file replaces the month's earlier compaction
file and the newer pull files; every row and provenance column is kept, and ``versions`` never thins an open
month, because its versions can still change. Below the threshold an open month is left as written.

**Versions** (``mia compact --versions``, optional): additionally drops, in closed months, the rows of
versions that are never visible at any ``as_of`` instant: versions that never won their unit (scope for
``replace_scope``, key for ``keyed_upsert``) under the stream's replacement rule, such as a stale
out-of-order download. Intervals of the kept versions and ``core`` do not change (ADR-0026). ``append``
streams keep every row. A pull is judged only against the pulls of the same month (a subset can only make
a version look visible, never invisible), a pull with an ``unchanged`` re-pull keeps all its rows, and a
stream without a declared rule is left alone. Pulls that lost rows are named in the record and are never
an ``unchanged`` baseline again.

**Retention** (V-01 exception): ``apply_retention`` deletes the live files of whole months older than the
setting (deep mode Firebase events: ``retention.deep_mode_months``, default 25) after committing a
retention record that names the setting, months, files and counts, never content (``meta.retention_log``).
Files of those months that a compaction replaced earlier go with the next ``release_replaced``.

Only the writer process runs these (T-01).
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from mia.connectors.base.spec import ReplacementSpec
from mia.lake.barrier import publishing
from mia.lake.manifest import (
    MANIFEST_DIR,
    RETENTION_DIR,
    CompactionRecord,
    LakeFile,
    LakeIndex,
    RetentionRecord,
)
from mia.lake.replacement import RULES, resolve
from mia.lake.writer import COMPRESSION, FOLDER_MODE, LakeWriter, commit_file, fsync_dir, sha256_file

DEFAULT_CLOSE_DAYS: Final = 31
OPEN_MONTH_FILE_THRESHOLD: Final = 64
"""An open month partition with more live files than this is merged before it closes (P11.31, ADR-0040)."""
DEEP_MODE_STREAMS: Final = frozenset({("bigquery_bridge", "events")})
"""Deep mode Firebase events (C-07, BigQuery bridge): the streams ``retention.deep_mode_months`` covers."""
_STAMP: Final = "%Y%m%dT%H%M%S%fZ"

StreamId = tuple[str, str]


@dataclass(frozen=True)
class VersionRule:
    """How ``--versions`` tells the units of a stream apart (its declared replacement rule, V-02)."""

    mode: str
    scope: tuple[str, ...] = ()
    """``replace_scope``: the scope columns (e.g. ``account_id``, ``source_date``)."""
    key: tuple[str, ...] = ()
    """``keyed_upsert``: the key columns."""
    revision: bool = True
    """Order versions by the rows' ``source_revision`` first; False: by ``pulled_at`` only."""

    def __post_init__(self) -> None:
        if self.mode not in RULES:
            raise ValueError(f"unknown replacement rule {self.mode!r}")


def rule_from_spec(spec: ReplacementSpec) -> VersionRule:
    """The ``--versions`` rule of a stream declaration (``account`` is the ``account_id`` column)."""
    columns = tuple("account_id" if c == "account" else c for c in spec.scope)
    revision = spec.source_revision is not None
    if spec.mode.value == "keyed_upsert":
        return VersionRule("keyed_upsert", key=columns, revision=revision)
    return VersionRule(spec.mode.value, scope=columns, revision=revision)


def month_closed(month: str, today: date, close_after_days: int) -> bool:
    year, mon = (int(x) for x in month.split("-"))
    first_next = date(year + mon // 12, mon % 12 + 1, 1)
    return first_next - timedelta(days=1) + timedelta(days=close_after_days) < today


@dataclass(frozen=True)
class CompactionReport:
    compacted: tuple[CompactionRecord, ...]
    open_months: int
    """Month partitions left alone because their window has not closed yet (and they are not above the
    open-month file threshold)."""
    files_before: int
    files_after: int
    unruled: tuple[StreamId, ...] = field(default=())
    """Streams ``--versions`` left alone because no replacement rule is declared for them."""


@dataclass(frozen=True)
class _Pull:
    """A ``ScopedPull`` for ``resolve``: one pull's rows of one scope; a row value is its row indices."""

    pull_id: str
    scope: Hashable
    source_revision: Any
    pulled_at: datetime
    complete: bool
    rows: tuple[tuple[Hashable, Hashable], ...]


def never_visible(table: pa.Table, rule: VersionRule, protected: frozenset[str]) -> set[int]:
    """Row indices of versions that never win their unit; rows of ``protected`` pulls are never listed."""
    if rule.mode == "append" or table.num_rows == 0:
        return set()
    needed = ("pull_id", "pulled_at", "source_revision", *rule.scope, *rule.key)
    if any(c not in table.column_names for c in needed):
        return set()
    cols: dict[str, list[Any]] = {c: table.column(c).to_pylist() for c in dict.fromkeys(needed)}
    groups: dict[tuple[str, tuple[Any, ...]], dict[Hashable, list[int]]] = defaultdict(
        lambda: defaultdict(list)
    )
    revs: dict[tuple[str, tuple[Any, ...]], set[Any]] = defaultdict(set)
    pulled: dict[str, datetime] = {}
    for i in range(table.num_rows):
        pid: str = cols["pull_id"][i]
        unit = (pid, tuple(cols[c][i] for c in rule.scope))
        key: Hashable = tuple(cols[c][i] for c in rule.key) if rule.mode == "keyed_upsert" else i
        groups[unit][key].append(i)
        revs[unit].add(cols["source_revision"][i])
        pulled[pid] = cols["pulled_at"][i]
    pulls = []
    owner: dict[str, str] = {}  # resolve takes one scope per pull: one entry per (pull, scope)
    for n, (unit, rows) in enumerate(groups.items()):
        if len(revs[unit]) != 1:  # several revisions in one pull's scope: not modelled, kept in full
            continue
        pid, scope = unit
        entry = f"{pid}\x00{n:012d}"  # sorts like the pull id itself: precedence ties break the same way
        owner[entry] = pid
        pulls.append(
            _Pull(
                pull_id=entry,
                scope=scope,
                source_revision=next(iter(revs[unit])) if rule.revision else None,
                pulled_at=pulled[pid],
                complete=True,
                rows=tuple((k, tuple(idx)) for k, idx in rows.items()),
            )
        )
    resolution = resolve(rule.mode, pulls, None)
    drop: set[int] = set()
    for v in resolution.versions:
        if v.valid_from is None and owner[v.pull_id] not in protected:
            drop.update(v.value)
    return drop


class Compactor:
    def __init__(
        self,
        lake: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
        close_after_days: Mapping[StreamId, int] | None = None,
        open_threshold: int = OPEN_MONTH_FILE_THRESHOLD,
    ) -> None:
        if open_threshold < 1:
            raise ValueError("open_threshold must be at least 1")
        self.lake = lake
        self._clock = clock
        self._new_id = new_id
        self._close_after = dict(close_after_days or {})
        self._open_threshold = open_threshold

    def compact(
        self, *, versions: bool = False, rules: Mapping[StreamId, VersionRule] | None = None
    ) -> CompactionReport:
        rules = dict(rules or {})
        index = LakeIndex.read(self.lake)
        files_before = len(index.live_files())
        now = self._clock().astimezone(UTC)
        today = now.date()

        # (source, stream, account, month) -> live files of complete pulls and of earlier compactions
        groups: dict[tuple[str, str, str, str], list[tuple[LakeFile, tuple[str, ...]]]] = defaultdict(list)
        for r in index.pulls:
            if r.complete:
                for f in index.live_pull_files(r):
                    groups[(r.source, r.stream, r.account_id, f.month)].append((f, (r.pull_id,)))
        for c in index.live_compactions():
            groups[(c.source, c.stream, c.account_id, c.month)].append((c.file, c.pull_ids))
        # a holder with a complete ``unchanged`` re-pull keeps all its rows under ``versions``
        protected = frozenset(r.same_as for r in index.pulls if r.complete and r.same_as is not None)

        done: list[CompactionRecord] = []
        open_months = 0
        unruled: set[StreamId] = set()
        for (source, stream, account, month), members in sorted(groups.items()):
            # never shorter than DEFAULT_CLOSE_DAYS: a source may rewrite the current and previous month even
            # when it declares no restatement window (Google Play ``stats_*``, P11.30)
            close_after = max(self._close_after.get((source, stream), DEFAULT_CLOSE_DAYS), DEFAULT_CLOSE_DAYS)
            closed = month_closed(month, today, close_after)
            if not closed and len(members) <= self._open_threshold:
                open_months += 1
                continue
            # an open month above the threshold keeps every version: they can still change (P11.31)
            thin = versions and closed
            rule = rules.get((source, stream)) if thin else None
            if thin and rule is None:
                unruled.add((source, stream))
            if len(members) < 2 and rule is None:
                continue
            members.sort(key=lambda m: m[0].path)
            table = self._read([m[0] for m in members])
            drop = never_visible(table, rule, protected) if rule is not None else set()
            if len(members) < 2 and not drop:
                continue
            record = self._merge(source, stream, account, month, members, table, drop, thin, now)
            done.append(record)
        files_after = len(LakeIndex.read(self.lake).live_files())
        return CompactionReport(tuple(done), open_months, files_before, files_after, tuple(sorted(unruled)))

    # -- internals ------------------------------------------------------------------------------------------

    def _read(self, files: Iterable[LakeFile]) -> pa.Table:
        tables = [pq.read_table(f.absolute(self.lake)) for f in files]
        merged = pa.concat_tables(tables, promote_options="permissive")
        return merged.sort_by([("pulled_at", "ascending"), ("pull_id", "ascending")])

    def _merge(
        self,
        source: str,
        stream: str,
        account: str,
        month: str,
        members: list[tuple[LakeFile, tuple[str, ...]]],
        table: pa.Table,
        drop: set[int],
        versions: bool,
        now: datetime,
    ) -> CompactionRecord:
        pull_ids = sorted({p for _, ids in members for p in ids})
        if drop:
            dropped_pulls: list[str] = table.column("pull_id").take(sorted(drop)).to_pylist()  # type: ignore[assignment]
            mask = pa.array([i not in drop for i in range(table.num_rows)])
            table = table.filter(mask)
            thinned = tuple(sorted(set(dropped_pulls)))
        else:
            thinned = ()
        compaction_id = self._new_id()
        name = f"compact={now.strftime(_STAMP)}-{compaction_id}"
        partition = LakeWriter._partition(source, stream, account)
        folder = self.lake / partition / f"month={month}"
        final = folder / f"{name}.parquet"
        tmp = folder / f".{final.name}.tmp"
        try:
            pq.write_table(table, tmp, compression=COMPRESSION)
            commit_file(tmp, final)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        record = CompactionRecord(
            compaction_id=compaction_id,
            source=source,
            stream=stream,
            account_id=account,
            month=month,
            compacted_at=now,
            file=LakeFile(
                path=final.relative_to(self.lake).as_posix(),
                month=month,
                rows=table.num_rows,
                bytes=final.stat().st_size,
                sha256=sha256_file(final),
            ),
            replaces=tuple(m[0].path for m in members),
            pull_ids=tuple(pull_ids),
            versions=versions,
            dropped_rows=len(drop),
            thinned=thinned,
        )
        try:
            with publishing(self.lake.parent):  # P10.05: never half-committed in a backup snapshot
                _commit_json(self.lake / MANIFEST_DIR / partition, name, record.to_json())
        except BaseException:
            final.unlink(missing_ok=True)  # never listed: not part of the lake
            raise
        fsync_dir(folder)  # the replaced files stay until ``release_replaced``: readers may still name them
        return record


def release_replaced(lake: Path, in_use: Collection[Path]) -> list[Path]:
    """Delete the files a committed compaction replaced, except those a reader still names.

    ``in_use`` holds the lake files the warehouse and the published generations read
    (``mia.warehouse.raw.lake_files_in_use``); a caller that cannot tell must not call this.
    """
    with publishing(lake.parent):  # P10.05: no file disappears while a backup snapshot pins the lake
        index = LakeIndex.read(lake)
        live = {f.path for f in index.live_files()}
        keep = {p.resolve() for p in in_use}
        released = []
        for rel in sorted(index.superseded() - live):
            path = lake / rel
            if path.exists() and path.resolve() not in keep:
                path.unlink()
                released.append(path)
        for folder in sorted({p.parent for p in released}):
            fsync_dir(folder)
    return released


def _commit_json(folder: Path, name: str, data: dict[str, Any]) -> Path:
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    final = folder / f"{name}.json"
    tmp = folder / f".{final.name}.tmp"
    tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    try:
        commit_file(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return final


def retention_cutoff(today: date, months: int) -> date:
    """``today`` minus ``months`` calendar months (the day clamped to the month's length)."""
    total = today.year * 12 + today.month - 1 - months
    year, mon = divmod(total, 12)
    mon += 1
    first_next = date(year + mon // 12, mon % 12 + 1, 1)
    return date(year, mon, min(today.day, (first_next - timedelta(days=1)).day))


def _month_end(month: str) -> date:
    year, mon = (int(x) for x in month.split("-"))
    return date(year + mon // 12, mon % 12 + 1, 1) - timedelta(days=1)


def apply_retention(
    lake: Path,
    streams: Iterable[StreamId],
    months: int,
    *,
    setting: str,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> list[RetentionRecord]:
    """Delete the live files of ``streams`` in whole months that ended before ``months`` months ago.

    One record per source, stream and account is committed to ``_retention/`` before its files are
    deleted; it names the setting, months, files and counts and contains no row content (V-01).
    """
    if months < 1:
        raise ValueError("retention keeps at least one month")
    wanted = set(streams)
    now = clock().astimezone(UTC)
    cutoff = retention_cutoff(now.date(), months)
    index = LakeIndex.read(lake)
    expired: dict[tuple[str, str, str], list[LakeFile]] = defaultdict(list)
    for r in index.pulls:
        if (r.source, r.stream) in wanted:
            for f in index.live_pull_files(r):
                if _month_end(f.month) < cutoff:
                    expired[(r.source, r.stream, r.account_id)].append(f)
    for c in index.live_compactions():
        if (c.source, c.stream) in wanted and _month_end(c.month) < cutoff:
            expired[(c.source, c.stream, c.account_id)].append(c.file)
    records = []
    for (source, stream, account), files in sorted(expired.items()):
        files.sort(key=lambda f: f.path)
        record = RetentionRecord(
            retention_id=new_id(),
            at=now,
            reason="retention",
            setting=setting,
            months_kept=months,
            source=source,
            stream=stream,
            account_id=account,
            months=tuple(sorted({f.month for f in files})),
            files=tuple(f.path for f in files),
            rows=sum(f.rows for f in files),
            bytes=sum(f.bytes for f in files),
        )
        name = f"retention={now.strftime(_STAMP)}-{record.retention_id}"
        with publishing(lake.parent):  # P10.05: the record and its deletions land on one side of a backup
            _commit_json(lake / RETENTION_DIR, name, record.to_json())
            for f in files:
                f.absolute(lake).unlink(missing_ok=True)
        records.append(record)
    return records
