# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.30: lake maintenance runs in the service (V-08, V-01/U-04, T-01).

- ``create_app(scheduler=True)`` registers ``LAKE_MAINTENANCE``; the first scheduler tick queues one
  ``lake_maintenance`` job and the service runs it.
- A closed month of 500 one-row Play ``stats_installs`` files becomes one ``compact=`` file; the next refresh
  publishes a generation whose raw view names only that file, ``core``/``hist`` are unchanged, and the
  originals are freed once no generation names them.
- P11.31: an open month of 200 generations of one Play report file (Google rewrites the current month daily)
  becomes one ``compact=`` file once its live file count passes ``OPEN_MONTH_FILE_THRESHOLD``; raw rows,
  ``core.store_installs_daily`` and ``hist.store_installs_daily_versions`` are unchanged, and a later pull
  adds one file that the next run over the threshold merges again with the earlier compaction file.
- Deep mode retention set to N months removes older months with a ``_retention`` record and a
  ``meta.retention_log`` row.
- A compaction plus ``release_replaced`` started while a rebuild runs never deletes a file the rebuild or
  a published generation names: the job waits for the refresh lock, and the rebuild's ``.rebuild.tmp``
  counts as a reader.
- ``mia compact`` refuses while the service holds ``service.lock`` and leaves the lake alone.
- A month closes after ``max(restatement_days, DEFAULT_CLOSE_DAYS)``, never the declared window alone.
"""

import asyncio
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mia import cli
from mia.app import create_app
from mia.connectors.pulls import shipped_connectors
from mia.datadir import WAREHOUSE_FILE, service_lock
from mia.lake import LakeIndex, LakeWriter, PullMeta
from mia.lake.compaction import DEEP_MODE_STREAMS, DEFAULT_CLOSE_DAYS, OPEN_MONTH_FILE_THRESHOLD, Compactor
from mia.lake.maintenance import close_windows, maintenance_handler, run_maintenance
from mia.mcp.ga4_tool import REFRESH_LOCK, refresh_warehouse
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority
from mia.scheduler.model import INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM
from mia.state import open_state, state_path
from mia.state.settings import set_deep_mode_retention_months
from mia.warehouse import rebuild_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import lake_files_in_use, rebuild_tmp, referenced_lake_files
from tests._many_pulls import RAW_VIEW, write_generations, write_many_pulls

FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("key", pa.string()),
    pa.field("n", pa.int64()),
]
SCHEMA = pa.schema(FIELDS)
# deep mode events in columns the stream declares: a declared raw view is held to its catalog (P14.19), so a
# made-up column in a shipped stream's pull fails the warehouse build
EVENTS = pa.schema(
    [FIELDS[0], pa.field("event_name", pa.string()), pa.field("event_bundle_sequence_id", pa.int64())]
)


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    state = open_state(state_path(data_dir))
    yield state
    state.dispose()


def _job(engine: Engine) -> Job:
    queue = JobQueue(engine)
    queue.enqueue(
        JobKind.LAKE_MAINTENANCE,
        INTERNAL_SOURCE,
        LAKE_MAINTENANCE_STREAM,
        priority=Priority.MAINTENANCE,
        now=datetime.now(UTC),
    )
    (job,) = queue.jobs(kind=JobKind.LAKE_MAINTENANCE)
    return job


def _run_job(lake: Path, engine: Engine, **kwargs: Any) -> None:
    handler = maintenance_handler(lake, engine, **kwargs)
    job = _job(engine)
    asyncio.run(handler(job))  # type: ignore[arg-type]


def _parquet(lake: Path) -> list[str]:
    return sorted(p.relative_to(lake).as_posix() for p in lake.rglob("*.parquet"))


def _named(db: Path) -> frozenset[Path]:
    with duckdb.connect(str(db), read_only=True) as conn:
        return referenced_lake_files(conn)


def _built(db: Path) -> set[str]:
    with duckdb.connect(str(db), read_only=True) as conn:
        rows = conn.execute(
            "SELECT schema_name, table_name FROM duckdb_tables()"
            " UNION ALL SELECT schema_name, view_name FROM duckdb_views() WHERE NOT internal"
        ).fetchall()
    return {f"{schema}.{name}" for schema, name in rows}


def _differences(left: Path, right: Path, names: list[str]) -> dict[str, int]:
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


def _wait(predicate: Callable[[], bool], seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("not reached in time")


# -- the service registers the job --------------------------------------------------------------------------


def test_the_service_queues_and_runs_lake_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mia.app.SCHEDULER_POLL", timedelta(milliseconds=50))
    with TestClient(create_app(scheduler=True)) as client:
        engine = client.app.state.state_engine  # type: ignore[attr-defined]
        queue = JobQueue(engine)

        def done() -> bool:
            jobs = queue.jobs(kind=JobKind.LAKE_MAINTENANCE)
            return bool(jobs) and all(j.status == JobStatus.DONE for j in jobs)

        _wait(done)
        (job,) = queue.jobs(kind=JobKind.LAKE_MAINTENANCE)  # one job a day, not one per tick
        assert (job.source_id, job.stream) == (INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM)


# -- compaction of 500 one-row files -------------------------------------------------------------------------


def test_a_closed_month_of_500_files_becomes_one_published_compaction_file(
    data_dir: Path, engine: Engine, tmp_path: Path
) -> None:
    lake = data_dir / "lake"
    write_many_pulls(lake, 500)
    originals = _parquet(lake)
    assert len(originals) == 500
    warehouse = data_dir / WAREHOUSE_FILE
    assert refresh_warehouse(data_dir, engine) == 1
    before = tmp_path / "before.duckdb"
    shutil.copyfile(warehouse, before)
    with duckdb.connect(str(before), read_only=True) as conn:
        installs = conn.execute("SELECT count(*) FROM core.store_installs_daily").fetchone()
    assert installs is not None
    assert installs[0] > 0

    _run_job(
        lake, engine, close_after_days=lambda: close_windows(shipped_connectors().values()), lock=REFRESH_LOCK
    )

    (record,) = LakeIndex.read(lake).compactions
    assert record.file.path.split("/")[-1].startswith("compact=")
    assert record.file.rows == 500
    assert len(LakeIndex.read(lake).live_files()) == 1
    assert all((lake / f).exists() for f in originals)  # generation 1 and the warehouse still name them

    assert refresh_warehouse(data_dir, engine) == 2
    compacted = lake / record.file.path
    assert _named(warehouse) == frozenset({compacted})  # the raw view SQL names the compaction file
    with duckdb.connect(str(warehouse), read_only=True) as conn:
        view = conn.execute(
            "SELECT sql FROM duckdb_views() WHERE schema_name = 'raw' AND view_name = ?", [RAW_VIEW[4:]]
        ).fetchone()
    assert view is not None
    assert "compact=" in view[0]
    built = _built(before)
    names = [n for n in load_models(models_dir()).order if n in built] + ["meta.pulls"]
    assert {"core.store_installs_daily", "hist.store_installs_daily_versions"} <= set(names)
    assert _differences(before, warehouse, names) == dict.fromkeys(names, 0)

    # generation 1 falls out of the newest two on the next publish: then the originals are freed
    assert refresh_warehouse(data_dir, engine) == 3
    assert not any((lake / f).exists() for f in originals)
    assert _parquet(lake) == [record.file.path]
    with duckdb.connect(str(warehouse), read_only=True) as conn:
        assert conn.execute(f"SELECT count(*) FROM {RAW_VIEW}").fetchone() == (500,)  # noqa: S608


# -- an open month under daily churn (P11.31) ----------------------------------------------------------------


def test_an_open_month_of_200_generations_compacts_to_one_file_and_again_later(
    data_dir: Path, engine: Engine, tmp_path: Path
) -> None:
    lake = data_dir / "lake"
    now = datetime.now(UTC)
    month = now.date().replace(day=1)  # the current month: never closed
    windows = close_windows(shipped_connectors().values())
    write_generations(lake, 200, month=month, start=now - timedelta(hours=1))
    originals = _parquet(lake)
    assert len(originals) == 200
    warehouse = data_dir / WAREHOUSE_FILE
    assert refresh_warehouse(data_dir, engine) == 1
    before = tmp_path / "before.duckdb"
    shutil.copyfile(warehouse, before)
    with duckdb.connect(str(before), read_only=True) as conn:
        raw_before = conn.execute(f"SELECT count(*) FROM {RAW_VIEW}").fetchone()  # noqa: S608
        versions = conn.execute("SELECT count(*) FROM hist.store_installs_daily_versions").fetchone()
        installs = conn.execute("SELECT count(*) FROM core.store_installs_daily").fetchone()
    assert raw_before is not None
    assert raw_before[0] == sum(g % 3 + 1 for g in range(1, 201))  # every line of every generation
    assert versions is not None
    assert versions[0] > 0
    assert installs == (200 % 3 + 1,)  # only the newest generation's lines are current

    _run_job(lake, engine, close_after_days=lambda: windows, lock=REFRESH_LOCK)

    (record,) = LakeIndex.read(lake).compactions
    assert record.month == f"{month:%Y-%m}"
    assert record.file.rows == raw_before[0]
    assert not record.versions
    assert record.dropped_rows == 0  # open months are never thinned
    assert [f.path for f in LakeIndex.read(lake).live_files()] == [record.file.path]

    assert refresh_warehouse(data_dir, engine) == 2
    assert _named(warehouse) == frozenset({lake / record.file.path})
    built = _built(before)
    names = [n for n in load_models(models_dir()).order if n in built] + ["meta.pulls"]
    assert {"core.store_installs_daily", "hist.store_installs_daily_versions"} <= set(names)
    assert _differences(before, warehouse, names) == dict.fromkeys(names, 0)

    # the next day's generation adds one file; the open month stays as it is below the threshold
    (later,) = write_generations(lake, 1, month=month, start=now, first_generation=201)
    _run_job(lake, engine, close_after_days=lambda: windows, lock=REFRESH_LOCK)
    live = {f.path for f in LakeIndex.read(lake).live_files()}
    assert live == {record.file.path, later.files[0].path}
    assert len(LakeIndex.read(lake).compactions) == 1

    # more churn passes the threshold again: one new file replaces the earlier compaction and the new pulls
    write_generations(
        lake, OPEN_MONTH_FILE_THRESHOLD, month=month, start=now + timedelta(minutes=1), first_generation=202
    )
    _run_job(lake, engine, close_after_days=lambda: windows, lock=REFRESH_LOCK)
    index = LakeIndex.read(lake)
    second = max(index.compactions, key=lambda c: c.compacted_at)
    assert record.file.path in second.replaces
    assert later.files[0].path in second.replaces
    assert [f.path for f in index.live_files()] == [second.file.path]
    assert second.file.rows == sum(g % 3 + 1 for g in range(1, 202 + OPEN_MONTH_FILE_THRESHOLD))
    assert refresh_warehouse(data_dir, engine) == 3
    with duckdb.connect(str(warehouse), read_only=True) as conn:
        assert conn.execute(f"SELECT count(*) FROM {RAW_VIEW}").fetchone() == (second.file.rows,)  # noqa: S608
        newest = 201 + OPEN_MONTH_FILE_THRESHOLD
        assert conn.execute("SELECT count(*) FROM core.store_installs_daily").fetchone() == (newest % 3 + 1,)


# -- retention -----------------------------------------------------------------------------------------------


def test_deep_mode_retention_runs_in_the_job_and_is_logged(data_dir: Path, engine: Engine) -> None:
    lake = data_dir / "lake"
    ((source, stream),) = sorted(DEEP_MODE_STREAMS)
    writer = LakeWriter(lake)
    today = datetime.now(UTC).date()
    days = [date(2020, 1, 1), date(2020, 2, 1), date(2020, 3, 1), today.replace(day=1)]
    for day in days:
        meta = PullMeta(source, stream, "acc", day, day)
        batch = pa.RecordBatch.from_pylist(
            [{"source_date": day, "event_name": "first_open", "event_bundle_sequence_id": 1}], schema=EVENTS
        )
        writer.write_pull(meta, EVENTS, [batch])
    set_deep_mode_retention_months(engine, 12)

    _run_job(lake, engine, lock=REFRESH_LOCK)

    (record,) = LakeIndex.read(lake).retentions
    assert record.months == ("2020-01", "2020-02", "2020-03")
    assert record.months_kept == 12
    assert all(not (lake / f).exists() for f in record.files)
    assert list((lake / "_retention").glob("retention=*.json"))
    refresh_warehouse(data_dir, engine)
    with duckdb.connect(str(data_dir / WAREHOUSE_FILE), read_only=True) as conn:
        assert conn.execute("SELECT months_kept, file_count FROM meta.retention_log").fetchall() == [(12, 3)]
        assert conn.execute(f"SELECT count(*) FROM raw.{source}__{stream}").fetchone() == (1,)  # noqa: S608


# -- concurrency with a rebuild ------------------------------------------------------------------------------


def test_maintenance_during_a_rebuild_never_deletes_a_named_file(
    data_dir: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    lake = data_dir / "lake"
    write_many_pulls(lake, 20)
    originals = _parquet(lake)
    assert refresh_warehouse(data_dir, engine) == 1  # generation 1 names the originals

    started, proceed = threading.Event(), threading.Event()
    import mia.warehouse.raw as raw
    from mia.warehouse.asof import publish_as_of_macros as real

    def paused(conn: duckdb.DuckDBPyConnection) -> None:
        started.set()
        assert proceed.wait(120)
        real(conn)

    monkeypatch.setattr(raw, "publish_as_of_macros", paused)
    errors: list[BaseException] = []

    def guarded(fn: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            try:
                fn()
            except BaseException as exc:
                errors.append(exc)

        return run

    rebuild = threading.Thread(target=guarded(lambda: refresh_warehouse(data_dir, engine)))
    rebuild.start()
    assert started.wait(60)
    building = rebuild_tmp(data_dir / WAREHOUSE_FILE)
    assert building.exists()  # the rebuild in progress has named the originals in its raw views

    job = threading.Thread(target=guarded(lambda: _run_job(lake, engine, lock=REFRESH_LOCK)))
    job.start()
    time.sleep(0.5)
    assert job.is_alive()  # the job waits for the refresh lock
    assert LakeIndex.read(lake).compactions == ()

    # a compaction that does not take the lock (another process) still cannot release: the open rebuild
    # database cannot be checked, so nothing is deleted
    report = run_maintenance(lake, engine)
    assert report.compaction is not None
    assert len(report.compaction.compacted) == 1
    assert report.release_blocked
    assert all((lake / f).exists() for f in originals)

    proceed.set()
    rebuild.join(120)
    job.join(120)
    assert not errors
    named = lake_files_in_use(data_dir)
    assert named is not None
    assert lake / originals[0] in named  # the rebuild read the index before the compaction committed
    assert all(p.exists() for p in named)
    with duckdb.connect(str(data_dir / WAREHOUSE_FILE), read_only=True) as conn:
        assert conn.execute(f"SELECT count(*) FROM {RAW_VIEW}").fetchone() == (20,)  # noqa: S608


def test_a_rebuild_tmp_counts_as_a_reader(data_dir: Path, engine: Engine) -> None:
    lake = data_dir / "lake"
    write_many_pulls(lake, 5)
    originals = _parquet(lake)
    building = rebuild_tmp(data_dir / WAREHOUSE_FILE)
    graph = load_models(models_dir())
    rebuild_warehouse(lake, data_dir / "elsewhere.duckdb", graph)
    (data_dir / "elsewhere.duckdb").rename(building)  # a rebuild of another process, views written

    report = run_maintenance(lake, engine)
    assert report.compaction is not None
    assert len(report.compaction.compacted) == 1
    assert report.released == ()
    assert all((lake / f).exists() for f in originals)

    wal = building.with_name(building.name + ".wal")
    wal.write_bytes(b"")
    assert lake_files_in_use(data_dir) is None  # a rebuild still writing: nothing can be ruled out
    assert run_maintenance(lake, engine).release_blocked
    wal.unlink()

    building.unlink()  # the rebuild finished elsewhere: no reader is left
    report = run_maintenance(lake, engine)
    assert sorted(p.relative_to(lake).as_posix() for p in report.released) == originals


# -- mia compact and the running service ---------------------------------------------------------------------


def test_mia_compact_refuses_while_the_service_runs(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lake = data_dir / "lake"
    write_many_pulls(lake, 3)
    files = sorted(p.relative_to(lake).as_posix() for p in lake.rglob("*") if p.is_file())

    with service_lock(data_dir):
        assert cli.main(["compact", "--data-dir", str(data_dir)]) != 0

    err = capsys.readouterr().err
    assert "lake_maintenance" in err
    assert "service is running" in err
    assert sorted(p.relative_to(lake).as_posix() for p in lake.rglob("*") if p.is_file()) == files
    assert cli.main(["compact", "--data-dir", str(data_dir)]) == 0  # stopped: it compacts
    assert len(LakeIndex.read(lake).compactions) == 1


# -- close window --------------------------------------------------------------------------------------------


def test_a_month_closes_after_at_least_the_default_window(tmp_path: Path) -> None:
    windows = close_windows(shipped_connectors().values())
    assert windows[("google_play", "stats_installs")] == DEFAULT_CLOSE_DAYS  # declares restatement_days: 0
    assert max(windows.values()) > DEFAULT_CLOSE_DAYS  # a longer declared window is kept (Tenjin, Adjust)
    assert min(windows.values()) == DEFAULT_CLOSE_DAYS

    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=lambda: datetime(2026, 11, 2, tzinfo=UTC))
    for d in (1, 2):
        day = date(2026, 10, d)
        batch = pa.RecordBatch.from_pylist([{"source_date": day, "key": "k", "n": d}], schema=SCHEMA)
        writer.write_pull(PullMeta("src", "daily", "acc", day, day), SCHEMA, [batch])
    # the previous month is rewritten daily by some sources: a declared 0-day window does not close it
    report = Compactor(
        lake, clock=lambda: datetime(2026, 11, 15, tzinfo=UTC), close_after_days={("src", "daily"): 0}
    ).compact()
    assert (report.compacted, report.open_months) == ((), 1)
