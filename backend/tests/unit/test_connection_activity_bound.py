# SPDX-License-Identifier: AGPL-3.0-only

"""P15.26: the connection page's sync errors stay bounded as the job history grows.

``ConnectionStreamStore.activity`` reads only the failed jobs of the last ``ERRORS_LOOKBACK`` (at most the
newest ``ERROR_SCAN`` of them) and only the good jobs that finished after the oldest of those, so a
``GET /api/connections/{id}`` never loads the whole never-pruned jobs table. Resolution (P15.05) is unchanged
inside that window.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state
from mia.state.connections import ERRORS_LOOKBACK, ConnectionStreamStore

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
CONN = "conn-bound"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    opened = open_state(tmp_path / "state.sqlite")
    try:
        yield opened
    finally:
        opened.dispose()


def _job(
    queue: JobQueue,
    kind: JobKind,
    stream: str,
    at: datetime,
    *,
    error: str | None = None,
    error_kind: str | None = None,
    window: tuple[date, date] | None = None,
) -> None:
    priority = Priority.PULL if kind is JobKind.PULL else Priority.BACKFILL
    job = queue.enqueue(kind, CONN, stream, priority=priority, now=at, window=window)
    assert job is not None
    assert queue.claim(job, at)
    if error is None:
        queue.complete(job, at)
    else:
        queue.fail(job, at, error, error_kind=error_kind)


def test_failures_older_than_the_lookback_are_not_read(engine: Engine) -> None:
    queue = JobQueue(engine)
    # an open pull error just outside the window, and one just inside it (another stream)
    _job(queue, JobKind.PULL, "old_stream", NOW - ERRORS_LOOKBACK - timedelta(hours=1), error="500 old")
    _job(queue, JobKind.PULL, "new_stream", NOW - ERRORS_LOOKBACK + timedelta(hours=1), error="500 new")
    # an auth error inside the window, resolved by a later good job of any stream
    _job(queue, JobKind.PULL, "new_stream", NOW - timedelta(days=2), error="401", error_kind="auth")
    _job(queue, JobKind.PULL, "other", NOW - timedelta(days=1))

    errors = ConnectionStreamStore(engine, clock=lambda: NOW).activity(CONN).errors

    assert [(e.stream, e.error, e.resolved_at) for e in errors] == [
        ("new_stream", "500 new", None),
        ("new_stream", "401", NOW - timedelta(days=1)),
    ]


def test_at_most_error_scan_failed_jobs_are_resolved(engine: Engine) -> None:
    queue = JobQueue(engine)
    for i in range(8):
        _job(queue, JobKind.PULL, f"s{i}", NOW - timedelta(hours=8 - i), error=f"500 #{i}")

    store = ConnectionStreamStore(engine, clock=lambda: NOW)
    errors = store.activity(CONN, scan_errors=5).errors

    # the five newest failed jobs, newest first; the three older ones are never read
    assert [e.error for e in errors] == ["500 #7", "500 #6", "500 #5", "500 #4", "500 #3"]
    assert len(store.activity(CONN).errors) == 8


def test_resolution_inside_the_window_is_unchanged(engine: Engine) -> None:
    queue = JobQueue(engine)
    day = date(2026, 6, 9)
    t0 = NOW - timedelta(days=3)
    # a pull error resolved by a later good backfill of its stream, not by another stream's pull
    _job(queue, JobKind.PULL, "a", t0, error="500 a")
    _job(queue, JobKind.PULL, "b", t0 + timedelta(hours=1))
    _job(queue, JobKind.BACKFILL, "a", t0 + timedelta(hours=2), window=(day, day))
    # a gap fill resolved only by a later good job of its stream whose window covers its day
    _job(queue, JobKind.GAP_FILL, "b", t0, error="400 day", window=(day, day))
    _job(queue, JobKind.PULL, "b", t0 + timedelta(hours=3), window=(date(2026, 6, 10), date(2026, 6, 11)))
    _job(queue, JobKind.BACKFILL, "b", t0 + timedelta(hours=4), window=(date(2026, 6, 1), date(2026, 6, 30)))
    # many good jobs before the failures are never needed to resolve them
    for i in range(50):
        _job(queue, JobKind.PULL, "a", t0 - timedelta(hours=50 - i))

    errors = ConnectionStreamStore(engine, clock=lambda: NOW).activity(CONN).errors

    assert [(e.stream, e.kind, e.resolved_at) for e in errors] == [
        ("b", "gap_fill", t0 + timedelta(hours=4)),
        ("a", "pull", t0 + timedelta(hours=2)),
    ]
