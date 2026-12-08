# SPDX-License-Identifier: AGPL-3.0-only

"""``meta.pulls`` and ``meta.retention_log`` from the lake records (P1.15; V-01, V-08).

Both tables are written from Python, from the write-once records of the lake (``mia.lake.manifest``), so a
rebuild from the lake yields the same rows (U-04, T-04):

- ``meta.pulls``: one row per pull record, every status included: ``written``, ``empty`` and ``unchanged``
  (no file; ``content_hash`` equals that of ``same_as``), and truncated pulls (``complete = false``, never
  published). Duration, errors and warnings arrive with the connector runs. ``store_app_ref`` names the one
  store app a per-app pull read (P14.03): the record's own field, else what the connector derives from the
  record (``pull_app_ref``: a Play bucket file's package from its object name); NULL for an account-wide pull.
  Project scope shows a per-app pull only where that app is bound (``mia.mcp.sandbox.compiler``).
  ``data_start``/``data_end`` are the oldest and newest ``source_date`` of the rows the pull delivered
  (P14.15): the record's own fields, else (records written before them) the Parquet statistics of the
  pull's live files, or of the compaction file holding its rows; an ``unchanged`` pull takes the range of
  its ``same_as`` record; NULL for an empty pull and a stream without ``source_date``. Deterministic from the
  lake, no business metric (U-01).
- The pulls of a deleted project's own lake accounts (``DeletedAccount``, KARAR review r1) made up to the
  deletion are left out of ``meta.pulls`` as they are out of the ``raw`` views (``without_deleted``), and so
  are the pulls of their parts (``<account>:<part>``, ``mia.lake.accounts``; KARAR root cause).
- ``meta.retention_log``: one row per retention deletion (the V-01 exception): setting, months, counts;
  never the deleted content. A personal data erasure (P7.09, ``mia purge``) is one row too, reason
  ``erasure``: no months kept, source, stream or account (it spans every source), and never the erased ids.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Final

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from mia.lake import LakeIndex
from mia.lake.accounts import account_family
from mia.lake.manifest import LakeFile, PullRecord
from mia.lake.writer import DATE_COLUMN
from mia.state.projects import DeletedAccount
from mia.warehouse.builder import ALL, Partitions

PULLS: Final = "meta.pulls"
RETENTION_LOG: Final = "meta.retention_log"
TABLES: Final = (PULLS, RETENTION_LOG)

_DDL: Final = {
    PULLS: """CREATE OR REPLACE TABLE meta.pulls (
    pull_id VARCHAR NOT NULL, source VARCHAR NOT NULL, stream VARCHAR NOT NULL, account_id VARCHAR NOT NULL,
    pulled_at TIMESTAMPTZ NOT NULL, window_start DATE, window_end DATE, source_revision VARCHAR,
    complete BOOLEAN NOT NULL, api_version VARCHAR, content_hash VARCHAR NOT NULL, row_count BIGINT NOT NULL,
    status VARCHAR NOT NULL, same_as VARCHAR, file_count INTEGER NOT NULL, store_app_ref VARCHAR,
    data_start DATE, data_end DATE)""",
    RETENTION_LOG: """CREATE OR REPLACE TABLE meta.retention_log (
    retention_id VARCHAR NOT NULL, deleted_at TIMESTAMPTZ NOT NULL, reason VARCHAR NOT NULL,
    setting VARCHAR NOT NULL, months_kept INTEGER, source VARCHAR, stream VARCHAR,
    account_id VARCHAR, months VARCHAR[] NOT NULL, file_count INTEGER NOT NULL,
    row_count BIGINT NOT NULL, byte_count BIGINT NOT NULL)""",
}


PullApps = Mapping[str, Callable[[str, str | None], str | None]]
"""``source`` → ``(stream, source_revision)`` → the app of a pull recorded without ``store_app_ref``."""


def default_pull_apps() -> PullApps:
    from mia.connectors.registry import pull_app_refs  # connectors load lazily

    return pull_app_refs()


def pull_app_ref(record: PullRecord, pull_apps: PullApps) -> str | None:
    """The one store app ``record`` read (P14.03); ``None`` for an account-wide pull."""
    if record.store_app_ref is not None:
        return record.store_app_ref
    derive = pull_apps.get(record.source)
    return None if derive is None else derive(record.stream, record.source_revision)


def without_deleted(records: Iterable[PullRecord], deleted: Sequence[DeletedAccount]) -> list[PullRecord]:
    """``records`` minus the pulls of a deleted project's lake accounts made up to its deletion (KR9).

    A deleted account takes its parts with it (``mia.lake.accounts``): a GA4 ``agent_reports`` pull of
    ``<property>:<report_def_id>`` leaves with its deleted property, whether or not any record names it."""
    cutoff: dict[tuple[str, str], datetime] = {}
    for d in deleted:
        key = (d.source, d.account_id)
        cutoff[key] = max(d.deleted_at, cutoff.get(key, d.deleted_at))

    def until(r: PullRecord) -> datetime | None:
        found = [t for a in account_family(r.account_id) if (t := cutoff.get((r.source, a))) is not None]
        return max(found) if found else None

    return [r for r in records if (last := until(r)) is None or r.pulled_at > last]


DataRange = tuple[date | None, date | None]
_NO_RANGE: Final[DataRange] = (None, None)
_FILE_RANGES: dict[tuple[str, str | None], DataRange] = {}
"""Per (absolute file, pull ID): the range read from a write-once lake file, so a rebuild reads it once."""


def _file_range(path: Path, pull_id: str | None) -> DataRange:
    """The ``source_date`` range of a lake file, or of the rows of ``pull_id`` in a compaction file."""
    key = (str(path), pull_id)
    cached = _FILE_RANGES.get(key)
    if cached is not None:
        return cached
    found = _NO_RANGE
    if path.is_file():
        parquet = pq.ParquetFile(path)
        names = parquet.schema_arrow.names
        if DATE_COLUMN in names:
            if pull_id is None:
                found = _stats_range(parquet, names.index(DATE_COLUMN))
            if pull_id is not None or found == _NO_RANGE:
                table = parquet.read(columns=[DATE_COLUMN, "pull_id"] if pull_id else [DATE_COLUMN])
                days = table.column(DATE_COLUMN)
                if pull_id is not None:
                    days = days.filter(pc.equal(table.column("pull_id"), pa.scalar(pull_id)))
                bounds = pc.min_max(days)
                found = (bounds["min"].as_py(), bounds["max"].as_py())
    _FILE_RANGES[key] = found
    return found


def _stats_range(parquet: pq.ParquetFile, column: int) -> DataRange:
    """The range from the row group statistics; ``_NO_RANGE`` when a row group has none."""
    meta = parquet.metadata
    lows: list[date] = []
    highs: list[date] = []
    for g in range(meta.num_row_groups):
        stats = meta.row_group(g).column(column).statistics
        if meta.row_group(g).num_rows == 0:
            continue
        if stats is None or not stats.has_min_max or stats.min is None or stats.max is None:
            return _NO_RANGE
        lows.append(stats.min)
        highs.append(stats.max)
    return (min(lows), max(highs)) if lows else _NO_RANGE


def _merge(ranges: Iterable[DataRange]) -> DataRange:
    lows = [a for a, _ in ranges if a is not None]
    highs = [b for _, b in ranges if b is not None]
    return (min(lows) if lows else None, max(highs) if highs else None)


def data_ranges(index: LakeIndex, records: Sequence[PullRecord]) -> dict[str, DataRange]:
    """Per pull ID: the ``source_date`` range its rows cover (P14.15); see the module docstring."""
    by_id = {r.pull_id: r for r in index.pulls}
    old = [r for r in index.pulls if r.data_start is None and r.data_end is None and r.files]
    live = index.live_files_by_pull(old)
    holders: dict[str, list[LakeFile]] = {}
    for c in index.live_compactions():
        for pull_id in c.pull_ids:
            holders.setdefault(pull_id, []).append(c.file)

    def own(r: PullRecord) -> DataRange:
        if r.data_start is not None or r.data_end is not None:
            return (r.data_start, r.data_end)
        if r.status == "unchanged":
            holder = by_id.get(r.same_as or "")
            return _NO_RANGE if holder is None or holder.status == "unchanged" else own(holder)
        if r.rows == 0 or not r.files:
            return _NO_RANGE
        ranges = [_file_range(f.absolute(index.lake), None) for f in live.get(r.pull_id, ())]
        ranges += [_file_range(f.absolute(index.lake), r.pull_id) for f in holders.get(r.pull_id, ())]
        return _merge(ranges)

    return {r.pull_id: own(r) for r in records}


def _rows(
    index: LakeIndex, deleted: Sequence[DeletedAccount] = (), pull_apps: PullApps | None = None
) -> dict[str, list[tuple[object, ...]]]:
    apps = default_pull_apps() if pull_apps is None else pull_apps
    pulls = without_deleted(index.pulls, deleted)
    ranges = data_ranges(index, pulls)
    return {
        PULLS: [
            (
                r.pull_id,
                r.source,
                r.stream,
                r.account_id,
                r.pulled_at,
                r.window_start,
                r.window_end,
                r.source_revision,
                r.complete,
                r.api_version,
                r.content_hash,
                r.rows,
                r.status,
                r.same_as,
                len(r.files),
                pull_app_ref(r, apps),
                *ranges[r.pull_id],
            )
            for r in pulls
        ],
        RETENTION_LOG: [
            (
                e.retention_id,
                e.at,
                e.reason,
                e.setting,
                e.months_kept,
                e.source,
                e.stream,
                e.account_id,
                list(e.months),
                len(e.files),
                e.rows,
                e.bytes,
            )
            for e in index.retentions
        ]
        + [
            (
                e.erasure_id,
                e.at,
                "erasure",
                e.setting,
                None,
                None,
                None,
                None,
                list(e.months),
                len(e.rewrites) + len(e.deleted),
                e.rows,
                e.bytes,
            )
            for e in index.erasures
        ],
    }


def publish_lake_meta(
    conn: duckdb.DuckDBPyConnection, lake: Path, deleted: Sequence[DeletedAccount] = ()
) -> dict[str, Partitions]:
    """(Re)write both tables in one transaction; returns them as changed (``ALL``)."""
    rows = _rows(LakeIndex.read(lake), deleted)
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS meta")
        for table in TABLES:
            conn.execute(_DDL[table])
            if rows[table]:
                marks = ", ".join("?" for _ in rows[table][0])
                conn.executemany(f"INSERT INTO {table} VALUES ({marks})", rows[table])  # noqa: S608 - fixed names
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return dict.fromkeys(TABLES, ALL)
