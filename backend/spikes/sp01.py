# SPDX-License-Identifier: AGPL-3.0-only

"""SP-01 spike: writer process, query worker process and read-only published generations (DuckDB 2.0.0).

The harness models the ADR-0022 process model with the smallest moving parts that answer the spike:

- ``Writer`` owns ``mia.duckdb`` (T-01), ingests batches and publishes a consistent generation
  (``published/gen-<n>.duckdb``) with one of two methods, then switches the "current generation" pointer
  in ``state.sqlite`` atomically.
- ``open_worker`` opens a generation ``READ_ONLY`` with its own limits and the locked sandbox settings
  (external access off, ``allowed_directories`` = lake root, no extension autoload, then
  ``lock_configuration``).
- ``python -m spikes.sp01 worker ...`` runs the worker as a separate process, so the harness can kill it
  the way the cgroup OOM killer does and show that ingestion does not stop.
- ``python -m spikes.sp01 load --scale 100`` is the load test (demo data x100) whose numbers are recorded
  in ADR-0025. ``tests/spikes/test_sp01_generations.py`` runs the same checks at a small scale.

The synthetic store has the shape of the demo data (6 apps, 2 years, campaign x day x country ad facts,
revenue events, provenance columns, DECIMAL money). It holds no metric: only source-shaped raw values.
"""

import argparse
import contextlib
import json
import os
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Collection, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import duckdb

PublishMethod = Literal["checkpoint_copy", "copy_database"]
PUBLISH_METHODS: tuple[PublishMethod, ...] = ("checkpoint_copy", "copy_database")

# Demo x1 shape: 6 apps, 48 campaigns, 730 days, 30 countries, 60 revenue events per app and day.
DEMO_APPS = 6
DEMO_CAMPAIGNS = 48
DEMO_DAYS = 730
DEMO_COUNTRIES = 30
DEMO_EVENTS_PER_APP_DAY = 60

# Representative agent queries for the p95 measurement (aggregation is the agent's, never MIA's: U-01).
AGENT_QUERIES: dict[str, str] = {
    "spend_by_network_month": (
        "SELECT network, currency, date_trunc('month', source_date) AS m, sum(spend) "
        "FROM core.ad_daily GROUP BY ALL ORDER BY ALL"
    ),
    "installs_top_countries_90d": (
        "SELECT country, sum(installs) AS n FROM core.ad_daily "
        "WHERE source_date >= DATE '2026-08-01' GROUP BY country ORDER BY n DESC LIMIT 10"
    ),
    "revenue_by_app_day_30d": (
        "SELECT app_id, source_date, currency, sum(amount) FROM core.revenue_events "
        "WHERE source_date >= DATE '2026-10-01' GROUP BY ALL ORDER BY ALL"
    ),
}


def sql_str(value: str | Path) -> str:
    """Quote a value as a SQL string literal (paths in ATTACH/SET cannot be bound as parameters)."""
    return "'" + str(value).replace("'", "''") + "'"


# ---------------------------------------------------------------- store


def build_demo_store(con: duckdb.DuckDBPyConnection, scale: int) -> dict[str, int]:
    """Create the demo-shaped ``core``/``meta`` tables at ``scale`` x the demo volume; return row counts."""
    campaigns = DEMO_CAMPAIGNS * scale
    events = DEMO_APPS * DEMO_DAYS * DEMO_EVENTS_PER_APP_DAY * scale
    con.execute("CREATE SCHEMA IF NOT EXISTS core; CREATE SCHEMA IF NOT EXISTS meta")
    con.execute(f"""
        CREATE TABLE core.ad_daily AS
        WITH c AS (SELECT range AS cid FROM range({campaigns})),
             d AS (SELECT range::INTEGER AS di FROM range({DEMO_DAYS})),
             k AS (SELECT range AS kid FROM range({DEMO_COUNTRIES}))
        SELECT 'cmp-' || cid AS campaign_id,
               'app-' || (cid % {DEMO_APPS}) AS app_id,
               ['apple_ads', 'google_ads', 'meta_ads', 'tiktok_ads'][(cid % 4) + 1] AS network,
               DATE '2024-11-01' + di AS source_date,
               'UTC' AS source_tz,
               'C' || lpad(kid::VARCHAR, 2, '0') AS country,
               ((hash(cid, di, kid) % 100000)::DECIMAL(38, 9) / 100) AS spend,
               CASE cid % 3 WHEN 0 THEN 'USD' WHEN 1 THEN 'EUR' ELSE 'TRY' END AS currency,
               (hash(cid, di, kid, 1) % 50000)::BIGINT AS impressions,
               (hash(cid, di, kid, 2) % 2000)::BIGINT AS clicks,
               (hash(cid, di, kid, 3) % 300)::BIGINT AS installs,
               'pull-0' AS pull_id,
               TIMESTAMPTZ '2026-10-30 00:00:00+00' AS pulled_at
        FROM c, d, k
    """)
    con.execute(f"""
        CREATE TABLE core.revenue_events AS
        SELECT 'evt-' || range AS event_id,
               'app-' || (range % {DEMO_APPS}) AS app_id,
               DATE '2024-11-01' + ((range // {DEMO_APPS}) % {DEMO_DAYS})::INTEGER AS source_date,
               'UTC' AS source_tz,
               ((hash(range) % 5000)::DECIMAL(38, 9) / 100) AS amount,
               CASE range % 2 WHEN 0 THEN 'USD' ELSE 'EUR' END AS currency,
               'pull-0' AS pull_id,
               TIMESTAMPTZ '2026-10-30 00:00:00+00' AS pulled_at
        FROM range({events})
    """)
    con.execute(
        "CREATE TABLE meta.pulls AS SELECT 'pull-0' AS pull_id, TIMESTAMPTZ '2026-10-30 00:00:00+00' AS at"
    )
    con.execute("CHECKPOINT")
    return {
        "core.ad_daily": campaigns * DEMO_DAYS * DEMO_COUNTRIES,
        "core.revenue_events": events,
    }


# ---------------------------------------------------------------- generation pointer (state.sqlite)


class GenerationPointer:
    """The "current generation" pointer in ``state.sqlite``; switched in one transaction."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS current_generation "
                "(id INTEGER PRIMARY KEY CHECK (id = 1), n INTEGER NOT NULL, path TEXT NOT NULL)"
            )

    def switch(self, n: int, gen_path: Path) -> None:
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO current_generation (id, n, path) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET n = excluded.n, path = excluded.path",
                (n, str(gen_path)),
            )

    def current(self) -> tuple[int, Path] | None:
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT n, path FROM current_generation WHERE id = 1").fetchone()
        return None if row is None else (int(row[0]), Path(row[1]))


# ---------------------------------------------------------------- writer


@dataclass(frozen=True, slots=True)
class PublishResult:
    n: int
    method: PublishMethod
    path: Path
    seconds: float
    gen_bytes: int
    store_bytes: int


class Writer:
    """Sole owner of ``mia.duckdb``. Writes go through ``lock``; ``checkpoint_copy`` holds it to copy."""

    def __init__(self, data_dir: Path, *, memory_limit: str = "1GB", threads: int = 4) -> None:
        self.data_dir = data_dir
        self.db_path = data_dir / "mia.duckdb"
        self.published = data_dir / "published"
        self.published.mkdir(parents=True, exist_ok=True)
        self.pointer = GenerationPointer(data_dir / "state.sqlite")
        self.con = duckdb.connect(
            str(self.db_path), config={"memory_limit": memory_limit, "threads": threads}
        )
        self.lock = threading.Lock()
        self._n = max((generation_number(p) for p in self.published.glob("gen-*.duckdb")), default=0)

    def close(self) -> None:
        self.con.close()

    def ingest(self, batch: int, rows: int = 1000) -> None:
        """Append one pull's rows (a stand-in for a connector batch) under the write lock."""
        with self.lock:
            cur = self.con.cursor()
            try:
                cur.execute(
                    f"""INSERT INTO core.ad_daily
                    SELECT 'cmp-live-' || (range % 7), 'app-' || (range % {DEMO_APPS}), 'meta_ads',
                           DATE '2026-10-30', 'UTC', 'C' || lpad((range % {DEMO_COUNTRIES})::VARCHAR, 2, '0'),
                           (range % 997)::DECIMAL(38, 9), 'USD', range, range % 50, range % 5,
                           'pull-live-' || $1::VARCHAR, now()
                    FROM range($2)""",
                    [batch, rows],
                )
                cur.execute("INSERT INTO meta.pulls VALUES ('pull-live-' || $1::VARCHAR, now())", [batch])
            finally:
                cur.close()

    def publish(self, method: PublishMethod) -> PublishResult:
        """Publish a consistent generation and switch the pointer; the file appears atomically."""
        self._n += 1
        n = self._n
        final = self.published / f"gen-{n}.duckdb"
        partial = self.published / f".gen-{n}.duckdb.partial"
        t0 = time.perf_counter()
        if method == "checkpoint_copy":
            # Writes are blocked for the copy: the file must not change under it.
            with self.lock:
                self.con.execute("CHECKPOINT")
                shutil.copyfile(self.db_path, partial)
        else:
            # A transaction snapshot: ingestion keeps running (MVCC) while the copy is written.
            cur = self.con.cursor()
            try:
                alias = f"gen_{n}"
                cur.execute(f"ATTACH {sql_str(partial)} AS {alias}")
                cur.execute(f"COPY FROM DATABASE mia TO {alias}")
                cur.execute(f"DETACH {alias}")
            finally:
                cur.close()
        with open(partial, "rb") as f:
            os.fsync(f.fileno())
        os.replace(partial, final)
        self.pointer.switch(n, final)
        seconds = time.perf_counter() - t0
        return PublishResult(n, method, final, seconds, final.stat().st_size, self.db_path.stat().st_size)


def generation_number(path: Path) -> int:
    return int(path.name.removeprefix("gen-").removesuffix(".duckdb"))


def prune_generations(published: Path, *, keep: int = 2, in_use: Collection[Path] = ()) -> list[Path]:
    """Delete generations older than the newest ``keep`` unless a worker still has them open."""
    gens = sorted(published.glob("gen-*.duckdb"), key=generation_number, reverse=True)
    busy = {p.resolve() for p in in_use}
    deleted = []
    for p in gens[keep:]:
        if p.resolve() not in busy:
            p.unlink()
            deleted.append(p)
    return deleted


# ---------------------------------------------------------------- query worker


@dataclass(frozen=True, slots=True)
class WorkerLimits:
    memory_limit: str = "512MB"
    threads: int = 2
    max_execution_time_ms: int = 30_000
    max_temp_directory_size: str = "2GB"


DEFAULT_LIMITS = WorkerLimits()


def open_worker(
    gen_path: Path, lake_root: Path, temp_dir: Path, limits: WorkerLimits = DEFAULT_LIMITS
) -> duckdb.DuckDBPyConnection:
    """Open a generation READ_ONLY with the worker's own limits and the locked sandbox settings.

    ``allowed_directories`` cannot be passed at connect time ("before the database is started") and
    ``max_temp_directory_size`` is only enforced when SET, so both are SET after the open, followed by
    ``enable_external_access = false`` and ``lock_configuration = true``. DuckDB adds ``temp_directory``
    to ``allowed_directories`` by itself, so the spill directory must be private to the worker.
    """
    con = duckdb.connect(
        str(gen_path),
        read_only=True,
        config={
            "memory_limit": limits.memory_limit,
            "threads": limits.threads,
            "max_execution_time": limits.max_execution_time_ms,
            "temp_directory": str(temp_dir),
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
            "allow_community_extensions": False,
        },
    )
    # Passed in ``config`` the spill cap is reported by current_setting() but not enforced (DuckDB 2.0.0).
    con.execute(f"SET max_temp_directory_size = {sql_str(limits.max_temp_directory_size)}")
    con.execute(f"SET allowed_directories = [{sql_str(str(lake_root).rstrip('/') + '/')}]")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def worker_command(
    gen_path: Path, lake_root: Path, temp_dir: Path, query: str, limits: WorkerLimits, repeat: int = 1
) -> list[str]:
    return [
        sys.executable, "-m", "spikes.sp01", "worker",
        "--gen", str(gen_path), "--lake", str(lake_root), "--tmp", str(temp_dir),
        "--memory", limits.memory_limit, "--threads", str(limits.threads),
        "--max-ms", str(limits.max_execution_time_ms), "--query", query, "--repeat", str(repeat),
    ]  # fmt: skip


def _worker_main(args: argparse.Namespace) -> int:
    limits = WorkerLimits(args.memory, args.threads, args.max_ms)
    try:
        con = open_worker(Path(args.gen), Path(args.lake), Path(args.tmp), limits)
    except duckdb.Error as e:
        print(json.dumps({"event": "open_failed", "error": type(e).__name__, "message": str(e)[:300]}))
        return 3
    print(json.dumps({"event": "ready"}), flush=True)
    for _ in range(args.repeat):
        t0 = time.perf_counter()
        try:
            rows = con.execute(args.query).fetchall()
            out: dict[str, Any] = {"event": "ok", "rows": len(rows)}
        except duckdb.Error as e:
            out = {"event": "error", "error": type(e).__name__, "message": str(e)[:300]}
        out["seconds"] = time.perf_counter() - t0
        print(json.dumps(out), flush=True)
    return 0


# ---------------------------------------------------------------- experiments


FIRST_BATCH_WAIT_S = 60.0  # bound on waiting for the first ingest batch; past it ``ingesting`` raises


@dataclass(slots=True)
class IngestTrace:
    times: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def max_gap(self) -> float:
        return self.max_gap_between(float("-inf"), float("inf"))

    def max_gap_between(self, start: float, end: float) -> float:
        """Largest gap between consecutive batches whose later batch landed in ``(start, end]``."""
        pairs = zip(self.times, self.times[1:], strict=False)
        return max((b - a for a, b in pairs if start < b <= end), default=0.0)


@contextlib.contextmanager
def ingesting(writer: Writer, *, interval: float = 0.05, rows: int = 1000) -> Iterator[IngestTrace]:
    """Run ingestion in a background thread for the duration of the block and record each batch time.

    The block starts only once the first batch has landed (or failed), so ingestion is already running when
    the block's work begins; on a loaded host the thread could otherwise start after a fast block ended.
    If neither happens within ``FIRST_BATCH_WAIT_S`` the block does not start: ``TimeoutError`` is raised.
    """
    trace = IngestTrace()
    stop = threading.Event()
    first = threading.Event()

    def loop() -> None:
        batch = 0
        while not stop.is_set():
            try:
                writer.ingest(batch, rows)
                trace.times.append(time.perf_counter())
            except duckdb.Error as e:  # recorded, the experiment asserts on it
                trace.errors.append(f"{type(e).__name__}: {e}")
            finally:
                first.set()
            batch += 1
            stop.wait(interval)

    t = threading.Thread(target=loop, name="sp01-ingest", daemon=True)
    t.start()
    if not first.wait(FIRST_BATCH_WAIT_S):
        # Starting the block now would measure nothing: the trace is empty and no error is recorded.
        stop.set()
        t.join()
        raise TimeoutError(f"no first ingest batch landed (or failed) within {FIRST_BATCH_WAIT_S} s")
    try:
        yield trace
    finally:
        stop.set()
        t.join()


def ingestion_during_worker_kill(
    writer: Writer, gen_path: Path, lake_root: Path, temp_dir: Path, *, run_for: float = 1.0
) -> dict[str, Any]:
    """Kill a busy worker process with SIGKILL (what the cgroup OOM killer does) during ingestion."""
    hog = "SELECT i % 1000003 AS k, list(i) FROM range(4000000000) t(i) GROUP BY k"
    limits = WorkerLimits(memory_limit="1GB", threads=2, max_execution_time_ms=0)
    with ingesting(writer) as trace:
        time.sleep(run_for / 2)
        before = len(trace.times)
        started = time.perf_counter()
        proc = subprocess.Popen(  # noqa: S603 - argv built from our own paths, no shell
            worker_command(gen_path, lake_root, temp_dir, hog, limits),
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        ready = proc.stdout.readline()
        time.sleep(run_for)
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        killed = time.perf_counter()
        during = len(trace.times) - before
        time.sleep(run_for / 2)
    return {
        "worker_ready": json.loads(ready).get("event") if ready else None,
        "worker_returncode": proc.returncode,
        "batches_total": len(trace.times),
        "batches_while_worker_ran": during,
        "max_ingest_gap_before_s": trace.max_gap_between(float("-inf"), started),
        "max_ingest_gap_while_worker_ran_s": trace.max_gap_between(started, killed),
        "max_ingest_gap_after_kill_s": trace.max_gap_between(killed, float("inf")),
        "ingest_errors": trace.errors,
    }


def publish_under_ingestion(writer: Writer, method: PublishMethod) -> dict[str, Any]:
    with ingesting(writer, interval=0.02) as trace:
        time.sleep(0.2)
        result = writer.publish(method)
        time.sleep(0.2)
    return {
        **{k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(result).items()},
        "max_ingest_gap_s": trace.max_gap,
        "ingest_errors": trace.errors,
    }


def max_execution_time_check(
    gen_path: Path, lake_root: Path, temp_dir: Path, *, limit_ms: int
) -> dict[str, Any]:
    """Run a query that never finishes in time; report whether and when the worker interrupted it."""
    con = open_worker(gen_path, lake_root, temp_dir, WorkerLimits(max_execution_time_ms=limit_ms))
    t0 = time.perf_counter()
    try:
        con.execute("SELECT sum(i) FROM range(100000000000) t(i)").fetchall()
        result: dict[str, Any] = {"interrupted": False}
    except duckdb.InterruptException as e:
        result = {"interrupted": True, "message": str(e)}
    result.update(limit_ms=limit_ms, seconds=time.perf_counter() - t0)
    # The connection is still usable after the interrupt.
    result["usable_after"] = con.execute("SELECT count(*) FROM meta.pulls").fetchone() is not None
    con.close()
    return result


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else values[0]


def load_test(work: Path, scale: int, runs: int) -> dict[str, Any]:
    """The SP-01 load test: build demo x``scale``, publish both ways, query p95, kill a worker."""
    shutil.rmtree(work, ignore_errors=True)
    lake, tmp = work / "lake", work / "worker-tmp"
    for d in (lake, tmp):
        d.mkdir(parents=True)
    out: dict[str, Any] = {"duckdb": duckdb.__version__, "scale": scale, "cpus": os.cpu_count()}
    writer = Writer(work, memory_limit="2GB", threads=8)
    t0 = time.perf_counter()
    out["rows"] = build_demo_store(writer.con, scale)
    out["build_s"] = time.perf_counter() - t0
    writer.con.execute(f"COPY (SELECT * FROM core.ad_daily LIMIT 100000) TO {sql_str(lake / 'ad.parquet')}")
    out["publish"] = [publish_under_ingestion(writer, m) for m in (*PUBLISH_METHODS, "checkpoint_copy")]
    gen = writer.pointer.current()
    assert gen is not None
    t0 = time.perf_counter()
    worker = open_worker(gen[1], lake, tmp, WorkerLimits(memory_limit="1GB", threads=4))
    out["worker_open_s"] = time.perf_counter() - t0
    timings: dict[str, list[float]] = {name: [] for name in AGENT_QUERIES}
    with ingesting(writer) as trace:
        for _ in range(runs):
            for name, q in AGENT_QUERIES.items():
                t1 = time.perf_counter()
                worker.execute(q).fetchall()
                timings[name].append(time.perf_counter() - t1)
        t1 = time.perf_counter()
        worker.execute(f"SELECT count(*) FROM read_parquet({sql_str(lake / 'ad.parquet')})").fetchall()
        out["parquet_read_locked_s"] = time.perf_counter() - t1
    out["query_p95_s"] = {name: p95(v) for name, v in timings.items()}
    out["ingest_max_gap_during_queries_s"] = trace.max_gap
    worker.close()
    out["max_execution_time"] = max_execution_time_check(gen[1], lake, tmp, limit_ms=3000)
    out["worker_kill"] = ingestion_during_worker_kill(writer, gen[1], lake, tmp, run_for=4.0)
    out["pruned"] = [p.name for p in prune_generations(writer.published, keep=2)]
    out["disk_bytes"] = {
        "store": writer.db_path.stat().st_size,
        "published": sum(p.stat().st_size for p in writer.published.glob("gen-*.duckdb")),
    }
    writer.close()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m spikes.sp01")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("worker", help="run queries as the query worker process")
    w.add_argument("--gen", required=True)
    w.add_argument("--lake", required=True)
    w.add_argument("--tmp", required=True)
    w.add_argument("--memory", default="512MB")
    w.add_argument("--threads", type=int, default=2)
    w.add_argument("--max-ms", type=int, default=30_000)
    w.add_argument("--query", required=True)
    w.add_argument("--repeat", type=int, default=1)
    lt = sub.add_parser("load", help="SP-01 load test")
    lt.add_argument("--work", required=True, help="scratch directory (deleted and recreated)")
    lt.add_argument("--scale", type=int, default=100)
    lt.add_argument("--runs", type=int, default=20)
    lt.add_argument("--keep", action="store_true", help="keep the scratch directory")
    args = ap.parse_args(argv)
    if args.cmd == "worker":
        return _worker_main(args)
    work = Path(args.work)
    try:
        print(json.dumps(load_test(work, args.scale, args.runs), indent=2, default=str))
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
