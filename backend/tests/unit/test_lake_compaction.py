# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.15: compaction and retention (V-01, V-08).

- The files of a closed month are merged into one file per month, listed by a compaction record; the
  replaced files stay while a warehouse or published generation still reads them and are deleted once
  none does (``release_replaced``), open months and truncated pulls are left alone, a second run changes
  nothing, and a pull that arrives later for a compacted month is merged on the next run. ``raw``,
  ``core`` and ``link`` are the same before and after (a rebuild from the compacted lake equals the old
  warehouse).
- ``mia compact --versions`` also drops never-visible versions (a stale out-of-order download) without
  changing ``core``; a pull that lost rows is never an ``unchanged`` baseline again.
- Unchanged pulls are recorded by content hash in ``meta.pulls``.
- Deep mode retention (default 25 months, ``retention.deep_mode_months``) deletes whole old months of the
  deep mode streams only and logs each deletion in ``meta.retention_log`` without content.
- A crash between steps leaves only what ``sweep`` removes.
"""

import asyncio
import json
import shutil
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mia import cli
from mia.demo.generator import VERSION_RULES, write_demo
from mia.lake import LakeIndex, LakeWriter, PullMeta
from mia.lake.compaction import (
    DEEP_MODE_STREAMS,
    OPEN_MONTH_FILE_THRESHOLD,
    Compactor,
    VersionRule,
    apply_retention,
    month_closed,
    never_visible,
    release_replaced,
    retention_cutoff,
)
from mia.lake.maintenance import maintenance_handler, run_maintenance
from mia.scheduler.model import INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM, JobKind
from mia.scheduler.queue import JobQueue
from mia.scheduler.runner import Scheduler
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.state.settings import (
    COMPACTION_KEY,
    DEEP_MODE_RETENTION_KEY,
    SettingError,
    deep_mode_retention_months,
    set_deep_mode_retention_months,
    set_setting,
)
from mia.warehouse import attach_lake, catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir
from mia.warehouse.raw import lake_files_in_use

FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("key", pa.string()),
    pa.field("n", pa.int64()),
]
SCHEMA = pa.schema(FIELDS)
# deep mode events in columns the stream declares: a declared raw view is held to its catalog (P14.19)
EVENTS = pa.schema(
    [FIELDS[0], pa.field("event_name", pa.string()), pa.field("event_bundle_sequence_id", pa.int64())]
)
TODAY = datetime(2026, 11, 15, 3, 0, tzinfo=UTC)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def rows(day: date, *items: tuple[str, int], schema: pa.Schema = SCHEMA) -> list[pa.RecordBatch]:
    _, key, n = schema.names
    return [pa.RecordBatch.from_pylist([{"source_date": day, key: k, n: v} for k, v in items], schema=schema)]


def pull(
    writer: LakeWriter,
    day: date,
    *items: tuple[str, int],
    revision: str | None = None,
    complete: bool = True,
    stream: str = "daily",
    source: str = "src",
    schema: pa.Schema = SCHEMA,
) -> str:
    meta = PullMeta(source, stream, "acc", day, day, source_revision=revision, complete=complete)
    return writer.write_pull(meta, schema, rows(day, *items, schema=schema)).pull_id


def raw_rows(lake: Path, view: str = "raw.src__daily") -> list[tuple[object, ...]]:
    with duckdb.connect() as conn:
        attach_lake(conn, lake)
        sql = f"SELECT * EXCLUDE (pulled_at), pulled_at::VARCHAR FROM {view}"  # noqa: S608 - test view name
        return sorted(conn.execute(sql).fetchall())


def parquet_files(lake: Path) -> list[str]:
    return sorted(p.relative_to(lake).as_posix() for p in lake.rglob("*.parquet"))


def differences(left: Path, right: Path, names: list[str]) -> dict[str, int]:
    with duckdb.connect(str(left), read_only=True) as conn:
        conn.execute(f"ATTACH '{right}' AS other (READ_ONLY)")
        out = {}
        for n in names:
            row = conn.execute(
                f"SELECT (SELECT count(*) FROM (FROM {n} EXCEPT ALL FROM other.{n}))"  # noqa: S608
                f" + (SELECT count(*) FROM (FROM other.{n} EXCEPT ALL FROM {n}))"
            ).fetchone()
            out[n] = row[0] if row else -1
        return out


# -- compaction of a small lake ------------------------------------------------------------------------------


@pytest.fixture
def lake(tmp_path: Path) -> Path:
    return tmp_path / "lake"


def test_closed_month_becomes_one_file_with_a_record(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock(datetime(2026, 9, 2, tzinfo=UTC)))
    for d in range(1, 6):
        pull(writer, date(2026, 8, d), ("a", d), ("b", d * 10), revision="1")
    pull(writer, date(2026, 8, 3), ("a", 99), revision="2")  # a restatement
    truncated = pull(writer, date(2026, 8, 4), ("a", 7), revision="3", complete=False)
    for d in range(1, 4):  # November is still open on TODAY
        pull(writer, date(2026, 11, d), ("a", d), revision="1")
    before_rows, before_files = raw_rows(lake), parquet_files(lake)

    report = Compactor(lake, clock=Clock(TODAY)).compact()
    record = report.compacted[0]
    assert sorted(p.relative_to(lake).as_posix() for p in release_replaced(lake, ())) == sorted(
        record.replaces
    )  # no warehouse reads them

    assert len(report.compacted) == 1
    assert report.open_months == 1
    assert record.month == "2026-08"
    assert len(record.replaces) == 6
    assert not record.versions
    after_files = parquet_files(lake)
    august = [f for f in after_files if "month=2026-08" in f]
    truncated_file = next(f for f in before_files if truncated in f)
    assert sorted(august) == sorted([record.file.path, truncated_file])  # truncated pulls are never merged
    assert [f for f in after_files if "month=2026-11" in f] == [
        f for f in before_files if "month=2026-11" in f
    ]
    assert record.file.path.split("/")[-1].startswith("compact=")
    manifest = lake / "_manifest/source=src/stream=daily/account=acc"
    assert len(list(manifest.glob("compact=*.json"))) == 1
    assert raw_rows(lake) == before_rows  # every row and its provenance survive
    assert pq.read_table(lake / record.file.path).num_rows == record.file.rows == 11
    assert report.files_before == len(before_files)
    assert report.files_after == len(after_files)

    again = Compactor(lake, clock=Clock(TODAY)).compact()
    assert again.compacted == ()
    assert parquet_files(lake) == after_files

    # a late pull into the compacted month is merged with the month's compaction file next time
    late = LakeWriter(lake, clock=Clock(TODAY))
    pull(late, date(2026, 8, 2), ("a", 5), revision="2")
    with_late = raw_rows(lake)
    third = Compactor(lake, clock=Clock(TODAY + timedelta(hours=1))).compact()
    assert len(third.compacted) == 1
    assert record.file.path in third.compacted[0].replaces
    release_replaced(lake, ())
    assert raw_rows(lake) == with_late
    assert len([f for f in parquet_files(lake) if "month=2026-08" in f]) == 2  # compaction + truncated
    assert LakeWriter(lake).sweep() == []


def test_month_closes_after_the_restatement_window() -> None:
    assert not month_closed("2026-10", date(2026, 10, 31), 0)
    assert month_closed("2026-10", date(2026, 11, 1), 0)
    assert not month_closed("2026-10", date(2026, 11, 15), 31)
    assert month_closed("2026-10", date(2026, 12, 2), 31)
    writer = LakeWriter(Path("/nonexistent"))
    assert writer.pulls() == []


def test_an_open_month_is_merged_only_above_the_file_threshold(lake: Path) -> None:
    """P11.31: an open month stays as written up to the threshold and is merged, unthinned, above it."""
    writer = LakeWriter(lake, clock=Clock(datetime(2026, 11, 1, tzinfo=UTC)))
    for n in range(4):  # four generations of the same November day: daily churn
        pull(writer, date(2026, 11, 1), ("a", n), revision=f"{n:020d}")
    before_rows, before_files = raw_rows(lake), parquet_files(lake)
    day_rule = {("src", "daily"): VersionRule("replace_scope", scope=("account_id", "source_date"))}

    compactor = Compactor(lake, clock=Clock(TODAY), open_threshold=4)
    at_threshold = compactor.compact(versions=True, rules=day_rule)
    assert at_threshold.compacted == ()
    assert at_threshold.open_months == 1
    assert parquet_files(lake) == before_files

    pull(writer, date(2026, 11, 1), ("a", 4), revision=f"{4:020d}")
    with_fifth = raw_rows(lake)
    above = compactor.compact(versions=True, rules=day_rule)
    (record,) = above.compacted
    assert above.open_months == 0
    assert record.month == "2026-11"
    assert len(record.replaces) == 5
    assert not record.versions  # never-visible versions are dropped only in closed months
    assert record.dropped_rows == 0
    assert record.thinned == ()
    assert raw_rows(lake) == with_fifth != before_rows
    assert [f.path for f in LakeIndex.read(lake).live_files()] == [record.file.path]
    assert OPEN_MONTH_FILE_THRESHOLD == 64


def test_sweep_cleans_up_after_a_crash(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock(datetime(2026, 9, 2, tzinfo=UTC)))
    pull(writer, date(2026, 8, 1), ("a", 1))
    pull(writer, date(2026, 8, 2), ("a", 2))
    files = parquet_files(lake)
    expected = raw_rows(lake)
    Compactor(lake, clock=Clock(TODAY)).compact()
    # a merged file whose record was never committed
    stray = (
        lake / "source=src/stream=daily/account=acc/month=2026-08/compact=20261115T000000000000Z-x.parquet"
    )
    stray.write_bytes((lake / files[0]).read_bytes())
    removed = sorted(p.relative_to(lake).as_posix() for p in LakeWriter(lake).sweep())
    assert removed == [stray.relative_to(lake).as_posix()]  # replaced files wait for release_replaced
    assert sorted(p.relative_to(lake).as_posix() for p in release_replaced(lake, ())) == files
    assert raw_rows(lake) == expected


def test_compaction_keeps_files_that_warehouses_still_read(data_dir: Path) -> None:
    lake = data_dir / "lake"
    writer = LakeWriter(lake, clock=Clock(datetime(2025, 2, 2, tzinfo=UTC)))
    pull(writer, date(2025, 1, 1), ("a", 1), revision="1")
    pull(writer, date(2025, 1, 2), ("a", 2), revision="1")
    originals = parquet_files(lake)
    expected = raw_rows(lake)
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0
    generation = data_dir / "published" / "gen-1.duckdb"
    assert generation.exists()  # rebuild-warehouse publishes the generation a query worker reads

    def readable(db: Path) -> list[tuple[object, ...]]:
        with duckdb.connect(str(db), read_only=True) as conn:
            return conn.execute("SELECT key, n FROM raw.src__daily ORDER BY ALL").fetchall()

    before = readable(data_dir / "mia.duckdb")
    assert cli.main(["compact", "--data-dir", str(data_dir)]) == 0

    # the warehouse and the generation still name the replaced files: they stay until no reader does
    assert all((lake / f).exists() for f in originals)
    assert readable(data_dir / "mia.duckdb") == before
    assert readable(generation) == before
    assert raw_rows(lake) == expected
    assert LakeWriter(lake).sweep() == []  # sweep never deletes a file a reader may still use

    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0  # the warehouse moves on
    assert (data_dir / "published" / "gen-2.duckdb").exists()
    assert all((lake / f).exists() for f in originals)  # generation 1 is kept and still reads them
    assert readable(generation) == before
    compacted = lake / LakeIndex.read(lake).compactions[0].file.path
    assert lake_files_in_use(data_dir) == frozenset({*(lake / f for f in originals), compacted})

    # generation 3 is published and generation 1 falls out of the newest two: the publisher prunes it
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0
    assert not generation.exists()
    assert not any((lake / f).exists() for f in originals)
    assert readable(data_dir / "mia.duckdb") == before
    assert raw_rows(lake) == expected


def test_replaced_files_stay_while_a_reader_cannot_be_checked(data_dir: Path) -> None:
    lake = data_dir / "lake"
    writer = LakeWriter(lake, clock=Clock(datetime(2025, 2, 2, tzinfo=UTC)))
    pull(writer, date(2025, 1, 1), ("a", 1))
    pull(writer, date(2025, 1, 2), ("a", 2))
    originals = parquet_files(lake)
    duckdb.connect(str(data_dir / "mia.duckdb")).close()
    holder = subprocess.Popen(  # noqa: S603 - fixed argv: the writer holding the warehouse
        [
            sys.executable,
            "-c",
            "import duckdb, sys, time; c = duckdb.connect(sys.argv[1]); print('ok', flush=True); "
            "time.sleep(30)",
            str(data_dir / "mia.duckdb"),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "ok"
        assert lake_files_in_use(data_dir) is None
        assert cli.main(["compact", "--data-dir", str(data_dir)]) == 0
        assert all((lake / f).exists() for f in originals)
    finally:
        holder.kill()
        holder.wait()
    released = release_replaced(lake, lake_files_in_use(data_dir) or ())
    assert sorted(p.relative_to(lake).as_posix() for p in released) == originals
    assert release_replaced(lake, ()) == []


# -- --versions ----------------------------------------------------------------------------------------------


def test_versions_drop_only_never_visible_versions(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock(datetime(2026, 9, 2, tzinfo=UTC)))
    pull(writer, date(2026, 8, 1), ("a", 1), ("b", 1), revision="2")
    stale = pull(writer, date(2026, 8, 1), ("a", 7), ("c", 7), revision="1")  # out-of-order download
    pull(writer, date(2026, 8, 2), ("a", 2), revision="1")
    pull(writer, date(2026, 8, 2), ("a", 3), revision="2")  # a normal restatement: both versions visible
    rule = VersionRule("replace_scope", scope=("account_id", "source_date"))

    report = Compactor(lake, clock=Clock(TODAY)).compact(versions=True, rules={("src", "daily"): rule})

    record = report.compacted[0]
    assert record.versions
    assert record.dropped_rows == 2
    assert record.thinned == (stale,)
    kept = raw_rows(lake)
    assert stale not in {r[3] for r in kept}  # pull_id column
    assert len(kept) == 4
    # the stale pull is no baseline any more: the same content again writes its own file
    again = LakeWriter(lake, clock=Clock(TODAY)).write_pull(
        PullMeta("src", "daily", "acc", date(2026, 8, 1), date(2026, 8, 1), source_revision="1"),
        SCHEMA,
        rows(date(2026, 8, 1), ("a", 7), ("c", 7)),
    )
    assert again.status == "written"


def test_never_visible_per_rule() -> None:
    t0 = datetime(2026, 8, 1, tzinfo=UTC)

    def table(*r: tuple[str, int, str | None, str, str]) -> pa.Table:
        return pa.Table.from_pylist(
            [
                {
                    "pull_id": p,
                    "pulled_at": t0 + timedelta(hours=h),
                    "source_revision": rev,
                    "account_id": "acc",
                    "key": k,
                }
                for p, h, rev, k, _ in r
            ]
        )

    keyed = VersionRule("keyed_upsert", key=("key",))
    t = table(
        ("p1", 1, "2", "x", ""), ("p1", 1, "2", "y", ""), ("p2", 2, "1", "x", ""), ("p2", 2, "1", "z", "")
    )
    # p2's x loses to p1's x (higher revision); p2's z is a new key and wins
    assert never_visible(t, keyed, frozenset()) == {2}
    assert never_visible(t, keyed, frozenset({"p2"})) == set()  # a holder of an unchanged re-pull keeps rows
    assert never_visible(t, VersionRule("keyed_upsert", key=("key",), revision=False), frozenset()) == set()
    assert never_visible(t, VersionRule("append"), frozenset()) == set()
    assert never_visible(t, VersionRule("keyed_upsert", key=("missing",)), frozenset()) == set()
    with pytest.raises(ValueError, match="unknown replacement rule"):
        VersionRule("latest_wins")


# -- the demo lake end to end --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("demo-compact")
    engine = open_state(state_path(folder))
    try:
        write_demo(folder, ProjectStore(engine), start=date(2025, 10, 1), months=4)
    finally:
        engine.dispose()
    return folder


def _rebuild(folder: Path, target: Path) -> list[str]:
    engine = open_state(state_path(folder))
    try:
        snapshot = ProjectStore(engine).snapshot()
    finally:
        engine.dispose()
    graph = load_models(models_dir())
    rebuild_warehouse(folder / "lake", target, graph, load_catalog(catalog_dir()), snapshot)
    return [*graph.order, "meta.pulls", "meta.retention_log", "meta.datasets", "meta.columns"]


def test_demo_compaction_keeps_the_warehouse_and_versions_keep_core(demo: Path, tmp_path: Path) -> None:
    lake = demo / "lake"
    # a stale out-of-order download of a closed month (revision 0 after revision 1)
    first = next(r for r in LakeWriter(lake).pulls() if r.stream == "campaign_country_daily" and r.files)
    old = pq.read_table(lake / first.files[0].path)
    keep = [
        c
        for c in old.column_names
        if c not in ("source", "stream", "account_id", "pulled_at", "pull_id", "source_revision")
    ]
    stale_rows = old.select(keep).set_column(
        keep.index("impressions"), "impressions", pa.array([1] * old.num_rows)
    )
    meta = PullMeta(first.source, first.stream, first.account_id, first.window_start, first.window_end, "0")
    LakeWriter(lake, clock=Clock(datetime(2026, 2, 20, tzinfo=UTC))).write_pull(
        meta, stale_rows.schema, stale_rows.to_batches()
    )
    before = _rebuild(demo, tmp_path / "before.duckdb")
    files_before = len(parquet_files(lake))

    assert cli.main(["compact", "--data-dir", str(demo)]) == 0
    files_after = len(parquet_files(lake))
    assert files_after < files_before
    _rebuild(demo, tmp_path / "compacted.duckdb")
    assert differences(tmp_path / "before.duckdb", tmp_path / "compacted.duckdb", before) == dict.fromkeys(
        before, 0
    )

    report = Compactor(lake).compact(versions=True, rules=VERSION_RULES)
    assert sum(c.dropped_rows for c in report.compacted) == old.num_rows
    assert report.unruled == ()
    _rebuild(demo, tmp_path / "versions.duckdb")
    versioned = [n for n in before if n.startswith("hist.") and n.endswith("_versions")]
    core = [n for n in before if not n.startswith("meta.") and n not in versioned] + ["meta.pulls"]
    assert differences(tmp_path / "before.duckdb", tmp_path / "versions.duckdb", core) == dict.fromkeys(
        core, 0
    )
    # hist.<fact>_versions (P7.05) lose exactly the dropped never-visible versions; every version that was
    # ever in core keeps its interval (ADR-0026)
    assert "hist.ad_perf_campaign_country_daily_versions" in versioned
    visible = [f"(FROM {n} WHERE valid_from IS NOT NULL)" for n in versioned]
    with duckdb.connect(str(tmp_path / "before.duckdb"), read_only=True) as conn:
        conn.execute(f"ATTACH '{tmp_path / 'versions.duckdb'}' AS other (READ_ONLY)")
        for n, v in zip(versioned, visible, strict=True):
            other = v.replace(f"FROM {n}", f"FROM other.{n}")
            sql = f"SELECT (SELECT count(*) FROM ({v} EXCEPT ALL {other}))"  # noqa: S608 - fixed names
            sql += f" + (SELECT count(*) FROM ({other} EXCEPT ALL {v}))"  # noqa: S608 - fixed names
            assert conn.execute(sql).fetchone() == (0,)
    dropped = differences(tmp_path / "before.duckdb", tmp_path / "versions.duckdb", versioned)
    assert dropped["hist.ad_perf_campaign_country_daily_versions"] == old.num_rows
    with duckdb.connect(str(tmp_path / "versions.duckdb"), read_only=True) as conn:
        # unchanged pulls are recorded by content hash: same hash as the pull holding their rows
        unchanged = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE u.content_hash = h.content_hash AND u.file_count = 0)"
            " FROM meta.pulls u JOIN meta.pulls h ON h.pull_id = u.same_as WHERE u.status = 'unchanged'"
        ).fetchone()
        assert unchanged is not None
        assert unchanged[0] >= 1
        assert unchanged[0] == unchanged[1]
        assert conn.execute("SELECT count(*) FROM meta.pulls WHERE NOT complete").fetchone() == (1,)


# -- retention -----------------------------------------------------------------------------------------------


def test_retention_cutoff() -> None:
    assert retention_cutoff(date(2026, 10, 31), 25) == date(2024, 9, 30)
    assert retention_cutoff(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert retention_cutoff(date(2026, 1, 15), 13) == date(2024, 12, 15)


def test_deep_mode_retention_deletes_old_months_and_logs_them(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    lake = folder / "lake"
    engine = open_state(state_path(folder))
    try:
        assert deep_mode_retention_months(engine) == 25
        ((source, stream),) = sorted(DEEP_MODE_STREAMS)
        writer = LakeWriter(lake, clock=Clock(datetime(2024, 1, 2, tzinfo=UTC)))
        day = date(2024, 1, 1)
        while day < date(2026, 11, 1):  # 34 months of deep mode events, plus another stream
            pull(writer, day, ("secret-payload-key", day.month), source=source, stream=stream, schema=EVENTS)
            pull(writer, day, ("x", 1), source="src", stream="daily")
            day = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
        now = datetime(2026, 11, 15, tzinfo=UTC)
        set_setting(engine, COMPACTION_KEY, False)

        report = run_maintenance(lake, engine, clock=Clock(now))

        assert report.compaction is None
        (record,) = report.retention
        # cutoff 2024-10-15: months that ended before it are gone, 2024-10 onwards stay
        assert record.months == tuple(f"2024-{m:02d}" for m in range(1, 10))
        assert record.months_kept == 25
        assert record.setting == DEEP_MODE_RETENTION_KEY
        assert record.rows == 9
        assert len(record.files) == 9
        assert all(not (lake / f).exists() for f in record.files)
        months = {f.split("month=")[1][:7] for f in parquet_files(lake) if f"source={source}/" in f}
        assert min(months) == "2024-10"
        assert len(months) == 25
        assert sum(1 for f in parquet_files(lake) if "source=src/" in f) == 34  # other streams are untouched
        logged = json.loads(next((lake / "_retention").glob("retention=*.json")).read_text(encoding="utf-8"))
        assert "secret-payload-key" not in json.dumps(logged)  # names and counts only, never content
        assert LakeWriter(lake).sweep() == []

        set_deep_mode_retention_months(engine, 12)
        assert deep_mode_retention_months(engine) == 12
        second = run_maintenance(lake, engine, clock=Clock(now))
        assert second.retention[0].months[0] == "2024-10"
        assert second.retention[0].months_kept == 12
        with pytest.raises(SettingError):
            set_deep_mode_retention_months(engine, 0)
        with pytest.raises(ValueError, match="at least one month"):
            apply_retention(lake, DEEP_MODE_STREAMS, 0, setting="x")
    finally:
        engine.dispose()

    target = folder / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), load_catalog(catalog_dir()))
    with duckdb.connect(str(target), read_only=True) as conn:
        log = conn.execute(
            "SELECT setting, months_kept, len(months), file_count FROM meta.retention_log"
            " ORDER BY months_kept DESC"
        ).fetchall()
        assert log == [(DEEP_MODE_RETENTION_KEY, 25, 9, 9), (DEEP_MODE_RETENTION_KEY, 12, 13, 13)]
        assert conn.execute(f"SELECT count(*) FROM raw.{source}__{stream}").fetchone() == (12,)  # noqa: S608
    index = LakeIndex.read(lake)
    assert len(index.retentions) == 2
    assert len(index.live_files()) == 34 + 12


# -- scheduling ----------------------------------------------------------------------------------------------


def test_lake_maintenance_runs_daily_from_the_scheduler(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    engine = open_state(state_path(folder))
    try:
        clock = Clock(TODAY)
        queue = JobQueue(engine)
        no_handler = Scheduler(queue, {}, clock=clock)
        assert no_handler.enqueue_due() == 0
        scheduler = Scheduler(
            queue, {JobKind.LAKE_MAINTENANCE: maintenance_handler(folder / "lake", engine)}, clock=clock
        )
        assert scheduler.enqueue_due() == 1
        assert scheduler.enqueue_due() == 0  # once a day
        (job,) = queue.jobs(kind=JobKind.LAKE_MAINTENANCE)
        assert (job.source_id, job.stream) == (INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM)
        handler = maintenance_handler(folder / "lake", engine)

        async def run() -> None:
            await handler(job)

        asyncio.run(run())
    finally:
        engine.dispose()


def test_scheduled_maintenance_releases_replaced_files_no_reader_uses(data_dir: Path) -> None:
    lake = data_dir / "lake"
    engine = open_state(state_path(data_dir))
    try:
        writer = LakeWriter(lake, clock=Clock(datetime(2025, 2, 2, tzinfo=UTC)))
        pull(writer, date(2025, 1, 1), ("a", 1))
        pull(writer, date(2025, 1, 2), ("a", 2))
        first = parquet_files(lake)
        expected = raw_rows(lake)
        assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0  # a reader of ``first``

        report = run_maintenance(lake, engine, clock=Clock(TODAY))

        assert report.compaction is not None
        assert len(report.compaction.compacted) == 1
        assert report.released == ()  # the warehouse still reads the replaced files
        assert not report.release_blocked
        assert all((lake / f).exists() for f in first)

        (data_dir / "mia.duckdb").unlink()
        report = run_maintenance(lake, engine, clock=Clock(TODAY))
        assert report.released == ()  # the generation rebuild-warehouse published still reads them
        assert all((lake / f).exists() for f in first)

        shutil.rmtree(data_dir / "published")  # no reader is left
        report = run_maintenance(lake, engine, clock=Clock(TODAY))
        assert sorted(p.relative_to(lake).as_posix() for p in report.released) == first
        assert raw_rows(lake) == expected

        # a later pull for the compacted month: the next compaction replaces the first compaction file too
        compacted = parquet_files(lake)
        pull(writer, date(2025, 1, 3), ("a", 3))
        later = [f for f in parquet_files(lake) if f not in compacted]
        report = run_maintenance(lake, engine, clock=Clock(TODAY))
        assert sorted(p.relative_to(lake).as_posix() for p in report.released) == sorted(compacted + later)
        assert len(parquet_files(lake)) == 1  # obsolete snapshots never accumulate

        # a reader that cannot be checked blocks every deletion
        pull(writer, date(2025, 1, 4), ("a", 4))
        report = run_maintenance(lake, engine, clock=Clock(TODAY), in_use=lambda: None)
        assert report.release_blocked
        assert report.released == ()
        assert len(parquet_files(lake)) == 3
        report = run_maintenance(lake, engine, clock=Clock(TODAY))
        assert len(report.released) == 2
        assert len(parquet_files(lake)) == 1
        assert LakeWriter(lake).sweep() == []
    finally:
        engine.dispose()


def test_retention_leaves_no_replaced_original_of_an_expired_month(data_dir: Path) -> None:
    lake = data_dir / "lake"
    engine = open_state(state_path(data_dir))
    try:
        ((source, stream),) = sorted(DEEP_MODE_STREAMS)
        writer = LakeWriter(lake, clock=Clock(datetime(2024, 2, 2, tzinfo=UTC)))
        pull(writer, date(2024, 1, 1), ("secret-payload-key", 1), source=source, stream=stream)
        pull(writer, date(2024, 1, 2), ("secret-payload-key", 2), source=source, stream=stream)
        originals = parquet_files(lake)
        Compactor(lake, clock=Clock(datetime(2024, 3, 1, tzinfo=UTC))).compact()  # originals now replaced
        assert all((lake / f).exists() for f in originals)

        report = run_maintenance(lake, engine, clock=Clock(TODAY))

        (record,) = report.retention
        assert record.months == ("2024-01",)
        assert parquet_files(lake) == []  # neither the compaction file nor the originals it replaced
        assert sorted(p.relative_to(lake).as_posix() for p in report.released) == originals
    finally:
        engine.dispose()
