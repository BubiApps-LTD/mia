# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.09 (D-22, T-01, ADR-0022/ADR-0025): writer and query worker processes.

- The writer publishes a consistent generation (``published/gen-<n>.duckdb``) and switches the pointer in
  ``state.sqlite`` in one transaction; rows written after the publish are not in it; no partial file stays.
- Retention keeps the newest two generations, the current one and any generation the worker has open;
  a publish requested while one runs is coalesced.
- The worker opens a generation READ_ONLY in a separate process with its own locked limits; it cannot open
  ``mia.duckdb`` while the writer holds it, cannot change a setting, write, attach or read files outside the
  lake root.
- A worker out-of-memory error and a worker killed by the OOM killer do not stop ingestion; the
  supervisor restarts the worker and the next query runs.
- The worker's stdout holds JSON lines only: DuckDB's progress bar (drawn from 2 s on) never reaches it.
"""

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pytest

from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.supervisor import QueryError, QueryTimeout, QueryWorkerSupervisor, WorkerCrashed
from mia.warehouse.generations import GenerationPublisher
from mia.warehouse.worker import WorkerLimits, default_limits, open_generation

ROWS = 200_000
SMALL = WorkerLimits(memory_limit="256MB", threads=2, max_execution_time_ms=20_000)


@dataclass
class Writer:
    data_dir: Path
    conn: duckdb.DuckDBPyConnection
    store: GenerationStore
    publisher: GenerationPublisher
    lock: threading.Lock = field(default_factory=threading.Lock)
    supervisors: list[QueryWorkerSupervisor] = field(default_factory=list)

    @property
    def lake(self) -> Path:
        return self.data_dir / "lake"

    def ingest(self, batch: int, rows: int = 500) -> None:
        with self.lock:
            cur = self.conn.cursor()
            try:
                cur.execute(
                    "INSERT INTO core.events SELECT 'live-' || $1::VARCHAR || '-' || range, range % 7, "
                    "(range % 997)::DECIMAL(38, 9), 'USD' FROM range($2)",
                    [batch, rows],
                )
            finally:
                cur.close()

    def count(self) -> int:
        row = self.conn.cursor().execute("SELECT count(*) FROM core.events").fetchone()
        assert row is not None
        return int(row[0])

    def current_path(self) -> Path | None:
        current = self.store.current()
        return None if current is None else current.path(self.data_dir)


@pytest.fixture
def writer(tmp_path: Path) -> Iterator[Writer]:
    data = tmp_path / "data"
    (data / "lake").mkdir(parents=True)
    engine = open_state(state_path(data))
    store = GenerationStore(engine)
    conn = duckdb.connect(str(data / "mia.duckdb"), config={"memory_limit": "1GB", "threads": 2})
    conn.execute("CREATE SCHEMA core")
    conn.execute(
        "CREATE TABLE core.events AS SELECT 'e-' || range AS event_id, range % 7 AS app, "
        "(range % 997)::DECIMAL(38, 9) AS amount, 'USD' AS currency FROM range($1)",
        [ROWS],
    )
    conn.execute(f"COPY (SELECT 1 AS n) TO '{data / 'lake' / 'inside.parquet'}'")
    conn.execute(f"COPY (SELECT 1 AS n) TO '{tmp_path / 'outside.parquet'}'")
    holder: list[QueryWorkerSupervisor] = []
    publisher = GenerationPublisher(
        conn, data, store, in_use=lambda: frozenset().union(*(s.in_use() for s in holder))
    )
    w = Writer(data, conn, store, publisher, supervisors=holder)
    yield w
    conn.close()
    engine.dispose()


@pytest.fixture
def supervisor(writer: Writer) -> Iterator[QueryWorkerSupervisor]:
    spill = writer.data_dir / "tmp" / "query-worker"
    sup = QueryWorkerSupervisor(writer.lake, spill, writer.current_path, limits=SMALL)
    writer.supervisors.append(sup)
    with sup:
        yield sup


@contextlib.contextmanager
def ingesting(writer: Writer, interval: float = 0.02) -> Iterator[tuple[list[float], list[str]]]:
    times: list[float] = []
    errors: list[str] = []
    stop = threading.Event()

    def loop() -> None:
        batch = 0
        while not stop.is_set():
            try:
                writer.ingest(batch)
                times.append(time.perf_counter())
            except duckdb.Error as e:
                errors.append(f"{type(e).__name__}: {e}")
            batch += 1
            stop.wait(interval)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    try:
        yield times, errors
    finally:
        stop.set()
        t.join()


def gen_count(path: Path) -> int:
    with duckdb.connect(str(path), read_only=True) as g:
        row = g.execute("SELECT count(*) FROM core.events").fetchone()
    assert row is not None
    return int(row[0])


# ---------------------------------------------------------------- publish and pointer


def test_publish_is_a_consistent_snapshot_and_switches_the_pointer(writer: Writer) -> None:
    assert writer.store.current() is None
    gen = writer.publisher.publish()
    assert gen is not None
    writer.ingest(batch=1, rows=10)  # after the snapshot

    path = gen.path(writer.data_dir)
    assert path == writer.data_dir / "published" / "gen-1.duckdb"
    assert writer.store.current() == gen
    assert gen_count(path) == ROWS
    assert writer.count() == ROWS + 10
    assert not list(writer.publisher.published.glob(".*"))  # no partial or WAL left behind
    assert not path.with_name(path.name + ".wal").exists()


def test_publish_under_ingestion_blocks_no_write(writer: Writer) -> None:
    with ingesting(writer) as (times, errors):
        time.sleep(0.1)
        before = len(times)
        gen = writer.publisher.publish()
        time.sleep(0.1)
    assert gen is not None
    assert errors == []
    assert len(times) > before
    assert ROWS <= gen_count(gen.path(writer.data_dir)) <= writer.count()


def test_pointer_names_only_complete_files_and_numbers_are_never_reused(writer: Writer) -> None:
    (writer.publisher.published / "gen-7.duckdb").write_bytes(b"left by a crash before the switch")
    (writer.publisher.published / ".gen-8.duckdb.partial").write_bytes(b"half")
    gen = writer.publisher.publish()
    assert gen is not None
    assert gen.n == 8
    assert writer.store.current() == gen
    assert gen_count(gen.path(writer.data_dir)) == ROWS


def test_retention_keeps_the_newest_two(writer: Writer) -> None:
    for _ in range(4):
        writer.publisher.publish()
    files = sorted(p.name for p in writer.publisher.published.glob("gen-*.duckdb"))
    assert files == ["gen-3.duckdb", "gen-4.duckdb"]
    assert [g.n for g in writer.store.live()] == [4, 3]
    current = writer.store.current()
    assert current is not None
    assert current.n == 4


def test_retention_keeps_the_generation_the_worker_has_open(
    writer: Writer, supervisor: QueryWorkerSupervisor
) -> None:
    writer.publisher.publish()
    assert supervisor.query("SELECT count(*) FROM core.events").generation.name == "gen-1.duckdb"
    held = writer.data_dir / "published" / "gen-1.duckdb"
    for _ in range(3):
        writer.publisher.publish()
    assert supervisor.in_use() == {held}
    assert held.exists()
    assert sorted(p.name for p in writer.publisher.published.glob("gen-*.duckdb")) == [
        "gen-1.duckdb", "gen-3.duckdb", "gen-4.duckdb",
    ]  # fmt: skip
    # The next query moves the worker to the current generation; the next publish prunes gen-1.
    assert supervisor.query("SELECT 1").generation.name == "gen-4.duckdb"
    writer.publisher.publish()
    assert not held.exists()


def test_a_publish_requested_while_one_runs_is_coalesced(
    writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher = writer.publisher
    original = publisher._publish_once
    entered, release = threading.Event(), threading.Event()
    calls = 0

    def slow() -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            release.wait(5)
        return original()

    monkeypatch.setattr(publisher, "_publish_once", slow)
    results: list[object] = []
    first = threading.Thread(target=lambda: results.append(publisher.publish()))
    first.start()
    assert entered.wait(5)
    assert publisher.publish() is None  # coalesced
    assert publisher.publish() is None  # coalesced into the same follow-up
    release.set()
    first.join(10)
    assert calls == 2
    assert publisher.publishes == 2
    current = writer.store.current()
    assert current is not None
    assert current.n == 2


# ---------------------------------------------------------------- worker: separate process, locked limits


def test_worker_process_cannot_open_the_writer_file(writer: Writer, tmp_path: Path) -> None:
    writer_file = writer.data_dir / "mia.duckdb"
    with QueryWorkerSupervisor(writer.lake, tmp_path / "spill", lambda: writer_file, limits=SMALL) as sup:
        with pytest.raises(QueryError, match=r"(?i)lock"):
            sup.query("SELECT count(*) FROM core.events")
        assert sup.in_use() == frozenset()


def test_worker_spill_folder_must_not_be_under_the_lake(writer: Writer) -> None:
    gen = writer.publisher.publish()
    assert gen is not None
    with pytest.raises(ValueError, match="lake"):
        open_generation(gen.path(writer.data_dir), writer.lake, writer.lake / "spill", SMALL)


def test_worker_runs_in_its_own_process_with_its_own_limits(
    writer: Writer, supervisor: QueryWorkerSupervisor
) -> None:
    writer.publisher.publish()
    result = supervisor.query(
        "SELECT current_setting('memory_limit'), current_setting('threads'), "
        "current_setting('max_execution_time'), current_setting('enable_external_access'), "
        "current_setting('lock_configuration'), current_setting('access_mode')"
    )
    memory, threads, max_ms, external, locked, mode = result.rows[0]
    assert memory.replace(" ", "") in {"244.1MiB", "256.0MB", "256MB"}
    assert int(threads) == 2
    assert int(max_ms) == 20_000
    assert str(external).lower() == "false"
    assert str(locked).lower() == "true"
    assert str(mode).lower() == "read_only"
    assert supervisor.pid is not None
    assert supervisor.pid != os.getpid()
    # The writer's own instance is untouched by the worker's settings.
    writer_mem = writer.conn.execute("SELECT current_setting('memory_limit')").fetchone()
    assert writer_mem is not None
    assert writer_mem[0] != memory


@pytest.mark.parametrize(
    "sql",
    [
        "SET memory_limit = '64GB'",
        "SET enable_external_access = true",
        "RESET lock_configuration",
        "SET allowed_directories = ['/']",
        "INSERT INTO core.events VALUES ('x', 1, 1, 'USD')",
        "CREATE TABLE core.x AS SELECT 1",
        "ATTACH ':memory:' AS m",
        "LOAD httpfs",
    ],
)
def test_worker_refuses_setting_changes_writes_and_attach(
    writer: Writer, supervisor: QueryWorkerSupervisor, sql: str
) -> None:
    writer.publisher.publish()
    with pytest.raises(QueryError):
        supervisor.query(sql)
    assert supervisor.query("SELECT 1").rows == ((1,),)
    assert supervisor.restarts == 0


def test_worker_reads_parquet_only_under_the_lake_root(
    writer: Writer, supervisor: QueryWorkerSupervisor, tmp_path: Path
) -> None:
    writer.publisher.publish()
    inside = supervisor.query(f"SELECT n FROM read_parquet('{writer.lake / 'inside.parquet'}')")  # noqa: S608
    assert inside.rows == ((1,),)
    for path in (tmp_path / "outside.parquet", f"{writer.lake}/../../outside.parquet"):
        with pytest.raises(QueryError, match="Permission"):
            supervisor.query(f"SELECT * FROM read_parquet('{path}')")  # noqa: S608 - test paths
    with pytest.raises(QueryError):
        supervisor.query(f"ATTACH '{writer.data_dir / 'mia.duckdb'}' AS w (READ_ONLY)")


def test_worker_follows_the_pointer(writer: Writer, supervisor: QueryWorkerSupervisor) -> None:
    writer.publisher.publish()
    assert supervisor.query("SELECT count(*) FROM core.events").rows == ((ROWS,),)
    writer.ingest(batch=1, rows=10)
    writer.publisher.publish()
    second = supervisor.query("SELECT count(*) FROM core.events")
    assert second.rows == ((ROWS + 10,),)
    assert second.generation.name == "gen-2.duckdb"


def test_worker_writes_open_interval_ends_as_infinity(
    writer: Writer, supervisor: QueryWorkerSupervisor
) -> None:
    """P15.13: an infinite TIMESTAMPTZ/DATE cell reads 'infinity', not the client's 9999-12-31 sentinel."""
    writer.publisher.publish()
    result = supervisor.query(
        "SELECT CAST('infinity' AS TIMESTAMPTZ) AS a, CAST('-infinity' AS TIMESTAMPTZ) AS b, "
        "CAST('infinity' AS DATE) AS d, TIMESTAMPTZ '2026-12-09 12:00:00+00' AS t, "
        "CAST('-infinity' AS DATE) AS e, CAST('infinity' AS TIMESTAMP) AS n"
    )
    (row,) = result.rows
    assert row[0] == "infinity"
    assert row[1] == "-infinity"
    assert row[2] == "infinity"
    finite = row[3]
    assert isinstance(finite, str)
    assert finite.startswith("2026-12-09")
    assert re.search(r"[+-]\d{2}:\d{2}$", finite), finite  # a finite value keeps its UTC offset
    assert row[4] == "-infinity"
    assert row[5] == "infinity"


def test_a_slow_query_writes_json_lines_only(tmp_path: Path) -> None:
    generation, lake, spill = tmp_path / "gen.duckdb", tmp_path / "lake", tmp_path / "spill"
    lake.mkdir()
    spill.mkdir()
    with duckdb.connect(str(generation)) as conn:
        conn.execute("CREATE TABLE t AS SELECT range AS i FROM range(90000)")
    slow = "SELECT sum(CAST(hash(a.i * b.i) AS HUGEINT)) FROM t AS a, t AS b WHERE a.i * b.i % 7 <> 8"
    requests = [
        {"op": "open", "generation": str(generation)},
        {"op": "query", "id": 1, "sql": slow, "timeout_ms": 4_000},  # minutes of work: stopped after 4 s
    ]
    proc = subprocess.run(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "mia.warehouse.worker", "--lake", str(lake), "--tmp", str(spill)],
        input="".join(json.dumps(r) + "\n" for r in requests).encode(),
        stdout=subprocess.PIPE,
        timeout=120,
        check=False,
    )
    lines = proc.stdout.decode().splitlines()
    assert [line[:80] for line in lines if not line.startswith("{")] == []
    assert [json.loads(line)["event"] for line in lines] == ["ready", "opened", "error"]


def test_no_generation_yet_is_an_error_not_a_crash(supervisor: QueryWorkerSupervisor) -> None:
    with pytest.raises(QueryError, match="NoGeneration"):
        supervisor.query("SELECT 1")


def test_worker_environment_is_scrubbed(
    writer: Writer, supervisor: QueryWorkerSupervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIA_TEST_SECRET_PATH", "/run/secrets/x")
    env = QueryWorkerSupervisor._env()
    assert env
    assert all(not k.startswith("MIA_") for k in env)
    writer.publisher.publish()
    assert supervisor.query("SELECT 1").rows == ((1,),)


def test_default_limits_take_a_share_of_the_machine() -> None:
    limits = default_limits()
    assert limits.memory_limit.endswith("MB")
    assert 1 <= limits.threads <= max(1, (os.cpu_count() or 2) // 2)
    assert limits.max_execution_time_ms == 120_000


# ---------------------------------------------------------------- worker failure does not stop ingestion


def test_worker_out_of_memory_does_not_stop_ingestion(writer: Writer, tmp_path: Path) -> None:
    writer.publisher.publish()
    tight = WorkerLimits(memory_limit="32MB", threads=1, max_execution_time_ms=20_000)
    with QueryWorkerSupervisor(writer.lake, tmp_path / "spill", writer.current_path, limits=tight) as sup:
        with ingesting(writer) as (times, errors):
            time.sleep(0.1)
            before = len(times)
            with pytest.raises(QueryError, match="OutOfMemory"):
                sup.query(
                    "SELECT len(l) FROM (SELECT list(event_id || i::VARCHAR) AS l "
                    "FROM core.events, range(100) t(i))"
                )
            time.sleep(0.1)
            after = len(times)
        assert errors == []
        assert after > before
        assert sup.restarts == 0  # the worker survived its own out-of-memory error
        assert sup.query("SELECT count(*) FROM core.events").rows == ((ROWS,),)


def test_killed_worker_does_not_stop_ingestion_and_is_restarted(
    writer: Writer, supervisor: QueryWorkerSupervisor
) -> None:
    writer.publisher.publish()
    supervisor.query("SELECT 1")
    victim = supervisor.pid
    assert victim is not None
    hog = "SELECT i % 1000003 AS k, list(i) FROM range(4000000000) t(i) GROUP BY k"
    outcome: list[BaseException] = []

    def run_hog() -> None:
        try:
            supervisor.query(hog)
        except QueryError as e:
            outcome.append(e)

    with ingesting(writer) as (times, errors):
        q = threading.Thread(target=run_hog)
        q.start()
        time.sleep(0.5)
        before = len(times)
        os.kill(victim, signal.SIGKILL)  # what the cgroup OOM killer does
        q.join(30)
        time.sleep(0.3)
        writer.ingest(batch=-1, rows=10)
        after = len(times)
    assert errors == []
    assert after > before
    assert len(outcome) == 1
    assert isinstance(outcome[0], WorkerCrashed)
    assert supervisor.restarts == 1
    assert supervisor.pid not in (None, victim)
    assert supervisor.query("SELECT count(*) > 0 FROM core.events").rows == ((True,),)
    # The writer kept every batch.
    assert writer.count() >= ROWS + 10


def test_a_query_past_the_callers_deadline_restarts_the_worker(
    writer: Writer, supervisor: QueryWorkerSupervisor
) -> None:
    writer.publisher.publish()
    with ingesting(writer) as (_, errors), pytest.raises(QueryTimeout):
        supervisor.query("SELECT sum(i) FROM range(100000000000) t(i)", timeout=0.5)
    assert errors == []
    assert supervisor.restarts == 1
    assert supervisor.query("SELECT 2").rows == ((2,),)


def test_max_execution_time_is_the_instance_ceiling(writer: Writer, tmp_path: Path) -> None:
    writer.publisher.publish()
    limits = WorkerLimits(memory_limit="256MB", threads=1, max_execution_time_ms=500)
    with QueryWorkerSupervisor(writer.lake, tmp_path / "spill", writer.current_path, limits=limits) as sup:
        started = time.perf_counter()
        with pytest.raises(QueryError, match="Interrupt"):
            sup.query("SELECT sum(i) FROM range(100000000000) t(i)")
        assert time.perf_counter() - started < 5
        assert sup.restarts == 0
        assert sup.query("SELECT 3").rows == ((3,),)
