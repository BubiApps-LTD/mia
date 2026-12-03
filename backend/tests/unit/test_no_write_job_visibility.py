# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.62: a job that ends without a lake write still becomes visible.

Only a committed lake record marks the lake dirty (P11.33), so a pull that writes nothing (a connector that
finds nothing new, a window wholly older than the source keeps) would end ``done`` with no
``published_generation``: no publish ever follows it and ``sync_status`` reported ``visible: false``,
``pending_publish: true`` until an unrelated pull published, possibly hours later. Now the pull handler
marks such a job at once with the current generation, without a rebuild.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Engine, select

from mia.connectors.pulls import ConnectionPulls
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.scheduler import Job, JobKind, JobQueue, Priority
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.state.schema import jobs
from mia.warehouse.publisher import Publisher, mark_dirty, mark_job_published_now, read_dirty
from tests.unit.test_connector_pulls import SPEC, FakeConnector
from tests.unit.test_mcp_sync_status_jobs import FakeWorker
from tests.unit.test_warehouse_publisher import SilentConnector

NOW = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
CONNECTION = "conn-ex"
STREAM = "insights_daily_country"
CALLER = Caller("tok_a", ("read", "sync"), ("prj-a",))


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class Refreshes:
    """A refresh that records a new generation (no DuckDB build), counted."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.calls = 0

    def __call__(self, engine: Engine) -> int:
        self.calls += 1
        store = GenerationStore(engine, clock=self.clock)
        return store.record_and_switch(store.next_number(), 1).n


class KeepsThirtyDays(FakeConnector):
    """The example connector whose source keeps only 30 days (a dated job older than that sends nothing)."""

    spec = replace(SPEC, streams=tuple(replace(s, retention_window_days=30) for s in SPEC.streams))


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    projects = ProjectStore(opened)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        CONNECTION, source=SPEC.id, level="project", display_name="Example", owner_project_id="prj-a"
    )
    yield opened
    opened.dispose()


def _pulls(engine: Engine, data_dir: Path, clock: Clock, connector: Any) -> ConnectionPulls:
    return ConnectionPulls(
        engine,
        data_dir / "lake",
        lambda _connection_id: {"token": "tok-1"},
        lambda: {SPEC.id: connector},
        clock=clock,
    )


async def _run(engine: Engine, pulls: ConnectionPulls, clock: Clock, job: Job) -> None:
    """What the scheduler does with one job: claim, run the handler, mark it done."""
    queue = JobQueue(engine)
    assert queue.claim(job.job_id, clock())
    await pulls.handle(job)
    queue.complete(job.job_id, clock())


def _sync_status(engine: Engine, clock: Clock, job_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
    worker = cast("Worker", FakeWorker())
    reader = ReadService(lambda: engine, lambda: worker, clock=clock)
    status = reader.sync_status(CALLER, "prj-a", job_ids=[job_id])
    [job] = status["jobs"]
    [stream] = [s for s in status["streams"] if s["stream"] == STREAM]
    return dict(job), dict(stream)


def _published_generation(engine: Engine, job_id: int) -> int | None:
    with engine.connect() as conn:
        value = conn.execute(select(jobs.c.published_generation).where(jobs.c.job_id == job_id)).scalar()
    return None if value is None else int(value)


async def test_a_pull_that_writes_nothing_is_visible_at_once_without_another_publish(
    engine: Engine, data_dir: Path
) -> None:
    clock = Clock()
    refreshes = Refreshes(clock)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)
    generation = publisher.publish(engine)  # the warehouse as it stands
    assert refreshes.calls == 1

    queue = JobQueue(engine)
    clock.now += timedelta(minutes=1)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.MANUAL, now=clock())
    [job] = queue.ready(clock())
    await _run(engine, _pulls(engine, data_dir, clock, SilentConnector()), clock, job)

    status, stream = _sync_status(engine, clock, job.job_id)
    assert status["status"] == "done"
    assert status["published_generation"] == generation
    assert status["visible"] is True
    assert stream["pending_publish"] is False
    # no rebuild was needed or owed for it
    assert read_dirty(engine) is None
    publisher.request()
    assert publisher.tick(engine) is None
    assert refreshes.calls == 1


async def test_a_window_wholly_older_than_the_source_keeps_is_visible_at_once(
    engine: Engine, data_dir: Path
) -> None:
    clock = Clock()
    generation = Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    queue = JobQueue(engine)
    old = date(2026, 9, 1)  # more than 30 days before NOW: retention_clamp leaves nothing to send
    queue.enqueue(
        JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=clock(), window=(old, old)
    )
    [job] = queue.ready(clock())
    KeepsThirtyDays.pulls.clear()
    await _run(engine, _pulls(engine, data_dir, clock, KeepsThirtyDays()), clock, job)
    assert KeepsThirtyDays.pulls == []  # nothing was sent

    status, _ = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (generation, True)


async def test_a_pull_that_writes_waits_for_the_publish_that_holds_it(engine: Engine, data_dir: Path) -> None:
    clock = Clock()
    refreshes = Refreshes(clock)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)
    publisher.publish(engine)
    queue = JobQueue(engine)
    clock.now += timedelta(minutes=1)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    [job] = queue.ready(clock())
    await _run(engine, _pulls(engine, data_dir, clock, FakeConnector()), clock, job)

    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (None, False)
    assert stream["pending_publish"] is True
    clock.now += timedelta(seconds=5)
    published = publisher.tick(engine)
    assert published is not None
    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (published, True)
    assert stream["pending_publish"] is False


async def test_without_a_published_generation_the_job_waits_for_the_first_publish(
    engine: Engine, data_dir: Path
) -> None:
    clock = Clock()
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    [job] = queue.ready(clock())
    await _run(engine, _pulls(engine, data_dir, clock, SilentConnector()), clock, job)
    assert _published_generation(engine, job.job_id) is None
    assert read_dirty(engine) is None  # no rebuild is caused by a pull that wrote nothing

    clock.now += timedelta(minutes=1)
    generation = Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    assert _published_generation(engine, job.job_id) == generation


def test_a_job_claimed_again_loses_the_mark_of_an_earlier_run(engine: Engine, data_dir: Path) -> None:
    """A crash between the mark and ``done`` puts the job back in the queue; its next run decides again."""
    clock = Clock()
    Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    [job] = queue.ready(clock())
    assert queue.claim(job.job_id, clock())
    assert mark_job_published_now(engine, job.job_id) is not None
    assert queue.recover() == 1
    assert queue.claim(job.job_id, clock())
    assert _published_generation(engine, job.job_id) is None


async def test_a_job_that_writes_nothing_while_the_lake_holds_unpublished_writes_waits_for_the_publish(
    engine: Engine, data_dir: Path
) -> None:
    """P11 review r1: a backfill wrote its days, the process stopped before ``done`` and before a publish;
    run again, it finds the days in the lake and writes nothing. The current generation does not hold those
    days, so the job is not marked with it: the next publish marks it."""
    clock = Clock()
    refreshes = Refreshes(clock)
    publisher = Publisher(refreshes, data_dir / "lake", clock=clock)
    first = publisher.publish(engine)
    clock.now += timedelta(minutes=1)
    mark_dirty(engine, clock(), clock())  # the earlier run's lake write, not published yet
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    [job] = queue.ready(clock())
    await _run(engine, _pulls(engine, data_dir, clock, SilentConnector()), clock, job)

    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (None, False)
    assert stream["pending_publish"] is True
    clock.now += timedelta(seconds=5)
    published = publisher.tick(engine)
    assert published is not None
    assert published != first
    status, _ = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (published, True)


def test_a_publish_already_building_does_not_clear_the_flag_a_deferred_job_waits_on(
    engine: Engine, data_dir: Path
) -> None:
    """A rebuild that started before the job finished cannot mark it; the deferred mark keeps the lake
    dirty so the publish after it does."""
    clock = Clock()
    Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    mark_dirty(engine, clock(), clock())
    before = read_dirty(engine)
    assert before is not None
    queue = JobQueue(engine)
    queue.enqueue(JobKind.PULL, CONNECTION, STREAM, priority=Priority.PULL, now=clock())
    [job] = queue.ready(clock())
    assert mark_job_published_now(engine, job.job_id) is None
    after = read_dirty(engine)
    assert after is not None
    assert after.marks > before.marks
    assert _published_generation(engine, job.job_id) is None


def test_a_publish_that_starts_after_the_deferral_marks_the_job_that_finishes_during_it(
    engine: Engine, data_dir: Path
) -> None:
    """P11 review r2: the deferred job's bump lands before the publisher reads the dirty counter, and the
    scheduler records the job ``done`` only while the rebuild runs. The counter is unchanged at the end, so
    the flag clears, and the job finished after the build started, so ``finished_at`` alone cannot mark it:
    the publish marks the deferred job itself, since the lake held its data before the build started."""
    clock = Clock()
    Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    clock.now += timedelta(minutes=1)
    mark_dirty(engine, clock(), clock())  # the earlier run's lake write, not published yet
    queue = JobQueue(engine)
    queue.enqueue(JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=clock())
    [job] = queue.ready(clock())
    assert queue.claim(job.job_id, clock())
    assert mark_job_published_now(engine, job.job_id) is None  # deferred: the lake is dirty

    inner = Refreshes(clock)

    def refresh_while_the_job_completes(engine: Engine) -> int:
        clock.now += timedelta(seconds=1)
        queue.complete(job.job_id, clock())  # the scheduler records the job after the build started
        return inner(engine)

    publisher = Publisher(refresh_while_the_job_completes, data_dir / "lake", clock=clock)
    clock.now += timedelta(seconds=5)
    published = publisher.publish(engine)

    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (published, True)
    assert stream["pending_publish"] is False


def test_a_deferral_of_an_earlier_run_does_not_mark_the_job_run_again(engine: Engine, data_dir: Path) -> None:
    """A deferred run that crashed before ``done`` is claimed again; the publish marks only the run that
    deferred, so the new run's own lake writes decide its visibility."""
    clock = Clock()
    publisher = Publisher(Refreshes(clock), data_dir / "lake", clock=clock)
    publisher.publish(engine)
    clock.now += timedelta(minutes=1)
    mark_dirty(engine, clock(), clock())
    queue = JobQueue(engine)
    queue.enqueue(JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=clock())
    [job] = queue.ready(clock())
    assert queue.claim(job.job_id, clock())
    assert mark_job_published_now(engine, job.job_id) is None
    assert queue.recover() == 1
    clock.now += timedelta(seconds=1)
    assert queue.claim(job.job_id, clock())  # the second run, still running
    clock.now += timedelta(seconds=1)
    publisher.publish(engine)
    assert _published_generation(engine, job.job_id) is None


class _ProcessStopped(BaseException):
    """The process stops (a crash, a kill) at the patched point."""


def test_a_stop_between_the_publish_record_and_the_deferred_marks_does_not_strand_the_job(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P11.69: the publish activated its generation and cleared the dirty flag, then the process stopped
    before the deferred job was marked. The newest lake pull is published, so ``recover`` owes no publish;
    the restarted publisher still settles the deferral against the generation whose rebuild held it."""
    import mia.warehouse.publisher as publisher_module

    clock = Clock()
    Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    clock.now += timedelta(minutes=1)
    mark_dirty(engine, clock(), clock())  # the earlier run's lake write, not published yet
    queue = JobQueue(engine)
    queue.enqueue(JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=clock())
    [job] = queue.ready(clock())
    assert queue.claim(job.job_id, clock())
    assert mark_job_published_now(engine, job.job_id) is None  # deferred: the lake is dirty

    inner = Refreshes(clock)

    def refresh_while_the_job_completes(engine: Engine) -> int:
        clock.now += timedelta(seconds=1)
        queue.complete(job.job_id, clock())  # done after the build started: only the deferral marks it
        return inner(engine)

    def stop(*_args: object, **_kwargs: object) -> int:
        raise _ProcessStopped

    real_mark_deferred = publisher_module.mark_deferred_jobs
    monkeypatch.setattr(publisher_module, "mark_deferred_jobs", stop)
    clock.now += timedelta(seconds=5)
    with pytest.raises(_ProcessStopped):
        Publisher(refresh_while_the_job_completes, data_dir / "lake", clock=clock).publish(engine)
    monkeypatch.setattr(publisher_module, "mark_deferred_jobs", real_mark_deferred)
    published = GenerationStore(engine).current()
    assert published is not None
    assert read_dirty(engine) is None  # the publish record landed: nothing owes a publish
    assert _published_generation(engine, job.job_id) is None

    # the restart
    clock.now += timedelta(minutes=1)
    after = Refreshes(clock)
    restarted = Publisher(after, data_dir / "lake", clock=clock)
    restarted.recover(engine)
    assert restarted.tick(engine) is None
    assert after.calls == 0  # settled without an unrelated publish

    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (published.n, True)
    assert stream["pending_publish"] is False


def _old_version_folder_with_an_unmarked_deferral(
    engine: Engine, data_dir: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> tuple[Job, int]:
    """A data folder the version before P11.69 left: its publish activated a generation and cleared the dirty
    flag, then the process stopped before the deferred job was marked; that version wrote no
    ``warehouse.published_marks``. Returns the job and the published generation."""
    import mia.warehouse.publisher as publisher_module
    from mia.state.settings import get_setting, set_setting

    Publisher(Refreshes(clock), data_dir / "lake", clock=clock).publish(engine)
    clock.now += timedelta(minutes=1)
    mark_dirty(engine, clock(), clock())  # the earlier run's lake write, not published yet
    queue = JobQueue(engine)
    queue.enqueue(JobKind.BACKFILL, CONNECTION, STREAM, priority=Priority.BACKFILL, now=clock())
    [job] = queue.ready(clock())
    assert queue.claim(job.job_id, clock())
    assert mark_job_published_now(engine, job.job_id) is None  # deferred: the lake is dirty

    inner = Refreshes(clock)

    def refresh_while_the_job_completes(engine: Engine) -> int:
        clock.now += timedelta(seconds=1)
        queue.complete(job.job_id, clock())
        return inner(engine)

    def stop(*_args: object, **_kwargs: object) -> int:
        raise _ProcessStopped

    real_mark_deferred = publisher_module.mark_deferred_jobs
    monkeypatch.setattr(publisher_module, "mark_deferred_jobs", stop)
    clock.now += timedelta(seconds=5)
    with pytest.raises(_ProcessStopped):
        Publisher(refresh_while_the_job_completes, data_dir / "lake", clock=clock).publish(engine)
    monkeypatch.setattr(publisher_module, "mark_deferred_jobs", real_mark_deferred)
    set_setting(engine, publisher_module.PUBLISHED_MARKS_KEY, None)  # the old version never wrote it
    assert get_setting(engine, publisher_module.PUBLISHED_MARKS_KEY) is None
    assert get_setting(engine, publisher_module.DEFERRED_JOBS_KEY)  # the durable deferral is there
    published = GenerationStore(engine).current()
    assert published is not None
    assert read_dirty(engine) is None
    assert _published_generation(engine, job.job_id) is None
    return job, published.n


def test_an_upgrade_settles_a_deferral_the_previous_version_left_unmarked(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P11.70: with no ``published_marks`` in the data folder, the restarted (upgraded) publisher still
    settles the deferral the clean published generation holds, without an unrelated publish."""
    clock = Clock()
    job, generation = _old_version_folder_with_an_unmarked_deferral(engine, data_dir, clock, monkeypatch)

    clock.now += timedelta(minutes=1)
    after = Refreshes(clock)
    upgraded = Publisher(after, data_dir / "lake", clock=clock)
    upgraded.recover(engine)
    assert upgraded.tick(engine) is None
    assert after.calls == 0

    status, stream = _sync_status(engine, clock, job.job_id)
    assert (status["published_generation"], status["visible"]) == (generation, True)
    assert stream["pending_publish"] is False


def test_an_upgrade_with_unpublished_writes_leaves_the_deferral_to_the_owed_publish(
    engine: Engine, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P11.70: when the old folder also holds writes no generation holds, the current generation may lack
    the job's data, so the restart does not mark it with that generation; the owed publish does."""
    clock = Clock()
    job, generation = _old_version_folder_with_an_unmarked_deferral(engine, data_dir, clock, monkeypatch)
    clock.now += timedelta(seconds=1)
    mark_dirty(engine, clock(), clock())  # a later write the old version never published

    clock.now += timedelta(minutes=1)
    after = Refreshes(clock)
    upgraded = Publisher(after, data_dir / "lake", clock=clock)
    upgraded.recover(engine)
    assert _published_generation(engine, job.job_id) is None
    clock.now += timedelta(minutes=30)
    upgraded.request()
    published = upgraded.tick(engine)
    assert published is not None
    assert published > generation
    assert _published_generation(engine, job.job_id) == published
