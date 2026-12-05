# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.15 (SP-01, T-01, ADR-0022/ADR-0025) at demo x1 scale.

The load test (``python -m spikes.sp01 load --scale 100``) produced the numbers in ADR-0025; this suite
keeps the behaviours the decision rests on from regressing with a DuckDB upgrade:

- a READ_ONLY worker cannot open ``mia.duckdb`` while the writer holds it, which is why generations exist;
- both publish methods give a consistent snapshot, appear atomically and switch the pointer;
- the worker's locked settings hold (Parquet only under the lake root, no SET/RESET, no writes or ATTACH),
  spill works under ``memory_limit``, the spill cap and ``max_execution_time`` are enforced;
- killing a busy worker process (cgroup OOM killer) or a worker out-of-memory error does not stop ingestion;
- old generations are pruned, except the newest two and those still in use.
"""

import json
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import duckdb
import pytest

from spikes.sp01 import (
    PUBLISH_METHODS,
    PublishMethod,
    WorkerLimits,
    Writer,
    build_demo_store,
    ingesting,
    ingestion_during_worker_kill,
    max_execution_time_check,
    open_worker,
    prune_generations,
    publish_under_ingestion,
    sql_str,
    worker_command,
)

BACKEND = Path(__file__).resolve().parents[2]
SPILL_QUERY = (
    "SELECT max(rn) FROM (SELECT row_number() OVER (ORDER BY spend, campaign_id, country, source_date) rn "
    "FROM core.ad_daily)"
)


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("sp01")


@pytest.fixture(scope="module")
def writer(data_dir: Path) -> Iterator[Writer]:
    w = Writer(data_dir, memory_limit="1GB", threads=4)
    build_demo_store(w.con, scale=1)
    lake = data_dir / "lake"
    lake.mkdir()
    w.con.execute(f"COPY (SELECT * FROM core.ad_daily LIMIT 1000) TO {sql_str(lake / 'ad.parquet')}")
    w.con.execute(f"COPY (SELECT 1 AS secret) TO {sql_str(data_dir / 'outside.parquet')}")
    yield w
    w.close()


@pytest.fixture(scope="module")
def gen(writer: Writer) -> Path:
    return writer.publish("checkpoint_copy").path


@pytest.fixture
def worker_tmp(tmp_path: Path) -> Path:
    d = tmp_path / "worker-tmp"
    d.mkdir()
    return d


@pytest.fixture
def worker(gen: Path, data_dir: Path, worker_tmp: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    con = open_worker(gen, data_dir / "lake", worker_tmp, WorkerLimits(memory_limit="256MB"))
    yield con
    con.close()


def count(con: duckdb.DuckDBPyConnection, table: str = "core.ad_daily") -> int:
    row = con.execute(f"SELECT count(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def run_worker(args: list[str]) -> list[dict[str, object]]:
    done = subprocess.run(args, cwd=BACKEND, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
    return [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]


# ---------------------------------------------------------------- why generations


def test_worker_process_cannot_open_the_writer_file(writer: Writer, data_dir: Path, worker_tmp: Path) -> None:
    out = run_worker(
        worker_command(writer.db_path, data_dir / "lake", worker_tmp, "SELECT 1", WorkerLimits())
    )
    assert out[0]["event"] == "open_failed", out
    assert "lock" in str(out[0]["message"]).lower()


def test_worker_process_opens_a_published_generation(gen: Path, data_dir: Path, worker_tmp: Path) -> None:
    query = "SELECT count(*) FROM core.ad_daily"
    out = run_worker(worker_command(gen, data_dir / "lake", worker_tmp, query, WorkerLimits(), repeat=2))
    assert [o["event"] for o in out] == ["ready", "ok", "ok"], out


# ---------------------------------------------------------------- publish


@pytest.mark.parametrize("method", PUBLISH_METHODS)
def test_publish_is_an_atomic_consistent_snapshot(writer: Writer, method: PublishMethod) -> None:
    writer.ingest(batch=-1, rows=10)
    at_publish = count(writer.con)
    result = writer.publish(method)
    writer.ingest(batch=-2, rows=10)  # after the snapshot: must not appear in the generation

    assert writer.pointer.current() == (result.n, result.path)
    assert not list(writer.published.glob(".*partial")), "no partial file is left behind"
    assert not Path(str(result.path) + ".wal").exists()
    with duckdb.connect(str(result.path), read_only=True) as g:
        assert count(g) == at_publish
        assert count(g, "core.revenue_events") == count(writer.con, "core.revenue_events")
    assert count(writer.con) == at_publish + 10


@pytest.mark.parametrize("method", PUBLISH_METHODS)
def test_publish_under_ingestion_loses_no_batch(writer: Writer, method: PublishMethod) -> None:
    before = count(writer.con)
    report = publish_under_ingestion(writer, method)
    batches = count(writer.con, "meta.pulls")
    assert report["ingest_errors"] == []
    assert count(writer.con) > before
    assert batches > 1
    with duckdb.connect(str(report["path"]), read_only=True) as g:
        assert before <= count(g) <= count(writer.con)


# ---------------------------------------------------------------- locked worker settings


def test_worker_reads_parquet_only_under_the_lake_root(
    worker: duckdb.DuckDBPyConnection, data_dir: Path
) -> None:
    assert count(worker, f"read_parquet({sql_str(data_dir / 'lake' / 'ad.parquet')})") == 1000
    with pytest.raises(duckdb.PermissionException):
        worker.execute(f"SELECT * FROM read_parquet({sql_str(data_dir / 'outside.parquet')})").fetchall()
    traversal = sql_str(f"{data_dir / 'lake'}/../outside.parquet")
    with pytest.raises(duckdb.PermissionException):
        worker.execute(f"SELECT * FROM read_parquet({traversal})").fetchall()


@pytest.mark.parametrize(
    "statement",
    [
        "SET enable_external_access = true",
        "SET allowed_directories = ['/']",
        "SET lock_configuration = false",
        "RESET lock_configuration",
        "SET memory_limit = '64GB'",
        "SET threads = 64",
        "SET max_execution_time = 0",
        "SET max_temp_directory_size = '1TB'",
        "SET temp_directory = '/'",
        "SET autoload_known_extensions = true",
        "SET allow_community_extensions = true",
    ],
)
def test_worker_configuration_is_locked(worker: duckdb.DuckDBPyConnection, statement: str) -> None:
    with pytest.raises(duckdb.InvalidInputException, match="configuration has been locked"):
        worker.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO core.ad_daily SELECT * FROM core.ad_daily LIMIT 1",
        "DELETE FROM core.ad_daily",
        "CREATE TABLE core.x AS SELECT 1",
        "ATTACH ':memory:' AS m",
        "LOAD httpfs",
        "INSTALL httpfs",
    ],
)
def test_worker_cannot_write_attach_or_load(worker: duckdb.DuckDBPyConnection, statement: str) -> None:
    with pytest.raises(duckdb.Error):
        worker.execute(statement)


def test_worker_attach_of_the_writer_file_is_refused(
    worker: duckdb.DuckDBPyConnection, writer: Writer
) -> None:
    with pytest.raises(duckdb.Error):
        worker.execute(f"ATTACH {sql_str(writer.db_path)} AS w (READ_ONLY)")


def test_worker_spills_under_its_memory_limit(gen: Path, data_dir: Path, worker_tmp: Path) -> None:
    con = open_worker(gen, data_dir / "lake", worker_tmp, WorkerLimits(memory_limit="64MB"))
    try:
        assert con.execute(SPILL_QUERY).fetchone() == (count(con),)
    finally:
        con.close()


def test_worker_spill_cap_is_enforced(gen: Path, data_dir: Path, worker_tmp: Path) -> None:
    limits = WorkerLimits(memory_limit="64MB", max_temp_directory_size="1MB")
    con = open_worker(gen, data_dir / "lake", worker_tmp, limits)
    try:
        with pytest.raises(duckdb.OutOfMemoryException, match="max_temp_directory_size"):
            con.execute(SPILL_QUERY).fetchall()
        assert count(con, "meta.pulls") >= 1  # the worker survives its own out-of-memory error
    finally:
        con.close()


def test_max_execution_time_interrupts_and_keeps_the_worker(
    gen: Path, data_dir: Path, worker_tmp: Path
) -> None:
    result = max_execution_time_check(gen, data_dir / "lake", worker_tmp, limit_ms=500)
    assert result["interrupted"] is True
    assert 0.4 < result["seconds"] < 3.0
    assert result["usable_after"] is True


# ---------------------------------------------------------------- worker failure isolation


def test_killed_worker_does_not_stop_ingestion(
    writer: Writer, gen: Path, data_dir: Path, worker_tmp: Path
) -> None:
    report = ingestion_during_worker_kill(writer, gen, data_dir / "lake", worker_tmp, run_for=1.0)
    assert report["worker_ready"] == "ready"
    assert report["worker_returncode"] == -9
    assert report["ingest_errors"] == []
    assert report["batches_while_worker_ran"] >= 5
    # The supervisor restarts the worker; the generation it had open is intact.
    restarted = open_worker(gen, data_dir / "lake", worker_tmp)
    try:
        assert count(restarted) > 0
    finally:
        restarted.close()


def test_worker_out_of_memory_does_not_stop_ingestion(
    writer: Writer, gen: Path, data_dir: Path, worker_tmp: Path
) -> None:
    con = open_worker(gen, data_dir / "lake", worker_tmp, WorkerLimits(memory_limit="32MB"))
    try:
        with ingesting(writer) as trace:
            with pytest.raises(duckdb.OutOfMemoryException):
                con.execute(
                    "SELECT max(len(l)) FROM (SELECT list(campaign_id || country) AS l FROM core.ad_daily)"
                ).fetchall()
            before = len(trace.times)
            writer.ingest(batch=-3, rows=10)
        assert trace.errors == []
        assert before >= 1
    finally:
        con.close()


def test_ingesting_yields_only_once_the_first_batch_has_landed() -> None:
    """``ingesting`` means "while ingestion is running": on a loaded host the first batch could land after
    a fast block (the 32MB out-of-memory query) had already finished, leaving the trace empty (``0 >= 1``).
    """

    class SlowWriter:
        def ingest(self, batch: int, rows: int = 1000) -> None:
            time.sleep(0.3)

    with ingesting(cast(Writer, SlowWriter())) as trace:
        assert len(trace.times) >= 1
    assert trace.errors == []


def test_ingesting_fails_loudly_when_the_first_batch_has_not_landed(monkeypatch: pytest.MonkeyPatch) -> None:
    """P11.76: when the bounded wait for the first batch runs out, ``ingesting`` must not start the block
    with an empty trace (the out-of-memory test would then fail ``before >= 1`` with no error recorded)."""
    import spikes.sp01 as sp01

    monkeypatch.setattr(sp01, "FIRST_BATCH_WAIT_S", 0.05)
    calls: list[int] = []

    class DelayedFirstWrite:
        def ingest(self, batch: int, rows: int = 1000) -> None:
            calls.append(batch)
            time.sleep(0.5)

    entered = False
    writer = cast(Writer, DelayedFirstWrite())
    with pytest.raises(TimeoutError, match="first ingest batch"), ingesting(writer):
        entered = True
    assert not entered
    assert calls == [0]  # the ingest thread was stopped and joined, not left running


# ---------------------------------------------------------------- retention


def test_prune_keeps_the_newest_two_and_those_in_use(tmp_path: Path) -> None:
    published = tmp_path / "published"
    published.mkdir()
    gens = [published / f"gen-{n}.duckdb" for n in (1, 2, 3, 4, 10)]
    for p in gens:
        p.write_bytes(b"x")
    deleted = prune_generations(published, keep=2, in_use=[gens[1]])
    assert sorted(p.name for p in deleted) == ["gen-1.duckdb", "gen-3.duckdb"]
    assert sorted(p.name for p in published.iterdir()) == ["gen-10.duckdb", "gen-2.duckdb", "gen-4.duckdb"]


def test_harness_runs_as_a_module() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "spikes.sp01", "--help"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert "load" in done.stdout
