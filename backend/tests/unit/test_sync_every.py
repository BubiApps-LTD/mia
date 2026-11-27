# SPDX-License-Identifier: AGPL-3.0-only

"""P11.45: a per-connection "Sync every" and a scheduler that does not drift (ADR-0038).

The effective interval is ``max(Sync every, freshness floor)`` or the stream's override, which is never
shorter than the floor; ``next_due`` advances from its previous value by whole intervals; a daily-published
stream lands on its publication moment (ASC: 08:00 PT + 4 h, P11.34); a pull deduplicated against a
still-queued pull leaves ``next_due`` where it is; a ``next_due`` further out than one interval is pulled
back. Fake clock throughout.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect

from mia.connectors.app_store_connect import SALES_SUMMARY, AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import docs_credential, docs_key
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, Priority, Scheduler, StreamPlan
from mia.scheduler.model import DEFAULT_SYNC_EVERY, from_text
from mia.state import open_state
from mia.state.connections import ConnectionStreamStore, effective_plan
from mia.state.projects import ProjectModelError, ProjectStore

T0 = datetime(2026, 11, 27, 0, 2, 49, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
ASC_SALES = AppStoreConnectConnector(docs_credential(docs_key())).spec.stream(SALES_SUMMARY.stream)
CONN = "conn-x"


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    ProjectStore(eng).add_connection(CONN, source="example_ads", level="account", display_name="X")
    yield eng
    eng.dispose()


async def _done(job: Job) -> None:
    return None


def _scheduler(queue: JobQueue, clock: Clock, plans: list[StreamPlan]) -> Scheduler:
    handlers = {k: _done for k in (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)}
    return Scheduler(queue, handlers, plans=plans, clock=clock, default_bucket=UNLIMITED)


def _intraday(stream: str, every: timedelta, **kw: object) -> StreamPlan:
    return StreamPlan(CONN, stream, every=every, max_window_days=1, publication_lag_days=0, **kw)  # type: ignore[arg-type]


def _due(queue: JobQueue, plan: StreamPlan) -> datetime:
    stored = queue.next_due(plan.source_id, plan.stream)
    assert stored is not None
    return from_text(stored)


def test_sync_every_and_the_floors_give_the_effective_intervals(engine: Engine) -> None:
    hourly = _intraday("hourly", timedelta(hours=6))  # intraday: floor min(6h, 1h) = 1h
    daily = StreamPlan(CONN, "daily", every=timedelta(hours=6), max_window_days=1, publication_lag_days=1)
    half = _intraday("half", timedelta(hours=6), min_every=timedelta(hours=12))  # declared floor
    assert [p.freshness_floor() for p in (hourly, daily, half)] == [
        timedelta(hours=1),
        timedelta(days=1),
        timedelta(hours=12),
    ]
    store = ConnectionStreamStore(engine)
    assert store.sync_every(CONN) == DEFAULT_SYNC_EVERY == timedelta(hours=3)
    plans = {p.stream: p.every for p in store.plans(CONN, [hourly, daily, half])}
    assert plans == {"hourly": timedelta(hours=3), "daily": timedelta(days=1), "half": timedelta(hours=12)}
    # the floor of an intraday stream declared at 30m is 30m; "Sync every" 1h still sets it to 1h
    store.set_sync_every(CONN, timedelta(hours=1))
    fast = effective_plan(_intraday("fast", timedelta(minutes=30)), store.sync_every(CONN))
    assert (fast.every, fast.min_every) == (timedelta(hours=1), timedelta(minutes=30))
    for bad in (timedelta(minutes=59), timedelta(hours=25)):
        with pytest.raises(ProjectModelError, match="between 1 and 24 hours"):
            store.set_sync_every(CONN, bad)


def test_a_stream_override_wins_but_never_goes_below_the_floor(engine: Engine) -> None:
    store = ConnectionStreamStore(engine)
    plan = _intraday("hourly", timedelta(hours=6))  # 1h floor
    with pytest.raises(ProjectModelError, match="freshness floor"):
        store.set_stream(CONN, "hourly", min_every=plan.freshness_floor(), every=timedelta(minutes=30))
    store.set_stream(CONN, "hourly", min_every=plan.freshness_floor(), every=timedelta(hours=6))
    [planned] = store.plans(CONN, [plan])
    assert planned.every == timedelta(hours=6)  # wins over "Sync every" 3h
    store.set_stream(CONN, "hourly", min_every=plan.freshness_floor(), every=timedelta(hours=1))
    assert store.plans(CONN, [plan])[0].every == timedelta(hours=1)  # shorter than "Sync every" too


async def test_next_due_advances_by_exactly_the_interval_without_drift(engine: Engine) -> None:
    queue, clock = JobQueue(engine), Clock()
    plan = _intraday("hourly", timedelta(hours=3))
    sched = _scheduler(queue, clock, [plan])
    await sched.run_once()
    first = _due(queue, plan)
    assert first == T0 + timedelta(hours=3)
    for tick in range(1, 101):
        clock.now = _due(queue, plan) + timedelta(seconds=17)  # each tick a little late
        await sched.run_once()
        assert _due(queue, plan) == first + tick * plan.every
    # a scheduler that was down for 10 hours skips to the next whole interval, never into the past
    clock.now = _due(queue, plan) + timedelta(hours=10)
    before = _due(queue, plan)
    await sched.run_once()
    assert _due(queue, plan) == before + 4 * plan.every
    assert _due(queue, plan) > clock.now


def test_asc_sales_next_due_lands_after_its_publication_moment(engine: Engine) -> None:
    queue, clock = JobQueue(engine), Clock()
    plan = effective_plan(ASC_SALES.plan(CONN), timedelta(hours=3))
    assert plan.every == timedelta(days=1)  # daily-published: "Sync every" 3h does not apply
    sched = _scheduler(queue, clock, [plan])
    sched.enqueue_due()  # 2026-11-26 16:02 PT
    moment = ASC_SALES.schedule.published_at(datetime(2026, 11, 26, tzinfo=UTC).date())
    assert moment == datetime(2026, 11, 27, 20, 0, tzinfo=UTC)  # 12:00 PT, the P11.34 moment
    assert _due(queue, plan) == moment
    clock.now = moment + timedelta(seconds=30)
    [job] = queue.ready(clock.now)
    assert queue.claim(job.job_id, clock.now)
    queue.complete(job.job_id, clock.now)
    sched.enqueue_due()
    assert _due(queue, plan) == moment + timedelta(days=1)
    assert plan.newest_published_day(_due(queue, plan)) == datetime(2026, 11, 27, tzinfo=UTC).date()


def test_a_dedupe_against_a_queued_pull_leaves_next_due_unchanged(engine: Engine) -> None:
    queue, clock = JobQueue(engine), Clock()
    plan = _intraday("hourly", timedelta(hours=3))
    waiting = queue.enqueue(JobKind.PULL, CONN, plan.stream, priority=Priority.PULL, now=T0,
                            not_before=T0 + timedelta(hours=19))  # fmt: skip
    assert waiting is not None
    queue.set_next_due(CONN, plan.stream, T0 - timedelta(minutes=1))
    sched = _scheduler(queue, clock, [plan])
    assert sched.enqueue_due() == 0
    assert _due(queue, plan) == T0 - timedelta(minutes=1)
    # once the waiting pull runs, the next tick advances from the previous next_due
    queue.claim(waiting, T0 + timedelta(hours=19))
    clock.now = T0 + timedelta(hours=19)
    assert sched.enqueue_due() == 0  # the running pull is this run
    assert _due(queue, plan) == T0 - timedelta(minutes=1) + 7 * plan.every


def test_a_shortened_interval_pulls_a_far_next_due_back(engine: Engine) -> None:
    queue, clock = JobQueue(engine), Clock()
    plan = _intraday("hourly", timedelta(hours=3))
    queue.set_next_due(CONN, plan.stream, T0 + timedelta(hours=20))  # set while the interval was 1 day
    _scheduler(queue, clock, [plan]).enqueue_due()
    assert _due(queue, plan) == T0 + timedelta(hours=3)


def test_the_migration_adds_the_nullable_column(engine: Engine) -> None:
    columns = {c["name"]: c for c in inspect(engine).get_columns("connections")}
    assert columns["sync_every_seconds"]["nullable"] is True
