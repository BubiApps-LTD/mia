# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.33: coalesced warehouse publishing (ADR-0037, docs/connectors/framework.md).

On the pilot every pull, backfill and gap-fill job rebuilt and published the warehouse and waited for it
behind one lock, so a job held a scheduler slot for the length of a rebuild. Now a pull that writes a lake
record only marks the lake dirty and ends; the writer's one publisher publishes the coalesced writes when
the pull queue is idle, at the latest after the cap (10 minutes), and after "Sync now" as soon as its pulls
end. Every other publish (``source_query_ga4``, a project deletion, the rebuild after an upgrade) goes
through the same publisher; a failure leaves the lake dirty and P11.32's backoff decides the retry; a dirty
flag lost in a restart is recovered from the lake's newest ``pulled_at``.
"""

import asyncio
import math
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from sqlalchemy import Engine

from mia.connectors.pulls import ConnectionPulls
from mia.datadir import WAREHOUSE_FILE
from mia.lake.writer import LakeWriter, PullMeta
from mia.mcp.ga4_tool import refresh_warehouse
from mia.panel_api.projects import _refresh_after_delete
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.settings import set_setting
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse import raw
from mia.warehouse.publish_state import PublishBackoff, read_publish_state
from mia.warehouse.publisher import (
    BUSY_KINDS,
    DEFAULT_CAP,
    PUBLISHED_PULLED_AT_KEY,
    PUBLISHED_PULLS_KEY,
    Publisher,
    read_dirty,
)
from tests.unit.test_connector_pulls import SCHEMA, SPEC, FakeConnector

START = datetime(2026, 11, 27, 1, 0, tzinfo=UTC)
CONNECTION = "conn-ex"
STREAM = "insights_daily_country"
JOB_SECONDS = 30.0  # the fake clock's time of one backfill job


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Refreshes:
    """The real ``refresh_warehouse`` of ``data_dir``, counted; optionally failing like the pilot."""

    def __init__(self, data_dir: Path, backoff: PublishBackoff | None = None) -> None:
        self.data_dir = data_dir
        self.backoff = backoff
        self.calls = 0
        self.started = threading.Event()
        self.statuses: list[set[JobStatus]] = []  # the pull jobs' statuses when each refresh started

    def __call__(self, engine: Engine) -> int:
        self.calls += 1
        self.statuses.append({j.status for j in JobQueue(engine).jobs() if j.kind in BUSY_KINDS})
        self.started.set()
        return refresh_warehouse(self.data_dir, engine, backoff=self.backoff)


class SilentConnector(FakeConnector):
    """A pull that finds nothing new and writes no lake record (RevenueCat's ``webhook_events``)."""

    async def pull_stream_to_lake(
        self, client: Any, writer: LakeWriter, stream: str, start: date, end: date
    ) -> list[Any]:
        return []


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).add_connection(CONNECTION, source=SPEC.id, level="account", display_name="Example")
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret('{"token": "tok-1"}')
    )
    yield opened
    opened.dispose()


def _pulls(engine: Engine, data_dir: Path, clock: Any, connector: Any = None) -> ConnectionPulls:
    shipped = connector or FakeConnector()
    return ConnectionPulls(
        engine,
        data_dir / "lake",
        lambda _connection_id: {"token": "tok-1"},
        lambda: {SPEC.id: shipped},
        clock=clock,
    )


def _enqueue_backfill(queue: JobQueue, n: int, now: datetime) -> None:
    newest = date(2026, 11, 25)
    for i in range(n):
        day = newest - timedelta(days=i)
        queue.enqueue(
            JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=now, window=(day, day)
        )


async def _run_one(queue: JobQueue, pulls: ConnectionPulls, clock: Clock, job: Job) -> None:
    """What the scheduler does with one job: claim, run the handler, mark it done."""
    assert queue.claim(job.job_id, clock())
    await pulls.handle(job)
    queue.complete(job.job_id, clock())


def _published_pulls(data_dir: Path, engine: Engine) -> set[str]:
    current = GenerationStore(engine).current()
    assert current is not None
    with duckdb.connect(str(current.path(data_dir)), read_only=True) as conn:
        return {str(r[0]) for r in conn.execute("SELECT pull_id FROM meta.pulls").fetchall()}


def _newest_pull_id(data_dir: Path) -> str:
    from mia.lake.manifest import LakeIndex

    return LakeIndex.read(data_dir / "lake").pulls[-1].pull_id


async def test_fifty_backfill_jobs_cause_at_most_one_rebuild_per_cap_plus_one(
    engine: Engine, data_dir: Path
) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    _enqueue_backfill(queue, 50, clock())
    pulls = _pulls(engine, data_dir, clock)
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)

    ran = 0
    while batch := queue.ready(clock(), limit=1):
        await _run_one(queue, pulls, clock, batch[0])
        ran += 1
        clock.advance(JOB_SECONDS)
        publisher.tick(engine)  # the publisher's poll between jobs: the queue is still busy
    publisher.tick(engine)  # the queue is idle: the rest is published at once

    runtime = ran * JOB_SECONDS
    assert ran == 50
    assert refreshes.calls <= math.ceil(runtime / DEFAULT_CAP.total_seconds()) + 1
    assert refreshes.calls >= 2  # the cap published during the backfill, not only at its end
    assert read_dirty(engine) is None
    assert _newest_pull_id(data_dir) in _published_pulls(data_dir, engine)  # the last pull's rows are served


async def test_a_pull_that_writes_nothing_causes_no_rebuild(engine: Engine, data_dir: Path) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)
    [job] = queue.ready(clock())
    await _run_one(queue, _pulls(engine, data_dir, clock, SilentConnector()), clock, job)
    for _ in range(3):
        clock.advance(DEFAULT_CAP.total_seconds())
        publisher.tick(engine)
    assert read_dirty(engine) is None
    assert refreshes.calls == 0


async def test_a_manual_pull_is_published_at_once_without_waiting_for_the_cap(
    engine: Engine, data_dir: Path
) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    pulls = _pulls(engine, data_dir, clock)
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)

    # an idle queue: "Sync now" queues the pull; the next poll after it ends publishes it
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.MANUAL, now=clock())
    publisher.request()
    [job] = queue.ready(clock())
    await _run_one(queue, pulls, clock, job)
    clock.advance(5)  # N = one publisher poll
    assert publisher.tick(engine) is not None
    assert refreshes.calls == 1
    assert _newest_pull_id(data_dir) in _published_pulls(data_dir, engine)

    # a long backfill keeps the queue busy: the manual pull is still published once it ends, not at the cap
    _enqueue_backfill(queue, 20, clock())
    [backfill] = queue.ready(clock(), limit=1)
    await _run_one(queue, pulls, clock, backfill)
    clock.advance(5)
    assert publisher.tick(engine) is None  # a backfill write waits for the cap or an idle queue
    queue.enqueue(JobKind.PULL, CONNECTION, "campaigns", priority=Priority.MANUAL, now=clock())
    publisher.request()
    [manual] = queue.ready(clock(), limit=1)
    assert manual.priority == Priority.MANUAL
    assert publisher.tick(engine) is None  # its pull has not run yet
    await _run_one(queue, pulls, clock, manual)
    clock.advance(5)
    assert publisher.tick(engine) is not None
    assert refreshes.calls == 2
    assert clock() - START < DEFAULT_CAP
    assert _newest_pull_id(data_dir) in _published_pulls(data_dir, engine)


async def test_no_scheduler_slot_is_held_while_a_refresh_runs(engine: Engine, data_dir: Path) -> None:
    queue = JobQueue(engine)
    pulls = _pulls(engine, data_dir, lambda: datetime.now(UTC))
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake")
    scheduler = Scheduler(queue, pulls.handlers(), only_handled=True)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.MANUAL, now=datetime.now(UTC))
    publisher.request()

    stop = asyncio.Event()
    poll = timedelta(milliseconds=20)
    tasks = [
        asyncio.create_task(scheduler.run(stop, poll=poll)),
        asyncio.create_task(publisher.run(engine, stop, poll)),
    ]
    try:
        assert await asyncio.to_thread(refreshes.started.wait, 60)
    finally:
        stop.set()
        await asyncio.gather(*tasks)
    # the job was done (its slot free) before the refresh started; nothing waited on the refresh lock
    assert refreshes.statuses[0] == {JobStatus.DONE}
    assert read_dirty(engine) is None


async def test_a_failing_rebuild_keeps_the_lake_dirty_and_retries_under_the_backoff(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    backoff = PublishBackoff(clock=clock)
    attempts: list[int] = []
    real = raw.rebuild_warehouse
    failing = [True]

    def rebuild(*args: Any, **kwargs: Any) -> Any:
        attempts.append(1)
        if failing[0]:
            raise duckdb.IOException("IO Error: Cannot open file: Too many open files")
        return real(*args, **kwargs)

    monkeypatch.setattr(raw, "rebuild_warehouse", rebuild)
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    publisher = Publisher(Refreshes(data_dir, backoff), data_dir / "lake", clock=clock)
    [job] = queue.ready(clock())
    await _run_one(queue, _pulls(engine, data_dir, clock), clock, job)

    for _ in range(100):  # 100 polls within ten minutes
        publisher.tick(engine)
        clock.advance(5)
    assert [j.status for j in queue.jobs(kind=JobKind.PULL)] == [JobStatus.DONE]  # the job stays done
    assert len(attempts) == 3  # P11.32's backoff: at most 3 rebuilds per 10 minutes
    assert read_dirty(engine) is not None
    assert read_publish_state(engine).failing

    failing[0] = False
    clock.advance(DEFAULT_CAP.total_seconds())
    assert publisher.tick(engine) is not None
    assert read_dirty(engine) is None
    assert not read_publish_state(engine).failing


def test_a_project_deletion_publishes_through_the_publisher_and_is_never_lost(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refresh_warehouse(data_dir, engine)  # a published generation serves the project
    assert (data_dir / WAREHOUSE_FILE).exists()
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake")
    before = GenerationStore(engine).current()
    assert before is not None

    _refresh_after_delete(data_dir, engine, publisher)
    assert refreshes.calls == 1
    after = GenerationStore(engine).current()
    assert after is not None
    assert after.n > before.n
    assert read_dirty(engine) is None

    # a failed publish is owed: the lake stays dirty and the publisher's loop publishes it
    real = raw.rebuild_warehouse

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the rebuild failed")

    monkeypatch.setattr(raw, "rebuild_warehouse", fail)
    _refresh_after_delete(data_dir, engine, publisher)
    assert read_dirty(engine) is not None
    monkeypatch.setattr(raw, "rebuild_warehouse", real)
    assert publisher.tick(engine) is not None  # the queue is idle
    assert read_dirty(engine) is None


def test_the_app_publishes_source_query_ga4_and_deletions_through_its_one_publisher() -> None:
    from mia.app import create_app

    app = create_app()
    publisher = app.state.publisher
    assert isinstance(publisher, Publisher)
    assert app.state.ga4_query._publish == publisher.publish


async def test_a_failing_ga4_publish_leaves_the_answer_owed(engine: Engine, data_dir: Path) -> None:
    def failing(_engine: Engine) -> int:
        raise RuntimeError("Too many open files")

    publisher = Publisher(failing, data_dir / "lake")
    with pytest.raises(RuntimeError):
        publisher.publish(engine)  # what source_query_ga4 calls after its pull
    assert read_dirty(engine) is not None  # the loop publishes it later


async def test_after_a_restart_an_unpublished_pull_is_published_once(engine: Engine, data_dir: Path) -> None:
    refreshes = Refreshes(data_dir)
    publisher = Publisher(refreshes, data_dir / "lake")
    publisher.publish(engine)
    assert refreshes.calls == 1
    assert not publisher.recover(engine)  # nothing new since

    # a pull written without its dirty flag (the process died between the lake write and the mark)
    writer = LakeWriter(data_dir / "lake")
    meta = PullMeta(SPEC.id, STREAM, "act_1", window_start=date(2026, 11, 1), window_end=date(2026, 11, 1))
    rows = [{"source_date": date(2026, 11, 1), "campaign_id": "c-1", "impressions": 3}]
    record = writer.write_pull(meta, SCHEMA, [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)])
    assert read_dirty(engine) is None

    restarted = Publisher(refreshes, data_dir / "lake")
    assert restarted.recover(engine)
    assert restarted.tick(engine) is not None
    assert restarted.tick(engine) is None
    assert refreshes.calls == 2  # published once
    assert record.pull_id in _published_pulls(data_dir, engine)
    assert not Publisher(refreshes, data_dir / "lake").recover(engine)

    # before P11.33 no published pulled_at was recorded: the current generation's time stands in
    set_setting(engine, PUBLISHED_PULLED_AT_KEY, None)
    assert not Publisher(refreshes, data_dir / "lake").recover(engine)
    writer.write_pull(
        PullMeta(SPEC.id, STREAM, "act_1", window_start=date(2026, 11, 2), window_end=date(2026, 11, 2)),
        SCHEMA,
        [pa.RecordBatch.from_pylist([{**rows[0], "source_date": date(2026, 11, 2)}], schema=SCHEMA)],
    )
    assert Publisher(refreshes, data_dir / "lake").recover(engine)


async def test_after_a_restart_a_pull_committed_with_an_older_answer_time_is_published(
    engine: Engine, data_dir: Path
) -> None:
    # P17F-r2-ga4-publish-recovery: an agent's GA4 pull is stamped with GA4's answer time (P17 review r2).
    # An older answer commits after a newer one was published, and the service stops before the publish
    # that marks the lake dirty. The lake's newest pulled_at is unchanged, yet the lake holds a pull the
    # published warehouse does not: the restarted publisher publishes it.
    refreshes = Refreshes(data_dir)
    writer = LakeWriter(data_dir / "lake")
    answered = writer.now()  # GA4 answered the older call first; its lake write waited
    rows = [{"source_date": date(2026, 11, 1), "campaign_id": "c-1", "impressions": 3}]
    day = date(2026, 11, 1)
    writer.write_pull(
        PullMeta(SPEC.id, STREAM, "act_1", window_start=day, window_end=day),
        SCHEMA,
        [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)],
    )
    Publisher(refreshes, data_dir / "lake").publish(engine)
    older = writer.write_pull(
        PullMeta(SPEC.id, STREAM, "act_2", window_start=day, window_end=day),
        SCHEMA,
        [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)],
        pulled_at=answered,
    )
    assert read_dirty(engine) is None  # stopped before the publish marked it

    restarted = Publisher(refreshes, data_dir / "lake")
    assert restarted.recover(engine)
    assert restarted.tick(engine) is not None
    assert older.pull_id in _published_pulls(data_dir, engine)
    assert not Publisher(refreshes, data_dir / "lake").recover(engine)


async def test_after_an_upgrade_an_older_pull_before_the_first_counted_publish_is_published(
    engine: Engine, data_dir: Path
) -> None:
    # P17.38: the newest publish ran before the pull count was recorded (an upgraded installation), so
    # no count exists. An older GA4 answer commits after that publish and the service stops before the
    # publish that marks the lake dirty: without a count the restart cannot tell the lake holds a pull
    # the published warehouse does not, so it publishes once and records the count.
    refreshes = Refreshes(data_dir)
    writer = LakeWriter(data_dir / "lake")
    answered = writer.now()
    rows = [{"source_date": date(2026, 11, 1), "campaign_id": "c-1", "impressions": 3}]
    day = date(2026, 11, 1)
    writer.write_pull(
        PullMeta(SPEC.id, STREAM, "act_1", window_start=day, window_end=day),
        SCHEMA,
        [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)],
    )
    Publisher(refreshes, data_dir / "lake").publish(engine)
    set_setting(engine, PUBLISHED_PULLS_KEY, None)  # the publish of the release before the count
    older = writer.write_pull(
        PullMeta(SPEC.id, STREAM, "act_2", window_start=day, window_end=day),
        SCHEMA,
        [pa.RecordBatch.from_pylist(rows, schema=SCHEMA)],
        pulled_at=answered,
    )
    assert read_dirty(engine) is None

    restarted = Publisher(refreshes, data_dir / "lake")
    assert restarted.recover(engine)
    assert restarted.tick(engine) is not None
    assert older.pull_id in _published_pulls(data_dir, engine)
    assert not Publisher(refreshes, data_dir / "lake").recover(engine)  # the count is now recorded
    assert refreshes.calls == 2
