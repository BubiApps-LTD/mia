# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.10: the in-process scheduler with its queue in ``state.sqlite``.

Covers priorities, per-source buckets, backfill newest → oldest at low priority, retries and crash
recovery, and the daily gap scan into the gap records behind ``meta.gaps`` (V-06).
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.scheduler import (
    BucketPolicy,
    GapStatus,
    Job,
    JobKind,
    JobQueue,
    JobStatus,
    Priority,
    RetryLater,
    Scheduler,
    StopJob,
    StreamPlan,
    backoff,
    chunks_newest_first,
    scan_stream,
)
from mia.state import open_state
from mia.vault import REDACTOR

T0 = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class FakeCoverage:
    def __init__(self, days: dict[tuple[str, str], set[date]] | None = None) -> None:
        self.days = days or {}

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        return set(self.days.get((source_id, stream), set()))


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


@pytest.fixture
def queue(engine: Engine) -> JobQueue:
    return JobQueue(engine)


class Recorder:
    def __init__(self) -> None:
        self.ran: list[Job] = []

    async def __call__(self, job: Job) -> None:
        self.ran.append(job)


def scheduler(queue: JobQueue, clock: Clock, handler: Recorder, **kw: object) -> Scheduler:
    handlers = {k: handler for k in (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)}
    kw.setdefault("default_bucket", UNLIMITED)
    kw.setdefault("max_concurrency", 1)
    return Scheduler(queue, handlers, clock=clock, **kw)  # type: ignore[arg-type]


# --- queue -----------------------------------------------------------------------------------------------


def test_queue_survives_a_reopen_of_state_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    first = open_state(path)
    JobQueue(first).enqueue(JobKind.PULL, "meta_ads", "insights", priority=Priority.PULL, now=T0)
    first.dispose()
    second = open_state(path)
    try:
        assert [j.stream for j in JobQueue(second).ready(T0)] == ["insights"]
    finally:
        second.dispose()


def test_enqueue_is_idempotent_while_a_job_is_active(queue: JobQueue) -> None:
    window = (date(2026, 10, 1), date(2026, 10, 2))
    first = queue.enqueue(JobKind.GAP_FILL, "s", "x", priority=Priority.GAP_FILL, now=T0, window=window)
    again = queue.enqueue(JobKind.GAP_FILL, "s", "x", priority=Priority.GAP_FILL, now=T0, window=window)
    assert first is not None
    assert again is None
    assert queue.claim(first, T0)
    queue.complete(first, T0)
    assert queue.enqueue(JobKind.GAP_FILL, "s", "x", priority=Priority.GAP_FILL, now=T0, window=window)


def test_ready_orders_by_priority_and_waits_for_not_before(queue: JobQueue) -> None:
    queue.enqueue(
        JobKind.BACKFILL, "s", "b", priority=Priority.BACKFILL, now=T0, window=(date(2026, 1, 1),) * 2
    )
    queue.enqueue(
        JobKind.PULL, "s", "late", priority=Priority.MANUAL, now=T0, not_before=T0 + timedelta(hours=1)
    )
    queue.enqueue(
        JobKind.GAP_FILL, "s", "g", priority=Priority.GAP_FILL, now=T0, window=(date(2026, 10, 1),) * 2
    )
    queue.enqueue(JobKind.PULL, "s", "p", priority=Priority.PULL, now=T0)
    assert [j.stream for j in queue.ready(T0)] == ["p", "g", "b"]
    assert [j.stream for j in queue.ready(T0 + timedelta(hours=1))] == ["late", "p", "g", "b"]


# --- backfill ---------------------------------------------------------------------------------------------


def test_chunks_cover_the_range_newest_first() -> None:
    windows = chunks_newest_first(date(2026, 1, 1), date(2026, 1, 10), 4)
    assert windows == [
        (date(2026, 1, 7), date(2026, 1, 10)),
        (date(2026, 1, 3), date(2026, 1, 6)),
        (date(2026, 1, 1), date(2026, 1, 2)),
    ]


async def test_backfill_runs_newest_to_oldest_after_current_pulls(queue: JobQueue) -> None:
    clock, rec = Clock(), Recorder()
    queue.enqueue_backfill(
        "meta_ads", "insights", oldest=date(2025, 1, 1), newest=date(2026, 10, 29), max_window_days=90, now=T0
    )
    # Work that arrives later still runs before the backfill.
    queue.enqueue(JobKind.PULL, "meta_ads", "insights", priority=Priority.PULL, now=T0)
    queue.enqueue(
        JobKind.GAP_FILL,
        "max",
        "revenue",
        priority=Priority.GAP_FILL,
        now=T0,
        window=(date(2026, 10, 20),) * 2,
    )
    await scheduler(queue, clock, rec).run_once()
    kinds = [j.kind for j in rec.ran]
    assert kinds[:2] == [JobKind.PULL, JobKind.GAP_FILL]
    backfill = [j for j in rec.ran if j.kind is JobKind.BACKFILL]
    assert all(j.priority == Priority.BACKFILL for j in backfill)
    windows = [(j.window_start, j.window_end) for j in backfill]
    assert all(start is not None and end is not None for start, end in windows)
    spans = [(start, end) for start, end in windows if start is not None and end is not None]
    assert [end for _, end in spans] == sorted((end for _, end in spans), reverse=True)
    assert spans[0][1] == date(2026, 10, 29)
    assert spans[-1][0] == date(2025, 1, 1)
    days = sum((end - start).days + 1 for start, end in spans)
    assert days == (date(2026, 10, 29) - date(2025, 1, 1)).days + 1


# --- per-source buckets -----------------------------------------------------------------------------------


async def test_a_busy_source_does_not_block_other_sources(queue: JobQueue) -> None:
    clock, rec = Clock(), Recorder()
    for i in range(5):
        queue.enqueue(JobKind.PULL, "slow", f"s{i}", priority=Priority.PULL, now=T0)
    queue.enqueue(JobKind.PULL, "other", "o", priority=Priority.PULL, now=T0)
    sched = scheduler(
        queue,
        clock,
        rec,
        max_concurrency=10,
        buckets={"slow": BucketPolicy(capacity=2, refill_per_second=1 / 60)},
    )
    await sched.run_once()
    assert sorted(j.stream for j in rec.ran) == ["o", "s0", "s1"]  # burst of 2, then the bucket is empty
    clock.advance(timedelta(seconds=60))
    await sched.run_once()
    assert len([j for j in rec.ran if j.source_id == "slow"]) == 3
    clock.advance(timedelta(minutes=10))
    await sched.run_once()
    assert len(rec.ran) == 6


async def test_per_source_concurrency_limit(queue: JobQueue) -> None:
    peak: dict[str, int] = {}
    running: dict[str, int] = {}

    async def handler(job: Job) -> None:
        running[job.source_id] = running.get(job.source_id, 0) + 1
        peak[job.source_id] = max(peak.get(job.source_id, 0), running[job.source_id])
        await asyncio.sleep(0.01)
        running[job.source_id] -= 1

    for i in range(4):
        queue.enqueue(JobKind.PULL, "a", f"a{i}", priority=Priority.PULL, now=T0)
        queue.enqueue(JobKind.PULL, "b", f"b{i}", priority=Priority.PULL, now=T0)
    sched = Scheduler(
        queue,
        {JobKind.PULL: handler},
        clock=Clock(),
        max_concurrency=8,
        default_bucket=BucketPolicy(capacity=100, refill_per_second=100, max_concurrent=2),
    )
    assert await sched.run_once() == 8
    assert peak == {"a": 2, "b": 2}


# --- retries and recovery ---------------------------------------------------------------------------------


async def test_transient_errors_back_off_then_fail_after_five_attempts(queue: JobQueue) -> None:
    clock = Clock()
    calls = 0

    async def flaky(job: Job) -> None:
        nonlocal calls
        calls += 1
        raise TimeoutError("upstream timeout")

    job_id = queue.enqueue(JobKind.PULL, "s", "x", priority=Priority.PULL, now=T0)
    sched = Scheduler(queue, {JobKind.PULL: flaky}, clock=clock, default_bucket=UNLIMITED)
    await sched.run_once()
    assert calls == 1
    assert queue.ready(clock.now) == []
    for _ in range(10):
        clock.advance(timedelta(hours=1))
        await sched.run_once()
    assert calls == 5
    [failed] = queue.jobs(status=JobStatus.FAILED)
    assert failed.job_id == job_id
    assert failed.attempts == 5
    assert "TimeoutError" in (queue.error_of(job_id) or "")


def test_backoff_is_exponential_with_bounded_jitter() -> None:
    base = timedelta(seconds=30)
    for attempt in range(1, 5):
        delay = backoff(attempt, base)
        assert base * 2 ** (attempt - 1) <= delay <= base * 2 ** (attempt - 1) + base


async def test_rate_limit_waits_without_using_an_attempt(queue: JobQueue) -> None:
    clock = Clock()
    seen: list[int] = []

    async def limited(job: Job) -> None:
        if job.stream == "y":
            raise AssertionError("y must wait behind the penalised bucket")
        seen.append(job.attempts)
        if len(seen) < 3:
            raise RetryLater(timedelta(minutes=5), "429")

    queue.enqueue(JobKind.PULL, "s", "x", priority=Priority.PULL, now=T0)
    queue.enqueue(JobKind.PULL, "s", "y", priority=Priority.PULL, now=T0)
    sched = Scheduler(
        queue,
        {JobKind.PULL: limited},
        clock=clock,
        max_concurrency=1,
        default_bucket=BucketPolicy(capacity=10, refill_per_second=1, max_concurrent=1),
    )
    await sched.run_once()
    assert len(seen) == 1  # the source's other job also waits: the bucket was penalised
    clock.advance(timedelta(minutes=4))
    await sched.run_once()
    assert len(seen) == 1
    clock.advance(timedelta(minutes=5))
    await sched.run_once()
    clock.advance(timedelta(minutes=5))
    await sched.run_once()
    assert seen == [1, 1, 1]  # three runs of x, each its first counted attempt
    x, y = queue.jobs()
    assert (x.status, x.attempts) == (JobStatus.DONE, 1)
    assert (y.status, y.attempts) == (JobStatus.QUEUED, 0)  # still behind the source's bucket


async def test_stop_job_fails_without_retry_and_errors_are_redacted(queue: JobQueue) -> None:
    canary = "planted-canary-1234567890"
    REDACTOR.register(canary)
    try:

        async def denied(job: Job) -> None:
            raise StopJob(f"401 for token {canary}")

        job_id = queue.enqueue(JobKind.PULL, "s", "x", priority=Priority.PULL, now=T0)
        await Scheduler(queue, {JobKind.PULL: denied}, clock=Clock(), default_bucket=UNLIMITED).run_once()
        assert job_id is not None
        assert [j.job_id for j in queue.jobs(status=JobStatus.FAILED)] == [job_id]
        error = queue.error_of(job_id) or ""
        assert "401" in error
        assert canary not in error
    finally:
        REDACTOR.clear()


async def test_running_jobs_are_requeued_after_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    eng = open_state(path)
    q = JobQueue(eng)
    job_id = q.enqueue(JobKind.PULL, "s", "x", priority=Priority.PULL, now=T0)
    assert job_id is not None
    assert q.claim(job_id, T0)
    eng.dispose()  # the process dies with the job running

    eng = open_state(path)
    try:
        rec = Recorder()
        await scheduler(JobQueue(eng), Clock(), rec).run_once()
        assert [(j.job_id, j.attempts) for j in rec.ran] == [(job_id, 2)]
        assert [j.status for j in JobQueue(eng).jobs()] == [JobStatus.DONE]
    finally:
        eng.dispose()


# --- schedule ---------------------------------------------------------------------------------------------


async def test_streams_are_pulled_when_next_due_arrives(queue: JobQueue) -> None:
    clock, rec = Clock(), Recorder()
    # an intraday stream (lag 0); a daily-published one waits for its publication (ADR-0038)
    plan = StreamPlan("asc", "sales", every=timedelta(hours=6), max_window_days=30, publication_lag_days=0)
    sched = scheduler(queue, clock, rec, plans=[plan])
    await sched.run_once()
    await sched.run_once()
    assert len(rec.ran) == 1
    clock.advance(timedelta(hours=6))
    await sched.run_once()
    assert [j.kind for j in rec.ran] == [JobKind.PULL, JobKind.PULL]


# --- gap scan (V-06) --------------------------------------------------------------------------------------


def test_gap_scan_requeues_open_days_and_closes_lost_ones(queue: JobQueue) -> None:
    today = T0.date()
    plan = StreamPlan(
        "applovin_max",
        "revenue",
        every=timedelta(days=1),
        max_window_days=45,
        expected_from=today - timedelta(days=60),
        retention_days=45,
    )
    covered = {today - timedelta(days=n) for n in range(1, 61)} - {
        today - timedelta(days=50),  # older than the 45-day retention: lost for good
        today - timedelta(days=10),  # still held by the source: re-queue
        today - timedelta(days=11),
    }
    result = scan_stream(plan, FakeCoverage({("applovin_max", "revenue"): covered}), queue, T0)
    assert (result.requeued_days, result.permanent_days, result.jobs) == (2, 1, 1)
    gaps = {g.source_date: g.status for g in queue.gaps("applovin_max", "revenue")}
    assert gaps == {
        today - timedelta(days=50): GapStatus.PERMANENT,
        today - timedelta(days=11): GapStatus.OPEN,
        today - timedelta(days=10): GapStatus.OPEN,
    }
    [job] = queue.jobs(kind=JobKind.GAP_FILL)
    assert (job.window_start, job.window_end) == (today - timedelta(days=11), today - timedelta(days=10))
    assert job.priority == Priority.GAP_FILL

    # A second scan the same day queues nothing new.
    assert scan_stream(plan, FakeCoverage({("applovin_max", "revenue"): covered}), queue, T0).jobs == 0

    # The re-pull filled the days: the open gaps close, the permanent one stays.
    filled = covered | {today - timedelta(days=10), today - timedelta(days=11)}
    later = T0 + timedelta(days=1)
    scan_stream(plan, FakeCoverage({("applovin_max", "revenue"): filled | {today}}), queue, later)
    assert {g.source_date: g.status for g in queue.gaps()} == {
        today - timedelta(days=50): GapStatus.PERMANENT
    }


def test_open_gap_becomes_permanent_when_the_window_closes(queue: JobQueue) -> None:
    missed = date(2026, 9, 1)
    plan = StreamPlan(
        "asc",
        "analytics",
        every=timedelta(days=1),
        max_window_days=30,
        expected_from=date(2026, 8, 25),
        retention_days=35,
    )
    days = {date(2026, 8, 25) + timedelta(days=n) for n in range(200)} - {missed}
    scan_stream(plan, FakeCoverage({("asc", "analytics"): days}), queue, datetime(2026, 9, 10, tzinfo=UTC))
    assert [g.status for g in queue.gaps()] == [GapStatus.OPEN]
    scan_stream(plan, FakeCoverage({("asc", "analytics"): days}), queue, datetime(2026, 10, 30, tzinfo=UTC))
    [gap] = queue.gaps()
    assert (gap.source_date, gap.status) == (missed, GapStatus.PERMANENT)
    # A permanent gap never reopens.
    scan_stream(plan, FakeCoverage({("asc", "analytics"): days}), queue, datetime(2026, 10, 31, tzinfo=UTC))
    assert queue.gaps()[0].status is GapStatus.PERMANENT


async def test_gap_scan_runs_once_a_day_inside_the_scheduler(queue: JobQueue) -> None:
    clock, rec = Clock(), Recorder()
    today = T0.date()
    plan = StreamPlan(
        "max",
        "revenue",
        every=timedelta(days=30),
        max_window_days=45,
        expected_from=today - timedelta(days=5),
        retention_days=45,
    )
    coverage = FakeCoverage({("max", "revenue"): {today - timedelta(days=n) for n in (1, 2, 4, 5)}})
    sched = scheduler(queue, clock, rec, plans=[plan], coverage=coverage)
    await sched.run_once()
    scans = queue.jobs(kind=JobKind.GAP_SCAN)
    assert [j.priority for j in scans] == [Priority.MAINTENANCE]
    assert [(j.kind, j.window_start) for j in rec.ran if j.kind is JobKind.GAP_FILL] == [
        (JobKind.GAP_FILL, today - timedelta(days=3))
    ]
    clock.advance(timedelta(hours=6))
    await sched.run_once()
    assert len(queue.jobs(kind=JobKind.GAP_SCAN)) == 1
    clock.now = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    await sched.run_once()
    assert len(queue.jobs(kind=JobKind.GAP_SCAN)) == 2


def test_stream_plan_rejects_the_internal_source() -> None:
    with pytest.raises(ValueError, match="reserved"):
        StreamPlan("mia", "x", every=timedelta(hours=1), max_window_days=1)


async def test_a_blocked_source_does_not_hide_ready_jobs_of_other_sources(queue: JobQueue) -> None:
    """More ready jobs of a paused source than one ``ready()`` page must not starve another source."""
    ran: list[str] = []

    async def handler(job: Job) -> None:
        ran.append(job.source_id)
        if job.source_id == "a":
            raise RetryLater(timedelta(hours=1))  # pauses source a's bucket for an hour

    for i in range(202):
        day = date(2026, 10, 1) - timedelta(days=i)
        queue.enqueue(JobKind.BACKFILL, "a", "s", priority=Priority.BACKFILL, now=T0, window=(day, day))
    old = date(2020, 1, 1)
    queue.enqueue(JobKind.BACKFILL, "b", "s", priority=Priority.BACKFILL, now=T0, window=(old, old))
    sched = Scheduler(
        queue,
        {JobKind.BACKFILL: handler},
        clock=Clock(),
        buckets={"a": BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=1)},
        default_bucket=UNLIMITED,
        max_concurrency=4,
    )
    await sched.run_once()
    assert ran.count("a") == 1
    assert ran.count("b") == 1
    await sched.run_once()  # a stays paused, nothing else is ready
    assert ran.count("a") == 1


async def test_a_held_source_is_not_pulled_and_its_missed_days_are_gap_filled_when_the_hold_ends(
    queue: JobQueue,
) -> None:
    """J-09: a held source gets no pull, its queued jobs wait, the daily gap scan skips it; the first tick
    after the hold ends gap-scans it and its overdue scheduled pull runs."""
    clock = Clock(datetime(2026, 1, 10, 12, 0, tzinfo=UTC))
    held = {"conn-a"}
    covered = {date(2026, 1, 1) + timedelta(days=i) for i in range(5)}  # 01-01 .. 01-05
    coverage = FakeCoverage({("conn-a", "s"): covered, ("conn-b", "s"): set(covered)})
    plans = [
        StreamPlan(sid, "s", every=timedelta(days=1), max_window_days=3, expected_from=date(2026, 1, 1))
        for sid in ("conn-a", "conn-b")
    ]
    rec = Recorder()
    queue.enqueue(JobKind.BACKFILL, "conn-a", "s", priority=Priority.BACKFILL, now=clock(),
                  window=(date(2025, 12, 1), date(2025, 12, 3)))  # fmt: skip
    sched = scheduler(queue, clock, rec, plans=plans, coverage=coverage, held=lambda s: s in held)
    await sched.run_once()
    assert {j.source_id for j in rec.ran} == {"conn-b"}  # conn-a: no pull, no gap fill, backfill waits
    assert queue.gaps("conn-a") == []
    assert queue.next_due("conn-a", "s") is None  # stays due
    assert {(j.kind, j.status) for j in queue.jobs() if j.source_id == "conn-a"} == {
        (JobKind.BACKFILL, JobStatus.QUEUED)
    }

    clock.advance(timedelta(days=3))
    await sched.run_once()
    assert {j.source_id for j in rec.ran} == {"conn-b"}

    held.clear()  # the credential was renewed
    clock.advance(timedelta(hours=1))
    rec.ran.clear()
    await sched.run_once()
    ran_a = [j for j in rec.ran if j.source_id == "conn-a"]
    assert {j.kind for j in ran_a} == {JobKind.PULL, JobKind.GAP_FILL, JobKind.BACKFILL}
    filled = set()
    for j in ran_a:
        if j.kind is JobKind.GAP_FILL:
            assert j.window_start is not None
            assert j.window_end is not None
            filled |= {
                j.window_start + timedelta(days=i) for i in range((j.window_end - j.window_start).days + 1)
            }
    assert filled == {date(2026, 1, 6) + timedelta(days=i) for i in range(7)}  # 01-06 .. 01-12
    assert {g.source_date for g in queue.gaps("conn-a")} == filled
