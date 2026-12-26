# SPDX-License-Identifier: AGPL-3.0-only

"""perf:bench (P3.15): the performance targets of docs/operations/performance.md on synthetic data.

The data is the demo world scaled to **20 apps x 2 years** (10 projects with an iOS and an Android app each,
24 months of ad, store and revenue pulls), written through the real lake writer, compacted, rebuilt and
published exactly as ``mia demo`` → ``mia compact`` → ``mia rebuild-warehouse`` would. The service then
runs as its own process (``uvicorn mia.app:create_app --factory``, the container command) on that folder.

Measured and held to the documented targets:

- **boot time**: process start → ``/healthz`` answers, < 10 s (the empty-lake container target; this lake is
  far below the 100 GB of the < 30 s target);
- **idle memory**: resident memory of the service process tree after boot, before any query, < 300 MB;
- **``sql_query`` p95** over the MCP socket for representative agent queries on the core tables (project and
  portfolio scope), < 1.5 s; one warm-up call that starts the query worker is not counted;
- **lake file count and open time** (V-08): at most one file per pull before compaction, at most one file
  per (source, stream, account, month) after it, every file on disk listed in the manifest, and the raw
  views over the whole lake open (``attach_lake``) within the boot target;
- **open-month churn** (P11.31): a lake where Google rewrites the current and previous month daily (one file
  per new object generation) keeps at most months + open_months x ``OPEN_MONTH_FILE_THRESHOLD`` live files per
  stream after one maintenance run (two open months for Play, P11.77).

The queries aggregate in the agent's SQL, never in MIA (U-01); the bench only times them. Every number is
printed as one ``perf:bench`` line so a run can be recorded.
"""

import contextlib
import io
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mia.cli import main, version_rules
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID
from mia.lake.compaction import OPEN_MONTH_FILE_THRESHOLD, Compactor
from mia.lake.manifest import LakeIndex
from mia.mcp.server import MCP_PATH
from mia.state import DATA_DIR_ENV, open_state, state_path
from mia.state.projects import ProjectStore
from mia.vault import MASTER_KEY_PATH_ENV
from mia.warehouse.raw import attach_lake
from tests._many_pulls import write_generations

# docs/operations/performance.md
BOOT_LIMIT_S = 10.0
IDLE_MEMORY_LIMIT_MB = 300.0
SQL_QUERY_P95_LIMIT_S = 1.5
LAKE_OPEN_LIMIT_S = BOOT_LIMIT_S  # the raw views are opened on every rebuild; held to the boot target

PROJECTS = 10  # two apps each: 20 apps
APPS = 2 * PROJECTS
MONTHS = 24
END = date(2026, 9, 30)
COMPACT_AT = datetime(2026, 12, 1, tzinfo=UTC)  # every month of the data is closed by then
ROUNDS = 5
PROJECT = ADS_PROJECT_ID
UVICORN = (sys.executable, "-m", "uvicorn", "mia.app:create_app", "--factory", "--host", "127.0.0.1")
TOKEN_HEADER = "token (shown once, only its hash is stored):"  # noqa: S105 - a CLI label

AD = "core.ad_perf_campaign_country_daily"
# (scope, sql): agent-shaped queries over the core tables; the aggregation is the agent's (U-01).
AGENT_QUERIES: tuple[tuple[str, str], ...] = (
    (
        "portfolio",
        f"SELECT platform, currency, date_trunc('month', source_date) AS month, sum(spend) AS spend "  # noqa: S608
        f"FROM {AD} GROUP BY ALL ORDER BY ALL",
    ),
    (
        "portfolio",
        f"SELECT project_id, country, sum(installs_reported) AS claimed FROM {AD} "  # noqa: S608
        "WHERE source_date >= DATE '2026-07-01' GROUP BY ALL ORDER BY claimed DESC NULLS LAST LIMIT 50",
    ),
    (
        "portfolio",
        "SELECT project_id, currency, event_type, date_trunc('month', occurred_at) AS month, "
        "count(*) AS events, sum(price) AS amount FROM core.revenue_events GROUP BY ALL ORDER BY ALL",
    ),
    (
        "portfolio",
        "SELECT source, store_app_ref, sum(first_time_installs) AS first_time, sum(redownloads) AS again "
        "FROM core.store_installs_daily GROUP BY ALL ORDER BY ALL",
    ),
    (
        PROJECT,
        f"SELECT c.name, p.country, sum(p.spend) AS spend, sum(p.clicks) AS clicks FROM {AD} AS p "  # noqa: S608
        "JOIN core.ad_campaigns AS c ON c.platform = p.platform AND c.campaign_id = p.campaign_id "
        "GROUP BY ALL ORDER BY ALL",
    ),
    (
        PROJECT,
        "SELECT platform, measurement_product, source_date, sum(value_count) AS n "
        "FROM core.ad_conversions_daily WHERE source_date >= DATE '2026-01-01' GROUP BY ALL ORDER BY ALL",
    ),
)


@dataclass
class Bench:
    folder: Path
    key: Path
    token: str
    pulls_written: int
    files_before: int
    month_groups: int
    unpublished_files: int
    files_after: int
    results: dict[str, Any] = field(default_factory=dict)


def _cli(*argv: str) -> None:
    assert main(list(argv)) == 0, f"mia {' '.join(argv)} failed"


def _lake_files(lake: Path) -> set[Path]:
    return {p for p in lake.rglob("*.parquet") if p.is_file()}


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Bench]:
    root = tmp_path_factory.mktemp("perf")
    folder, key = root / "data", root / "mia_master_key"
    _cli("init", "--data-dir", str(folder), "--key-file", str(key))
    engine = open_state(state_path(folder))
    try:
        demo = write_demo(folder, ProjectStore(engine), end=END, months=MONTHS, projects_count=PROJECTS)
        snapshot = ProjectStore(engine).snapshot()
    finally:
        engine.dispose()
    assert len({a.project_id for a in snapshot.projects}) == PROJECTS

    lake = folder / "lake"
    index = LakeIndex.read(lake)
    month_groups = {
        (r.source, r.stream, r.account_id, f.month)
        for r in index.pulls
        if r.complete
        for f in index.live_pull_files(r)
    }
    # an incomplete (truncated) pull is never published nor compacted; its file stays as written
    unpublished = sum(len(index.live_pull_files(r)) for r in index.pulls if not r.complete)
    report = Compactor(lake, clock=lambda: COMPACT_AT).compact(versions=True, rules=version_rules())
    _cli("rebuild-warehouse", "--data-dir", str(folder))
    issued = io.StringIO()
    with contextlib.redirect_stdout(issued):
        _cli("mcp-token", "create", "--name", "perf-bench", "--data-dir", str(folder))
    lines = issued.getvalue().splitlines()
    state = Bench(
        folder=folder,
        key=key,
        token=lines[lines.index(TOKEN_HEADER) + 1].strip(),
        pulls_written=len(demo.written),
        files_before=report.files_before,
        month_groups=len(month_groups),
        unpublished_files=unpublished,
        files_after=report.files_after,
    )
    state.results.update(
        apps=APPS, months=MONTHS, pulls=state.pulls_written, lake_files_before_compaction=report.files_before
    )
    state.results["lake_files"] = report.files_after
    yield state
    print("\nperf:bench " + json.dumps(state.results, sort_keys=True))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _tool(name: str) -> str:
    path = shutil.which(name)
    assert path is not None, f"{name} is needed to measure memory"
    return path


def _tree(pid: int) -> list[int]:
    pids, todo = [pid], [pid]
    while todo:
        found = subprocess.run(  # noqa: S603 - fixed tool, numeric argument
            [_tool("pgrep"), "-P", str(todo.pop())], capture_output=True, text=True, check=False
        ).stdout.split()
        children = [int(p) for p in found]
        pids += children
        todo += children
    return pids


def _rss_mb(pid: int) -> float:
    out = subprocess.run(  # noqa: S603 - fixed tool, numeric arguments
        [_tool("ps"), "-o", "rss=", "-p", ",".join(str(p) for p in _tree(pid))],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sum(int(v) for v in out.split()) / 1024


@dataclass
class Service:
    base: str
    pid: int
    boot_s: float
    idle_mb: float


@pytest.fixture(scope="module")
def service(bench: Bench) -> Iterator[Service]:
    """The container command on the bench folder, as its own process; boot time and idle memory measured."""
    port = _free_port()
    env = {**os.environ, DATA_DIR_ENV: str(bench.folder), MASTER_KEY_PATH_ENV: str(bench.key)}
    log = (bench.folder / "logs" / "perf-bench-server.log").open("wb")
    started = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - our own interpreter and the container command
        [*UVICORN, "--port", str(port), "--log-level", "warning"],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        boot_s = 0.0
        while True:
            assert proc.poll() is None, "the service exited during startup"
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    boot_s = time.monotonic() - started
                    break
            except httpx.TransportError:
                pass
            assert time.monotonic() - started < 3 * BOOT_LIMIT_S, "the service did not become ready"
            time.sleep(0.02)
        time.sleep(2)  # settle: idle means started and waiting, before any query
        idle_mb = _rss_mb(proc.pid)
        bench.results.update(boot_s=round(boot_s, 3), idle_memory_mb=round(idle_mb, 1))
        yield Service(base, proc.pid, boot_s, idle_mb)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        log.close()


def test_boot_time_within_target(service: Service) -> None:
    assert service.boot_s < BOOT_LIMIT_S, f"boot took {service.boot_s:.2f}s"


def test_idle_memory_within_target(service: Service) -> None:
    assert service.idle_mb < IDLE_MEMORY_LIMIT_MB, f"idle memory {service.idle_mb:.0f} MB"


async def test_sql_query_p95_within_target(bench: Bench, service: Service) -> None:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {bench.token}"})
    timings: list[float] = []
    async with http, Client(streamable_http_client(f"{service.base}{MCP_PATH}", http_client=http)) as client:
        warm = await client.call_tool("sql_query", {"project": PROJECT, "sql": "SELECT 1 AS one"})
        assert not warm.is_error  # starts the query worker; not counted
        for _ in range(ROUNDS):
            for scope, sql in AGENT_QUERIES:
                t0 = time.perf_counter()
                result = await client.call_tool("sql_query", {"project": scope, "sql": sql})
                timings.append(time.perf_counter() - t0)
                assert not result.is_error, getattr(result.content[0], "text", "")
                assert result.structured_content is not None
                assert result.structured_content["rows"], sql
    p95 = statistics.quantiles(timings, n=20, method="inclusive")[18]
    bench.results.update(
        sql_query_p95_s=round(p95, 3),
        sql_query_median_s=round(statistics.median(timings), 3),
        sql_query_max_s=round(max(timings), 3),
        sql_query_samples=len(timings),
    )
    assert len(timings) == ROUNDS * len(AGENT_QUERIES)
    assert p95 < SQL_QUERY_P95_LIMIT_S, f"sql_query p95 {p95:.3f}s over {len(timings)} calls"


def test_lake_file_count_is_bounded_and_the_lake_opens_fast(bench: Bench) -> None:
    lake = bench.folder / "lake"
    # V-08: one file per pull at most (an unchanged re-pull writes none) ...
    assert 0 < bench.files_before <= bench.pulls_written
    # ... and after compaction one file per (source, stream, account, month) plus unpublished pulls' files.
    assert bench.files_after <= bench.month_groups + bench.unpublished_files < bench.files_before
    index = LakeIndex.read(lake)
    listed = {f.absolute(lake) for f in index.live_files()}
    assert _lake_files(lake) == listed, "a lake file outside the manifest, or a listed file missing"

    with duckdb.connect() as conn:
        t0 = time.perf_counter()
        views = attach_lake(conn, lake)
        rows = conn.execute("SELECT count(*) FROM raw.revenuecat__events").fetchone()
        open_s = time.perf_counter() - t0
    assert views
    assert rows is not None
    assert rows[0] > 0
    bench.results.update(lake_open_s=round(open_s, 3), lake_month_groups=bench.month_groups)
    assert open_s < LAKE_OPEN_LIMIT_S, f"lake open took {open_s:.2f}s"


LINEAR_WRITES = 5000
LINEAR_SAMPLE = 250  # writes timed at the start and at the end
LINEAR_FACTOR = 2.0


def test_lake_writes_stay_linear_as_the_lake_grows(tmp_path: Path) -> None:
    """P11.53: N = 5,000 one-row pulls of one stream (one window each, as a backfill writes them): the time
    per write at the end stays within 2x of the start, because the baseline no longer reads the manifest."""
    import pyarrow as pa

    from mia.lake.writer import LakeWriter, PullMeta

    fields: list[pa.Field[pa.DataType]] = [
        pa.field("source_date", pa.date32()),
        pa.field("installs", pa.int64()),
    ]
    schema = pa.schema(fields)
    lake = tmp_path / "lake"
    first = date(2012, 1, 1)
    timings: list[float] = []
    for i in range(LINEAR_WRITES):
        day = date.fromordinal(first.toordinal() + i)
        meta = PullMeta("google_play", "stats_installs", "linear-bench", window_start=day, window_end=day)
        batch = pa.RecordBatch.from_pylist([{"source_date": day, "installs": i}], schema=schema)
        t0 = time.perf_counter()
        LakeWriter(lake).write_pull(meta, schema, [batch])  # one writer per pull job, as the scheduler runs
        timings.append(time.perf_counter() - t0)
    start = statistics.median(timings[:LINEAR_SAMPLE])
    end = statistics.median(timings[-LINEAR_SAMPLE:])
    print("perf:bench " + json.dumps({"lake_writes": LINEAR_WRITES, "write_start_ms": round(start * 1000, 2),
                                      "write_end_ms": round(end * 1000, 2)}))  # fmt: skip
    assert len(LakeIndex.read(lake).live_files()) == LINEAR_WRITES
    assert end <= LINEAR_FACTOR * start, (
        f"a write took {end * 1000:.1f} ms at the end, {start * 1000:.1f} at the start"
    )


CHURN_MONTHS = 6
CHURN_OBJECTS = 7  # one package's seven breakdown files (country, device, ...), as on the pilot
CHURN_DAYS = 31
PLAY_OPEN_MONTHS = 2  # Google rewrites the current and previous month; the close window keeps both open


@pytest.mark.parametrize(
    "open_generations",
    [
        pytest.param((CHURN_DAYS, 5), id="nov-full-dec-5-days"),
        # 63 files in each open month: just under the threshold, so maintenance compacts neither
        pytest.param((9, 9), id="both-open-months-just-under-threshold"),
    ],
)
def test_an_uncompacted_daily_churn_lake_stays_bounded_after_maintenance(
    tmp_path: Path, open_generations: tuple[int, int]
) -> None:
    """P11.31, P11.77: six months of a Play stream, written as daily generations of seven report files and
    never compacted, keep at most months + open_months x threshold live files after one maintenance run.

    The threshold applies per month partition and Play keeps two months open (the current and the previous
    month, through the 31-day close window), so after maintenance each closed month holds one file and each
    open month at most ``OPEN_MONTH_FILE_THRESHOLD``: about (months - 2) + 2 x 64 files, not months + 64."""
    from mia.lake.maintenance import run_maintenance

    lake = tmp_path / "lake"
    months = [date(2026, m, 1) for m in range(7, 13)]
    assert len(months) == CHURN_MONTHS
    open_months = months[-PLAY_OPEN_MONTHS:]
    for i, month in enumerate(months):
        start = datetime(2026, month.month, 1, tzinfo=UTC) + timedelta(hours=i)
        days = open_generations[open_months.index(month)] if month in open_months else CHURN_DAYS
        write_generations(lake, days, month=month, start=start, objects=CHURN_OBJECTS)
    files_before = len(LakeIndex.read(lake).live_files())
    engine = open_state(state_path(tmp_path))
    try:
        t0 = time.perf_counter()
        report = run_maintenance(
            lake, engine, clock=lambda: datetime(2026, 12, 5, 3, tzinfo=UTC), in_use=lambda: ()
        )
        maintenance_s = time.perf_counter() - t0
    finally:
        engine.dispose()
    live = LakeIndex.read(lake).live_files()
    files_after = len(live)
    print("perf:bench " + json.dumps({"churn_files_before": files_before, "churn_files_after": files_after,
                                      "churn_maintenance_s": round(maintenance_s, 3)}))  # fmt: skip
    assert report.compaction is not None
    assert files_before > CHURN_MONTHS * OPEN_MONTH_FILE_THRESHOLD
    per_month: dict[str, int] = {}
    for f in live:
        per_month[f.month] = per_month.get(f.month, 0) + 1
    open_keys = {f"{m:%Y-%m}" for m in open_months}
    for key, count in per_month.items():
        assert count <= (OPEN_MONTH_FILE_THRESHOLD if key in open_keys else 1), (key, count)
    assert files_after <= CHURN_MONTHS + PLAY_OPEN_MONTHS * OPEN_MONTH_FILE_THRESHOLD
