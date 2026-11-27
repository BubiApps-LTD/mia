# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.35: the scheduler's blocking work runs off the event loop.

The loop that runs the scheduler also serves the panel, ``/mcp`` and ``/healthz``. The daily gap scan, the
planner (``plans()``, ``enqueue_due``) and the hold-resume scan run in a worker thread, so a slow scan does
not hold back a request; one scan reads the lake index once for all its streams; and the part backfill of a
bound-part connection reads no backfill row on a tick that has nothing to queue.
"""

import asyncio
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads import fake as ads_fake
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat import RevenueCatConnector
from mia.lake.manifest import LakeIndex
from mia.scheduler import (
    BucketPolicy,
    Job,
    JobKind,
    JobQueue,
    JobStatus,
    Priority,
    Scheduler,
    StreamPlan,
    scan_all,
)
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

T0 = datetime(2026, 11, 27, 0, 0, 54, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
SLOW = 1.0  # seconds one blocking call takes (the 2026-11-27 scan: 20.1 s over its streams)
HEALTHZ_BUDGET = 0.2
PROJECT = "pilot"


class Blocker:
    """A blocking call: ``inside`` is set while it runs; ``release`` ends the remaining waits once the test
    has measured, so the test does not sleep 20 s."""

    def __init__(self) -> None:
        self.inside = threading.Event()
        self.release = threading.Event()

    def block(self, seconds: float) -> None:
        self.inside.set()
        try:
            self.release.wait(seconds)
        finally:
            self.inside.clear()


class SlowCoverage(Blocker):
    """A coverage that blocks ``SLOW`` seconds per stream, like a manifest read on the pilot lake."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        self.calls += 1
        self.block(SLOW)
        return set()


def _plans(n: int = 20) -> list[StreamPlan]:
    return [StreamPlan(f"conn-{i}", "daily", every=timedelta(hours=6), max_window_days=30) for i in range(n)]


async def _noop(job: Job) -> None:
    return None


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


async def _healthz_while(blocker: Blocker, run: Any) -> float:
    """Start ``run``; while its blocking call runs, time ``GET /healthz``; then let it finish.

    On the loop, a blocking call would end before this coroutine could see it running: the wait fails."""
    stop = asyncio.Event()
    task = asyncio.create_task(run(stop))
    try:
        # waits in a thread; on a blocked loop this coroutine resumes only after the call ended
        await asyncio.to_thread(blocker.inside.wait, 5)
        assert blocker.inside.is_set(), "the loop never ran while the blocking call was running"
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            started = time.perf_counter()
            response = await client.get("/healthz")
            elapsed = time.perf_counter() - started
        assert response.status_code == 200
        return elapsed
    finally:
        blocker.release.set()
        stop.set()
        await asyncio.wait_for(task, 30)


async def test_healthz_answers_while_the_gap_scan_of_20_plans_runs(engine: Engine) -> None:
    coverage = SlowCoverage()
    queue = JobQueue(engine)
    for plan in _plans():  # the scheduled pulls are not due: only the gap scan runs on the first tick
        queue.set_next_due(plan.source_id, plan.stream, T0 + timedelta(hours=1))
    scheduler = Scheduler(
        queue,
        {JobKind.PULL: _noop},
        plans=_plans(),
        coverage=coverage,
        default_bucket=UNLIMITED,
        clock=lambda: T0,
    )

    async def run(stop: asyncio.Event) -> None:
        await scheduler.run(stop, poll=timedelta(milliseconds=50))

    elapsed = await _healthz_while(coverage, run)
    assert elapsed < HEALTHZ_BUDGET, f"/healthz took {elapsed:.3f} s during the gap scan"
    assert coverage.calls == 20  # the scan still covered every plan
    (scan,) = queue.jobs(kind=JobKind.GAP_SCAN)
    assert scan.status is JobStatus.DONE


async def test_healthz_answers_while_the_planner_runs(engine: Engine) -> None:
    blocker = Blocker()
    asked = 0

    def plans() -> list[StreamPlan]:
        nonlocal asked
        asked += 1
        if asked == 1:
            blocker.block(SLOW * 20)  # the saved connections' plans on a busy state
        return _plans()

    scheduler = Scheduler(
        JobQueue(engine), {JobKind.PULL: _noop}, plans=plans, default_bucket=UNLIMITED, clock=lambda: T0
    )

    async def run(stop: asyncio.Event) -> None:
        await scheduler.run(stop, poll=timedelta(milliseconds=50))

    elapsed = await _healthz_while(blocker, run)
    assert elapsed < HEALTHZ_BUDGET, f"/healthz took {elapsed:.3f} s during planning"


async def test_healthz_answers_while_a_resumed_source_is_scanned(engine: Engine) -> None:
    coverage = SlowCoverage()
    held = {"conn-0": True}
    queue = JobQueue(engine)
    queue.set_next_due("internal", "gap_scan", T0 + timedelta(days=1))  # the daily scan is not due
    for plan in _plans():
        queue.set_next_due(plan.source_id, plan.stream, T0 + timedelta(hours=1))
    scheduler = Scheduler(
        queue,
        {JobKind.PULL: _noop},
        plans=[
            StreamPlan("conn-0", f"stream-{i}", every=timedelta(hours=6), max_window_days=30)
            for i in range(20)
        ],
        coverage=coverage,
        held=lambda source: held.get(source, False),
        default_bucket=UNLIMITED,
        clock=lambda: T0,
    )
    scheduler.enqueue_due()  # the first tick sees the source held
    assert coverage.calls == 0
    held["conn-0"] = False  # the owner renewed the credential: the next tick scans it at once

    async def run(stop: asyncio.Event) -> None:
        await scheduler.run(stop, poll=timedelta(milliseconds=50))

    elapsed = await _healthz_while(coverage, run)
    assert elapsed < HEALTHZ_BUDGET, f"/healthz took {elapsed:.3f} s during the hold-resume scan"


# --- one lake index read per scan ------------------------------------------------------------------------

WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
NOW = datetime(2026, 1, 20, 18, 0, tzinfo=UTC)


@pytest.fixture
def state(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    yield opened
    opened.dispose()


def _connect(
    engine: Engine, master_key_file: Path, connection_id: str, source: str, level: str = "account"
) -> None:
    store = ProjectStore(engine)
    owner = PROJECT if level == "project" else None
    store.add_connection(
        connection_id, source=source, level=level, display_name=source, owner_project_id=owner
    )
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(connection_id), Secret("{}")
    )


def _pulls(
    engine: Engine, lake: Path, shipped: Any, credential: dict[str, str], transport: Any
) -> ConnectionPulls:
    def decrypt(connection_id: str) -> dict[str, str]:
        if SqliteRecordStore(engine).load(credential_record_id(connection_id)) is None:
            raise LookupError(connection_id)
        return credential

    return ConnectionPulls(
        engine, lake, decrypt, lambda: {shipped.spec.id: shipped}, transport=transport, clock=lambda: NOW
    )


async def test_one_gap_scan_reads_the_lake_index_once(
    state: Engine, data_dir: Path, master_key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect(state, master_key_file, "conn-ads", "google_ads")
    lake = data_dir / "lake"
    shipped = GoogleAdsConnector()
    api = ads_fake.FakeGoogleAdsApi(accounts=[ads_fake.docs_sample()])
    pulls = _pulls(state, lake, shipped, ads_fake.docs_credential(), api)
    scanned = [s for s in shipped.gap_streams]
    assert len(scanned) >= 2  # the spy is meaningful only over several streams
    for stream in scanned:
        job = Job(1, JobKind.PULL, "conn-ads", stream, *WINDOW, Priority.PULL, 1, JobStatus.RUNNING)
        await pulls.handlers()[JobKind.PULL](job)
    plans = [StreamPlan("conn-ads", s, every=timedelta(hours=6), max_window_days=30) for s in scanned]
    expected = {s: pulls.covered_days("conn-ads", s) for s in scanned}  # the per-call coverage, unchanged
    assert all(WINDOW[0] in days for days in expected.values())

    reads = 0
    real = LakeIndex.read

    def spy(path: Path) -> LakeIndex:
        nonlocal reads
        reads += 1
        return real(path)

    monkeypatch.setattr(LakeIndex, "read", staticmethod(spy))  # the one class both modules import
    queue = JobQueue(state)
    results = scan_all(plans, pulls, queue, NOW)
    assert reads == 1
    assert set(results) == {("conn-ads", s) for s in scanned}
    # the shared index gives the same coverage as one read per stream (V-06: gap results unchanged)
    shared = pulls.for_scan()
    assert {s: shared.covered_days("conn-ads", s) for s in scanned} == expected
    assert reads == 2  # a new scan reads the index again: it sees the pulls written since


def test_the_hold_resume_scan_takes_its_coverage_once(engine: Engine) -> None:
    class Counting:
        def __init__(self) -> None:
            self.scans = 0

        def covered_days(self, source_id: str, stream: str) -> set[date]:
            raise AssertionError("a scan asks the coverage for_scan() gave")

        def for_scan(self) -> "Counting.View":
            self.scans += 1
            return Counting.View()

        class View:
            def covered_days(self, source_id: str, stream: str) -> set[date]:
                return set()

    coverage = Counting()
    held = {"conn-0": True}
    scheduler = Scheduler(
        JobQueue(engine),
        {JobKind.PULL: _noop},
        plans=[
            StreamPlan("conn-0", f"stream-{i}", every=timedelta(hours=6), max_window_days=30)
            for i in range(5)
        ],
        coverage=coverage,
        held=lambda source: held.get(source, False),
        clock=lambda: T0,
    )
    scheduler.enqueue_due()
    held["conn-0"] = False
    scheduler.enqueue_due()
    assert coverage.scans == 1


# --- the part backfill reads only the rows it needs ------------------------------------------------------


def test_a_planned_tick_reads_no_backfill_row_once_every_part_is_queued(
    state: Engine, data_dir: Path, master_key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect(state, master_key_file, "conn-rc", "revenuecat", level="project")
    ProjectStore(state).bind(PROJECT, "conn-rc", "rc_project", "proj1ab2c3d4")
    _connect(state, master_key_file, "conn-other", "google_ads")
    queue = JobQueue(state)
    for i in range(30):  # another source's backlog the RevenueCat planning must not read
        queue.enqueue(
            JobKind.BACKFILL,
            "conn-other",
            "campaign_country_daily",
            priority=Priority.BACKFILL,
            now=NOW,
            window=(date(2025, 1, 1) + timedelta(days=i),) * 2,
        )
    pulls = _pulls(state, data_dir / "lake", RevenueCatConnector(), {"secret_key": "sk_fixture"}, None)

    calls: list[dict[str, Any]] = []
    real = JobQueue.jobs

    def spy(self: JobQueue, **kw: Any) -> Any:
        calls.append(kw)
        return real(self, **kw)

    monkeypatch.setattr(JobQueue, "jobs", spy)
    pulls.plans()  # the first plan queues the bound project's history
    assert calls, "the first plan reads the connection's backfill rows"
    assert all(c.get("source_id") == "conn-rc" for c in calls if c.get("kind") is JobKind.BACKFILL)
    assert any(j.source_id == "conn-rc" for j in real(queue, kind=JobKind.BACKFILL))
    calls.clear()
    pulls.plans()  # every later tick: nothing to queue, no backfill row read
    assert [c for c in calls if c.get("kind") is JobKind.BACKFILL] == []
