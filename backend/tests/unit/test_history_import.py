# SPDX-License-Identifier: AGPL-3.0-only

"""P11.55: a connection's history import can be paused and its depth limited.

Paused: the dispatcher leaves the connection's backfill chunks queued while its scheduled pulls, gap fills
and "Sync now" run, and the publisher does not wait for them; unpausing resumes them. Depth: lowering it
drops only the queued chunks that end before the new oldest day (done rows stay, U-04); raising it queues
the missing days once; the pulls' first backfill uses the limited depth. The store validates the depth
against the connector's deepest declared history. Fake clock throughout.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, inspect

from mia.connectors.base.spec import ConnectorSpec, load_spec
from mia.connectors.pulls import ConnectionPulls
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.scheduler.history import apply_history_depth, max_history_depth
from mia.state import open_state
from mia.state.connections import ConnectionStreamStore, HistorySettings
from mia.state.projects import ProjectModelError, ProjectNotFoundError, ProjectStore
from mia.warehouse.publisher import Publisher

T0 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
TODAY = T0.date()
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
CONN, OTHER = "conn-x", "conn-y"
STREAM = "insights_daily_country"  # date_window, 1,095 days of history in 30-day chunks


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    store = ProjectStore(eng)
    for cid in (CONN, OTHER):
        store.add_connection(cid, source="example_ads", level="account", display_name=cid)
    yield eng
    eng.dispose()


@pytest.fixture
def spec() -> ConnectorSpec:
    return load_spec(EXAMPLE)


def _scheduler(queue: JobQueue, ran: list[tuple[str, JobKind]], engine: Engine) -> Scheduler:
    async def handle(job: Job) -> None:
        ran.append((job.source_id, job.kind))

    handlers = dict.fromkeys((JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL), handle)
    return Scheduler(
        queue,
        handlers,
        clock=lambda: T0,
        default_bucket=UNLIMITED,
        history_paused=ConnectionStreamStore(engine).history_paused,
    )


def _window(days_back_end: int, length: int) -> tuple[date, date]:
    end = TODAY - timedelta(days=days_back_end)
    return end - timedelta(days=length - 1), end


async def test_a_paused_connections_backfill_waits_while_its_other_jobs_run(engine: Engine) -> None:
    queue, store = JobQueue(engine), ConnectionStreamStore(engine)
    ran: list[tuple[str, JobKind]] = []
    for cid in (CONN, OTHER):
        queue.enqueue_backfill(
            cid, STREAM, oldest=TODAY - timedelta(days=59), newest=TODAY, max_window_days=30, now=T0
        )
        queue.enqueue(JobKind.PULL, cid, STREAM, priority=Priority.PULL, now=T0)
    queue.enqueue(JobKind.GAP_FILL, CONN, STREAM, priority=Priority.GAP_FILL, now=T0, window=_window(70, 1))
    queue.enqueue(JobKind.PULL, CONN, "campaigns", priority=Priority.MANUAL, now=T0)  # "Sync now"
    store.set_history(CONN, max_depth_days=1095, paused=True)
    assert store.history_paused() == {CONN}

    await _scheduler(queue, ran, engine).run_once()
    assert sorted(ran) == sorted(
        [
            (CONN, JobKind.PULL),
            (CONN, JobKind.PULL),
            (CONN, JobKind.GAP_FILL),
            (OTHER, JobKind.PULL),
            (OTHER, JobKind.BACKFILL),
            (OTHER, JobKind.BACKFILL),
        ]
    )
    waiting = queue.jobs(kind=JobKind.BACKFILL, source_id=CONN)
    assert [j.status for j in waiting] == [JobStatus.QUEUED, JobStatus.QUEUED]  # kept, not dropped

    # the publisher does not wait for a paused import's chunks either
    publisher = Publisher(lambda _e: 0, Path("lake"), clock=lambda: T0)
    assert publisher._busy(queue, T0, manual_only=False) is True
    publisher.history_paused = store.history_paused
    assert publisher._busy(queue, T0, manual_only=False) is False

    store.set_history(CONN, max_depth_days=1095, paused=False)
    ran.clear()
    await _scheduler(queue, ran, engine).run_once()
    assert ran == [(CONN, JobKind.BACKFILL), (CONN, JobKind.BACKFILL)]


def test_lowering_the_depth_drops_only_queued_chunks_older_than_it(
    engine: Engine, spec: ConnectorSpec
) -> None:
    queue, store = JobQueue(engine), ConnectionStreamStore(engine)
    queue.enqueue_backfill(
        CONN, STREAM, oldest=TODAY - timedelta(days=1095), newest=TODAY, max_window_days=30, now=T0
    )
    chunks = queue.jobs(kind=JobKind.BACKFILL, source_id=CONN)
    assert len(chunks) == 37
    for job in chunks[:3]:  # the newest three ran
        assert queue.claim(job.job_id, T0)
        queue.complete(job.job_id, T0)
    old = chunks[-1]  # the oldest chunk ran too (a retry) and stays done
    assert queue.claim(old.job_id, T0)
    queue.complete(old.job_id, T0)

    before = store.history(CONN)
    after = store.set_history(CONN, max_depth_days=max_history_depth(spec), depth_days=100)
    change = apply_history_depth(engine, CONN, spec, before, after, T0)

    oldest = TODAY - timedelta(days=100)
    left = queue.jobs(kind=JobKind.BACKFILL, source_id=CONN)
    queued = [j for j in left if j.status is JobStatus.QUEUED]
    assert all(j.window_end is not None and j.window_end >= oldest for j in queued)
    assert {j.job_id for j in left if j.status is JobStatus.DONE} == {
        *(j.job_id for j in chunks[:3]),
        old.job_id,
    }
    straddling = [j for j in queued if j.window_start is not None and j.window_start < oldest]
    assert len(straddling) == 1  # a chunk that reaches into the new depth stays whole
    assert change.dropped == 37 - 4 - len(queued)
    assert change.queued == 0


def test_raising_the_depth_queues_the_missing_windows_once(engine: Engine, spec: ConnectorSpec) -> None:
    queue, store = JobQueue(engine), ConnectionStreamStore(engine)
    top = max_history_depth(spec)
    queue.enqueue_backfill(
        CONN, STREAM, oldest=TODAY - timedelta(days=1095), newest=TODAY, max_window_days=30, now=T0
    )
    chunks = queue.jobs(kind=JobKind.BACKFILL, source_id=CONN)
    oldest_chunk = chunks[-1]
    assert queue.claim(oldest_chunk.job_id, T0)
    queue.complete(oldest_chunk.job_id, T0)  # these days are already in the lake

    first = store.history(CONN)
    lowered = store.set_history(CONN, max_depth_days=top, depth_days=100)
    apply_history_depth(engine, CONN, spec, first, lowered, T0)
    queued_before = {
        (j.window_start, j.window_end) for j in queue.jobs(kind=JobKind.BACKFILL, status=JobStatus.QUEUED)
    }

    raised = store.set_history(CONN, max_depth_days=top, depth_days=None, reset_depth=True)
    assert raised.depth_days is None
    change = apply_history_depth(engine, CONN, spec, lowered, raised, T0)
    assert change.queued > 0

    queued = queue.jobs(kind=JobKind.BACKFILL, status=JobStatus.QUEUED)
    new = [
        (j.window_start, j.window_end) for j in queued if (j.window_start, j.window_end) not in queued_before
    ]
    assert len(new) == change.queued
    days: set[date] = set()
    for start, end in new:
        assert start is not None
        assert end is not None
        assert (end - start).days < 30
        span = {start + timedelta(days=i) for i in range((end - start).days + 1)}
        assert days.isdisjoint(span)
        days |= span
    done_days = set(_days(oldest_chunk.window_start, oldest_chunk.window_end))
    assert days.isdisjoint(done_days)  # a done chunk's days are not pulled again
    covered = done_days | {d for s, e in queued_before for d in _days(s, e)} | days
    assert all(TODAY - timedelta(days=n) in covered for n in range(1095 + 1))

    # the same change again queues nothing more
    assert apply_history_depth(engine, CONN, spec, lowered, raised, T0).queued == 0


def test_raising_the_depth_queues_nothing_for_a_stream_whose_history_is_not_queued_yet(
    engine: Engine, spec: ConnectorSpec
) -> None:
    store = ConnectionStreamStore(engine)
    lowered = store.set_history(CONN, max_depth_days=1095, depth_days=30)
    raised = store.set_history(CONN, max_depth_days=1095, depth_days=400)
    assert apply_history_depth(engine, CONN, spec, lowered, raised, T0).queued == 0
    assert JobQueue(engine).jobs(kind=JobKind.BACKFILL) == []


def test_the_first_backfill_uses_the_limited_depth(
    engine: Engine, tmp_path: Path, spec: ConnectorSpec
) -> None:
    store = ConnectionStreamStore(engine)
    store.set_history(CONN, max_depth_days=1095, depth_days=45)
    pulls = ConnectionPulls(engine, tmp_path / "lake", lambda _c: {}, dict, clock=lambda: T0)
    pulls._enqueue_history(CONN, spec.stream(STREAM))
    windows = sorted((j.window_start, j.window_end) for j in JobQueue(engine).jobs(kind=JobKind.BACKFILL))
    lag = spec.stream(STREAM).schedule.publication_lag_days
    assert windows[0][0] == TODAY - timedelta(days=45)
    assert windows[-1][1] == TODAY - timedelta(days=lag)


def test_the_depth_is_validated_against_the_declared_depth(engine: Engine, spec: ConnectorSpec) -> None:
    store = ConnectionStreamStore(engine)
    top = max_history_depth(spec)
    assert top == 1095
    for bad in (0, -1, top + 1):
        with pytest.raises(ProjectModelError, match="between 1 and 1095 days"):
            store.set_history(CONN, max_depth_days=top, depth_days=bad)
    assert store.set_history(CONN, max_depth_days=top, depth_days=top) == HistorySettings(False, top)
    assert store.set_history(CONN, max_depth_days=top, paused=True) == HistorySettings(True, top)
    assert store.set_history(CONN, max_depth_days=top, reset_depth=True) == HistorySettings(True, None)
    with pytest.raises(ProjectModelError, match="imports no history"):
        store.set_history(CONN, max_depth_days=0, depth_days=10)
    with pytest.raises(ProjectNotFoundError):
        store.set_history("nope", max_depth_days=top, paused=True)
    assert HistorySettings(depth_days=30).depth_for(1095) == 30
    assert HistorySettings(depth_days=3000).depth_for(1095) == 1095
    assert HistorySettings().depth_for(84) == 84


def test_the_migration_adds_the_history_columns(engine: Engine) -> None:
    columns: dict[str, Any] = {c["name"]: c for c in inspect(engine).get_columns("connections")}
    assert columns["history_paused"]["nullable"] is False
    assert columns["history_depth_days"]["nullable"] is True
    assert ConnectionStreamStore(engine).history(CONN) == HistorySettings(False, None)


def _days(start: date | None, end: date | None) -> list[date]:
    assert start is not None
    assert end is not None
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]
