# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P11.36: fair job dispatch across sources.

Connector connections get the connector dispatch policy (``CONNECTOR_DISPATCH`` or their ``connector.yaml``
``dispatch`` override), repo syncs keep ``REPO_BUCKET``; within a priority the sources take turns (newest
window first inside one source); and an incremental lane (priority ≤ PULL) keeps a global and a per-source
reserve, so "Sync now" and scheduled pulls are never blocked by backfill.
"""

import asyncio
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine

from mia.app import dispatch_policy
from mia.connectors.base.spec import CONNECTOR_DISPATCH, parse_spec
from mia.connectors.pulls import ConnectionPulls
from mia.repos import REPO_BUCKET
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, Priority, Scheduler
from mia.state import open_state
from mia.state.projects import ProjectStore
from mia.state.settings import (
    DEFAULT_MAX_BACKGROUND,
    DEFAULT_MAX_CONCURRENCY,
    MAX_BACKGROUND_KEY,
    MAX_CONCURRENCY_KEY,
    dispatch_limits,
    set_setting,
)

T0 = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
NEWEST = date(2026, 11, 26)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class Gate:
    """A handler whose jobs stay running until ``open`` is set; records the start order."""

    def __init__(self) -> None:
        self.started: list[Job] = []
        self.open = asyncio.Event()

    async def __call__(self, job: Job) -> None:
        self.started.append(job)
        await self.open.wait()


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


def _backfill(queue: JobQueue, source: str, count: int, newest: date = NEWEST) -> None:
    for i in range(count):
        day = newest - timedelta(days=i)
        queue.enqueue(
            JobKind.BACKFILL, source, "daily", priority=Priority.BACKFILL, now=T0, window=(day, day)
        )


def _scheduler(queue: JobQueue, handler: Any, clock: Clock, **kw: Any) -> Scheduler:
    handlers = {k: handler for k in (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)}
    kw.setdefault("default_bucket", CONNECTOR_DISPATCH)
    return Scheduler(queue, handlers, clock=clock, **kw)


async def _drain(sched: Scheduler, gate: Gate) -> None:
    gate.open.set()
    while sched._tasks:
        await asyncio.gather(*list(sched._tasks))
    gate.open = asyncio.Event()


# --- incremental reserve ----------------------------------------------------------------------------------


async def test_a_manual_pull_queued_behind_500_backfill_chunks_starts_within_one_dispatch(
    engine: Engine,
) -> None:
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    for source, count in (("asc", 200), ("ga4", 200), ("ads", 100)):
        _backfill(queue, source, count)
    sched = _scheduler(queue, gate, clock)
    sched.dispatch()  # the backfill takes every slot it may
    await asyncio.sleep(0)
    assert len(gate.started) == DEFAULT_MAX_BACKGROUND
    manual = queue.enqueue(JobKind.PULL, "ads", "insights", priority=Priority.MANUAL, now=T0)
    await asyncio.sleep(0)
    assert sched.dispatch() == 1
    await asyncio.sleep(0)
    assert gate.started[-1].job_id == manual
    await _drain(sched, gate)


async def test_a_manual_job_starts_while_two_backfill_jobs_of_its_own_source_run(engine: Engine) -> None:
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    _backfill(queue, "asc", 50)
    sched = _scheduler(queue, gate, clock)
    sched.dispatch()
    await asyncio.sleep(0)
    assert [j.source_id for j in gate.started] == ["asc", "asc"]  # the connection's max_concurrent: 2
    manual = queue.enqueue(JobKind.PULL, "asc", "sales", priority=Priority.MANUAL, now=T0)
    assert sched.dispatch() == 1
    await asyncio.sleep(0)
    assert gate.started[-1].job_id == manual
    await _drain(sched, gate)


async def test_background_never_takes_the_last_slot(engine: Engine) -> None:
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    for source in "abcdefgh":
        _backfill(queue, source, 5)
    sched = _scheduler(queue, gate, clock, max_concurrency=3, max_background=10)
    sched.dispatch()
    await asyncio.sleep(0)
    assert len(gate.started) == 2  # one of the three slots stays free for priority <= PULL
    await _drain(sched, gate)


def test_dispatch_limits_come_from_settings_with_defaults(engine: Engine) -> None:
    assert dispatch_limits(engine) == (DEFAULT_MAX_CONCURRENCY, DEFAULT_MAX_BACKGROUND) == (6, 4)
    set_setting(engine, MAX_CONCURRENCY_KEY, 8)
    set_setting(engine, MAX_BACKGROUND_KEY, 5)
    assert dispatch_limits(engine) == (8, 5)
    set_setting(engine, MAX_BACKGROUND_KEY, 8)  # no slot left for the incremental lane: refused
    assert dispatch_limits(engine) == (6, 4)


# --- round-robin --------------------------------------------------------------------------------------------


async def test_dispatch_alternates_sources_and_a_new_sources_newer_windows_do_not_take_every_slot(
    engine: Engine,
) -> None:
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    _backfill(queue, "asc", 40, newest=date(2026, 10, 1))  # older history, connected first
    _backfill(queue, "ga4", 40)  # connected later: its windows are all newer
    wide = BucketPolicy(capacity=100, refill_per_second=100, max_concurrent=10)
    sched = _scheduler(queue, gate, clock, default_bucket=wide, max_concurrency=6, max_background=4)
    sched.dispatch()
    await asyncio.sleep(0)
    assert Counter(j.source_id for j in gate.started) == {"asc": 2, "ga4": 2}
    await _drain(sched, gate)

    gate.started.clear()
    one = _scheduler(queue, gate, clock, default_bucket=wide, max_concurrency=2, max_background=1)
    for _ in range(6):
        one.dispatch()
        await _drain(one, gate)
    order = [j.source_id for j in gate.started]
    assert all(a != b for a, b in pairwise(order)), order  # the sources take turns
    # newest window first inside one source
    ga4 = [j.window_end for j in gate.started if j.source_id == "ga4" and j.window_end is not None]
    assert ga4 == sorted(ga4, reverse=True)


async def test_no_source_gets_zero_dispatches_over_30_fake_minutes(engine: Engine) -> None:
    """The fairness check against the post-P11.33 baseline (recorded in RUNLOG): three sources' backfills,
    app defaults (6 slots, 4 background, ``CONNECTOR_DISPATCH``), one-minute jobs."""
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    _backfill(queue, "asc", 500, newest=date(2026, 9, 1))
    _backfill(queue, "ga4", 500, newest=date(2026, 11, 1))
    _backfill(queue, "ads", 170)
    sched = _scheduler(queue, gate, clock)
    for _ in range(30):
        sched.dispatch()
        await _drain(sched, gate)
        clock.now += timedelta(minutes=1)
    counts = Counter(j.source_id for j in gate.started)
    assert set(counts) == {"asc", "ga4", "ads"}
    assert min(counts.values()) > 0
    assert max(counts.values()) - min(counts.values()) <= 1, counts
    assert sum(counts.values()) == 30 * DEFAULT_MAX_BACKGROUND


# --- dispatch policy ----------------------------------------------------------------------------------------


def _spec(connector_id: str, dispatch: dict[str, Any] | None) -> Any:
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["id"] = connector_id
    if dispatch is not None:
        raw["dispatch"] = dispatch
    return parse_spec(raw, f"{connector_id}.yaml")


def test_connections_get_the_connector_policy_and_repo_syncs_keep_repo_bucket(
    engine: Engine, tmp_path: Path
) -> None:
    store = ProjectStore(engine)
    store.create_project("Pilot", project_id="pilot")
    for cid, source in (("conn-plain", "plain"), ("conn-tuned", "tuned")):
        store.add_connection(
            cid, source=source, level="project", display_name=source, owner_project_id="pilot"
        )
    tuned = _spec("tuned", {"burst": 3, "starts_per_minute": 2, "max_concurrent": 1})
    shipped = {
        "plain": SimpleNamespace(spec=_spec("plain", None)),
        "tuned": SimpleNamespace(spec=tuned),
    }
    pulls = ConnectionPulls(engine, tmp_path / "lake", lambda _c: {}, lambda: shipped)
    policy = dispatch_policy(pulls)

    assert policy("conn-plain", JobKind.BACKFILL) == CONNECTOR_DISPATCH
    assert policy("conn-plain", JobKind.PULL) == CONNECTOR_DISPATCH
    assert policy("conn-plain", JobKind.PULL) != REPO_BUCKET
    assert policy("conn-tuned", JobKind.PULL) == BucketPolicy(
        capacity=3, refill_per_second=2 / 60, max_concurrent=1
    )  # the yaml override changes only that connector's policy
    assert policy("conn-plain", JobKind.REPO_SYNC) == REPO_BUCKET
    assert policy("unknown", JobKind.GAP_SCAN) == CONNECTOR_DISPATCH


def test_a_bad_dispatch_declaration_is_refused() -> None:
    from mia.connectors.base.spec import SpecError

    with pytest.raises(SpecError) as caught:
        _spec("bad", {"burst": 0, "max_concurrent": 99, "rps": 1})
    problems = " ".join(caught.value.problems)
    assert "dispatch.burst" in problems
    assert "dispatch.max_concurrent" in problems
    assert "dispatch.rps" in problems


async def test_a_repo_sync_and_a_pull_of_one_connection_use_separate_buckets(engine: Engine) -> None:
    queue, clock, gate = JobQueue(engine), Clock(), Gate()
    tight = BucketPolicy(capacity=1, refill_per_second=1 / 3600, max_concurrent=1)
    queue.enqueue(JobKind.PULL, "gh", "issues", priority=Priority.PULL, now=T0)
    queue.enqueue(JobKind.REPO_SYNC, "gh", "repo:a", priority=Priority.PULL, now=T0)
    handlers = {JobKind.PULL: gate, JobKind.REPO_SYNC: gate}

    def policy(_source: str, kind: JobKind) -> BucketPolicy:
        return REPO_BUCKET if kind is JobKind.REPO_SYNC else tight

    sched = Scheduler(queue, handlers, clock=clock, policy=policy)
    assert sched.dispatch() == 2
    await _drain(sched, gate)
