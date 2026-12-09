# SPDX-License-Identifier: AGPL-3.0-only

"""P11.56: every stream declares its freshness floor (``schedule.min_every``, ADR-0038).

- ``min_every`` is required, parses like ``every`` and is validated: positive, at most 30 days, at least a
  day for a stream its source publishes once a day (``publication_lag_days`` >= 1).
- Every shipped connector declares it for every stream, and the declared floor reaches the scheduler plan.
- Fake clock: a daily-published stream with "Sync every" 1 hour is pulled once a day, and so is a daily
  snapshot whose source publishes it the same day (the floor the old default would have set to 1 hour).
"""

import copy
import itertools
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine

from mia.connectors.base import SpecError, load_spec, parse_spec
from mia.connectors.base.spec import MAX_FRESHNESS_FLOOR, StreamSpec
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, Scheduler, StreamPlan
from mia.state import open_state
from mia.state.connections import ConnectionStreamStore
from mia.state.projects import ProjectStore

BACKEND = Path(__file__).resolve().parents[2]
EXAMPLE = BACKEND / "tests" / "fixtures" / "connectors" / "example" / "connector.yaml"
SHIPPED = sorted((BACKEND / "mia" / "connectors").glob("*/connector.yaml"))
T0 = datetime(2026, 11, 27, 0, 2, 49, tzinfo=UTC)
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
CONN = "conn-floor"


def _example() -> dict[str, Any]:
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _problems(raw: object) -> tuple[str, ...]:
    with pytest.raises(SpecError) as caught:
        parse_spec(raw, "test.yaml")
    return caught.value.problems


def _shipped_stream(connector: str, stream: str) -> StreamSpec:
    return load_spec(BACKEND / "mia" / "connectors" / connector / "connector.yaml").stream(stream)


# --- connector.yaml ---------------------------------------------------------------------------------


def test_min_every_parses_and_reaches_the_plan() -> None:
    spec = parse_spec(_example())
    insights = spec.stream("insights_daily_country")
    assert (insights.schedule.every, insights.schedule.min_every) == (timedelta(hours=6), timedelta(days=1))
    plan = insights.plan("conn-1")
    assert plan.min_every == plan.freshness_floor() == timedelta(days=1)
    raw = _example()
    raw["streams"][1]["schedule"] = {"every": "1d", "min_every": "7d", "publication_lag_days": 0}
    assert parse_spec(raw).stream("campaigns").plan("c").freshness_floor() == timedelta(days=7)
    raw["streams"][1]["schedule"]["min_every"] = "30m"  # an intraday floor below the declared every
    assert parse_spec(raw).stream("campaigns").schedule.min_every == timedelta(minutes=30)


def test_a_stream_without_min_every_is_rejected() -> None:
    raw = _example()
    del raw["streams"][0]["schedule"]["min_every"]
    assert "streams[0].schedule.min_every: is required" in _problems(raw)


@pytest.mark.parametrize(
    ("value", "lag", "needle"),
    [
        ("0h", 0, "'0h' must look like 30m, 6h or 1d"),  # positive only
        ("-1d", 0, "must look like 30m, 6h or 1d"),
        ("6 hours", 0, "must look like 30m, 6h or 1d"),
        (12, 0, "must be a non-empty string"),
        ("31d", 0, "must be at most 30 days"),
        ("721h", 0, "must be at most 30 days"),
        ("6h", 1, "must be at least 1d for a stream the source publishes once a day"),
        ("23h", 2, "must be at least 1d"),
    ],
)
def test_min_every_is_validated(value: object, lag: int, needle: str) -> None:
    raw = _example()
    raw["streams"][1]["schedule"] = {"every": "1d", "min_every": value, "publication_lag_days": lag}
    found = _problems(raw)
    assert any(p.startswith("streams[1].schedule.min_every:") and needle in p for p in found), found


def test_the_longest_floor_is_accepted() -> None:
    raw = _example()
    raw["streams"][1]["schedule"] = {"every": "1d", "min_every": "30d"}
    assert parse_spec(raw).stream("campaigns").schedule.min_every == MAX_FRESHNESS_FLOOR


def test_every_shipped_stream_declares_its_floor() -> None:
    assert len(SHIPPED) >= 17
    streams = 0
    for path in SHIPPED:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        for stream in raw["streams"]:
            assert "min_every" in stream["schedule"], f"{path.parent.name}.{stream['name']}"
            streams += 1
        spec = load_spec(path)
        for parsed in spec.streams:
            floor = parsed.plan(spec.id).freshness_floor()
            assert floor == parsed.schedule.min_every
            assert timedelta(0) < floor <= MAX_FRESHNESS_FLOOR
            if parsed.schedule.publication_lag_days >= 1:
                assert floor >= timedelta(days=1), f"{spec.id}.{parsed.name}"
        without = copy.deepcopy(raw)
        del without["streams"][0]["schedule"]["min_every"]
        assert any("schedule.min_every: is required" in p for p in _problems(without))
    assert streams == 114
    # P14.11: the per-customer REST streams are read in the same nightly pass as customers, subscriptions and
    # purchases, so they share that pass's daily floor.
    for name in ("subscription_transactions", "customer_events", "customers", "subscriptions", "purchases"):
        sched = _shipped_stream("revenuecat", name).schedule
        assert (sched.every, sched.min_every) == (timedelta(days=1), timedelta(days=1)), name


# --- fake clock ---------------------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    ProjectStore(eng).add_connection(CONN, source="google_play", level="account", display_name="X")
    yield eng
    eng.dispose()


async def _done(job: Job) -> None:
    return None


async def _pulls_over_three_days(engine: Engine, declared: StreamPlan) -> list[datetime]:
    store = ConnectionStreamStore(engine)
    store.set_sync_every(CONN, timedelta(hours=1))
    [plan] = store.plans(CONN, [declared])
    assert plan.every == timedelta(days=1)  # "Sync every" 1h does not go below the floor
    queue = JobQueue(engine)
    now = T0
    handlers = {k: _done for k in (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)}
    sched = Scheduler(queue, handlers, plans=[plan], clock=lambda: now, default_bucket=UNLIMITED)
    started: list[datetime] = []
    while now < T0 + timedelta(days=3):
        for job in queue.ready(now):
            assert queue.claim(job.job_id, now)
            queue.complete(job.job_id, now)
            started.append(now)
        sched.enqueue_due()
        now += timedelta(minutes=10)
    return started


async def test_a_daily_published_stream_with_sync_every_1h_is_pulled_once_a_day(engine: Engine) -> None:
    stream = _shipped_stream("google_play", "stats_installs")  # Play writes its statistics once a day
    assert (stream.schedule.publication_lag_days, stream.schedule.min_every) == (1, timedelta(days=1))
    started = await _pulls_over_three_days(engine, stream.plan(CONN))
    assert len(started) == 3, started
    assert {d.date() for d in started} == {(T0 + timedelta(days=n)).date() for n in range(3)}


async def test_a_daily_snapshot_published_the_same_day_is_pulled_once_a_day(engine: Engine) -> None:
    stream = _shipped_stream("revenuecat", "customers")  # the nightly scan; the old default floor was 1h
    assert (stream.schedule.publication_lag_days, stream.schedule.min_every) == (0, timedelta(days=1))
    started = await _pulls_over_three_days(engine, stream.plan(CONN))
    assert len(started) == 3, started
    assert [b - a for a, b in itertools.pairwise(started)] == [timedelta(days=1)] * 2
