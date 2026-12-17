# SPDX-License-Identifier: AGPL-3.0-only

"""P15.26: the connection page's sync errors stay bounded as the job history grows.

``ConnectionStreamStore.activity`` reads only the failed jobs of the last ``ERRORS_LOOKBACK`` and only the
good jobs that finished after the oldest of those, so a ``GET /api/connections/{id}`` never loads the whole
never-pruned jobs table. Resolution (P15.05) is unchanged inside that window.
"""

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, event, insert, select

from mia.scheduler import JobKind, JobQueue, Priority
from mia.scheduler.model import to_text
from mia.state import create_state_engine, open_state
from mia.state.connections import ERRORS_LOOKBACK, ConnectionStreamStore
from mia.state.migrations import _config
from mia.state.projects import ProjectStore
from mia.state.schema import jobs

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


def test_at_most_recent_errors_resolved_errors_are_listed(engine: Engine) -> None:
    queue = JobQueue(engine)
    for i in range(8):
        _job(queue, JobKind.PULL, f"s{i}", NOW - timedelta(hours=8 - i), error=f"500 #{i}")
        _job(queue, JobKind.PULL, f"s{i}", NOW - timedelta(hours=8 - i, minutes=-30))

    store = ConnectionStreamStore(engine, clock=lambda: NOW)
    errors = store.activity(CONN, recent_errors=5).errors

    # the five newest resolutions, newest first
    assert [e.error for e in errors] == ["500 #7", "500 #6", "500 #5", "500 #4", "500 #3"]
    assert len(store.activity(CONN).errors) == 8


def test_resolved_failures_never_push_an_open_error_out(engine: Engine) -> None:
    """P15.28: resolved errors never take the place of open ones. 720 failures of one
    recovering stream (each resolved by its next good pull) do not hide an older open error of another
    stream; ``open_errors`` still bounds the open list."""
    queue = JobQueue(engine)
    start = NOW - timedelta(minutes=20 * 720 + 60)  # the newest resolutions are inside RESOLVED_ERRORS_FOR
    _job(queue, JobKind.PULL, "broken", start - timedelta(hours=2), error="500 broken")
    day = (date(2026, 6, 9), date(2026, 6, 9))
    _job(queue, JobKind.GAP_FILL, "hist", start - timedelta(hours=1), error="400 day", window=day)
    # a good pull of the history stream does not cover the gap-fill's day: the gap-fill stays open
    _job(queue, JobKind.PULL, "hist", start - timedelta(minutes=30))
    for i in range(720):
        at = start + timedelta(minutes=20 * i)
        _job(queue, JobKind.PULL, "flaky", at, error=f"500 flaky #{i}")
        _job(queue, JobKind.PULL, "flaky", at + timedelta(minutes=10))
    store = ConnectionStreamStore(engine, clock=lambda: NOW)

    errors = store.activity(CONN).errors

    assert [(e.stream, e.error, e.resolved_at) for e in errors[:2]] == [
        ("hist", "400 day", None),
        ("broken", "500 broken", None),
    ]
    # the newest resolved errors follow, bounded by ``recent_errors``
    assert [e.error for e in errors[2:]] == [f"500 flaky #{i}" for i in range(719, 709, -1)]
    # open errors are never cut by the resolved ones' limit, only by ``open_errors``
    assert [e.error for e in store.activity(CONN, recent_errors=1).errors[:2]] == ["400 day", "500 broken"]
    assert [e.error for e in store.activity(CONN, open_errors=1, recent_errors=0).errors] == ["400 day"]


def test_newer_failures_never_push_a_recently_resolved_error_out(engine: Engine) -> None:
    """P15.32: 510 newer open failures do not use up what the resolved errors may take, so one resolved five
    days ago stays listed; neither do newer failures that were resolved before it (newest resolution
    first)."""
    queue = JobQueue(engine)
    resolved_at = NOW - timedelta(days=5)
    _job(queue, JobKind.PULL, "fixed", resolved_at - timedelta(days=15), error="500 fixed")
    # newer failures of another stream, resolved while "fixed" was still failing
    for i in range(510):
        _job(queue, JobKind.PULL, "flaky", NOW - timedelta(days=15, minutes=510 - i), error=f"500 flaky #{i}")
    _job(queue, JobKind.PULL, "flaky", NOW - timedelta(days=14))
    _job(queue, JobKind.PULL, "fixed", resolved_at)
    # a stream that has failed ever since, with no good pull
    for i in range(510):
        _job(queue, JobKind.PULL, "broken", NOW - timedelta(minutes=510 - i), error=f"500 broken #{i}")

    errors = ConnectionStreamStore(engine, clock=lambda: NOW).activity(CONN).errors

    assert [(e.error, e.resolved_at) for e in errors] == [
        *((f"500 broken #{i}", None) for i in range(509, 489, -1)),
        ("500 fixed", resolved_at),
    ]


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


def test_an_open_credential_error_older_than_the_lookback_stays_listed_on_auth_error(engine: Engine) -> None:
    """P15.27: while the connection is still ``auth_error`` its credential errors stay open (P15.25), so the
    lookback does not hide them; older errors of other kinds and resolved credential errors stay unread."""
    store = ProjectStore(engine)
    store.add_connection(CONN, source="example_ads", level="account", display_name="Example")
    queue = JobQueue(engine)
    old = NOW - ERRORS_LOOKBACK - timedelta(days=10)
    # a 401 resolved by a passed test long ago, then the 401 that stopped the connection 31+ days ago
    _job(queue, JobKind.PULL, "a", old - timedelta(days=5), error="401 first", error_kind="auth")
    store.mark_credential_checked(CONN, old - timedelta(days=4))
    _job(queue, JobKind.PULL, "a", old, error="401 rejected", error_kind="auth")
    _job(queue, JobKind.PULL, "b", old + timedelta(hours=1), error="403 denied", error_kind="permission")
    _job(queue, JobKind.PULL, "b", old + timedelta(hours=2), error="500 old")
    store.set_connection_status(CONN, "auth_error")
    # a good job and a pull error inside the window; a held connection starts no pull, only a repo sync asked
    # for by hand, which proves nothing about the key (P15.30)
    _job(queue, JobKind.REPO_SYNC, "repo:a/b", NOW - timedelta(days=2))
    _job(queue, JobKind.PULL, "c", NOW - timedelta(days=1), error="500 new")
    activity = ConnectionStreamStore(engine, clock=lambda: NOW).activity

    assert [(e.stream, e.error, e.resolved_at) for e in activity(CONN).errors] == [
        ("c", "500 new", None),
        ("b", "403 denied", None),
        ("a", "401 rejected", None),
    ]
    assert [e.error for e in activity(CONN, open_errors=2).errors] == ["500 new", "403 denied"]

    # once the connection is off auth_error the lookback applies again
    store.set_connection_status(CONN, "active")
    assert [e.error for e in activity(CONN).errors] == ["500 new"]


def test_a_passed_test_resolves_only_a_credential_error_still_open_at_that_time(engine: Engine) -> None:
    """P15.29: a credential error already resolved by a good job is not re-dated by a later passed test, so an
    old resolved error does not come back into the recently resolved list. A good job resolves it only when
    it started after the failure (the connection was not held then); an in-flight job that started before a
    401 and finished after it proves nothing (P15.25), so the test still resolves that one."""
    store = ProjectStore(engine)
    store.add_connection(CONN, source="example_ads", level="account", display_name="Example")
    queue = JobQueue(engine)
    t1 = NOW - timedelta(days=12)
    # a 403 on an optional stream that never held the connection, fixed by the next good pull an hour later
    _job(queue, JobKind.PULL, "charts", t1, error="403 optional", error_kind="permission")
    _job(queue, JobKind.PULL, "revenue", t1 + timedelta(hours=1))
    # a 401 that stopped the connection; a pull started before it finished after it (in flight)
    t2 = NOW - timedelta(days=3)
    in_flight = queue.enqueue(JobKind.PULL, CONN, "revenue", priority=Priority.PULL, now=t2)
    assert in_flight is not None
    assert queue.claim(in_flight, t2 - timedelta(minutes=5))
    _job(queue, JobKind.PULL, "charts", t2, error="401 rejected", error_kind="auth")
    queue.complete(in_flight, t2 + timedelta(minutes=10))
    # a passed test, days after the optional 403 was resolved
    store.mark_credential_checked(CONN, t2 + timedelta(hours=2))
    store.set_connection_status(CONN, "active")
    activity = ConnectionStreamStore(engine, clock=lambda: NOW).activity

    # the 403 resolved twelve days ago stays out of the recent list; the 401 is resolved at the test's time
    assert [(e.error, e.resolved_at) for e in activity(CONN).errors] == [
        ("401 rejected", t2 + timedelta(hours=2)),
    ]
    # seen while its resolution is recent, the 403 keeps the good job's time, not the test's
    soon = ConnectionStreamStore(engine, clock=lambda: t1 + timedelta(days=6)).activity
    assert {e.error: e.resolved_at for e in soon(CONN).errors}["403 optional"] == t1 + timedelta(hours=1)
    early = {e.error: e.resolved_at for e in activity(CONN, recent_errors=10).errors}
    assert early.get("403 optional") is None  # older than RESOLVED_ERRORS_FOR: not listed at all


def test_a_new_auth_hold_does_not_reopen_credential_errors_a_later_pull_had_resolved(engine: Engine) -> None:
    """P15.30: a rejection that puts the connection on ``auth_error`` opens only the credential errors no good
    pull had started after. Older ones a good pull had resolved keep that resolution, before and inside the
    lookback. A repo sync asked for by hand runs on a held connection too, so it proves nothing (P15.25)."""
    store = ProjectStore(engine)
    store.add_connection(CONN, source="example_ads", level="account", display_name="Example")
    queue = JobQueue(engine)
    old, recent, hold = NOW - timedelta(days=40), NOW - timedelta(days=4), NOW - timedelta(days=1)
    # a 40-day-old optional 403 and a stray 401 four days ago, each followed by a good pull an hour later
    _job(queue, JobKind.PULL, "charts", old, error="403 old", error_kind="permission")
    _job(queue, JobKind.PULL, "revenue", old + timedelta(hours=1))
    _job(queue, JobKind.PULL, "charts", recent, error="401 stray", error_kind="auth")
    _job(queue, JobKind.PULL, "revenue", recent + timedelta(hours=1))
    # the rejection that holds the connection, then a repo sync started by hand during the hold
    _job(queue, JobKind.PULL, "revenue", hold, error="401 rejected", error_kind="auth")
    store.set_connection_status(CONN, "auth_error")
    _job(queue, JobKind.REPO_SYNC, "repo:a/b", hold + timedelta(hours=1))

    def listed(at: datetime) -> list[tuple[str, datetime | None]]:
        errors = ConnectionStreamStore(engine, clock=lambda: at).activity(CONN).errors
        return [(e.error, e.resolved_at) for e in errors]

    assert listed(NOW) == [("401 rejected", None), ("401 stray", recent + timedelta(hours=1))]
    # the hold outlives the lookback: its own error stays open (P15.27), the resolved ones stay away
    assert listed(NOW + ERRORS_LOOKBACK + timedelta(days=5)) == [("401 rejected", None)]
    # the passed test resolves the hold's error at its time and re-dates nothing
    store.mark_credential_checked(CONN, hold + timedelta(hours=2))
    store.set_connection_status(CONN, "active")
    assert listed(NOW) == [
        ("401 rejected", hold + timedelta(hours=2)),
        ("401 stray", recent + timedelta(hours=1)),
    ]


def test_a_second_passed_test_does_not_bring_an_expired_credential_error_back(engine: Engine) -> None:
    """P15.31: a credential error is resolved by the first passed test after it, whatever later tests pass.
    A later test re-dated it to a good pull that ran between the two tests, or to itself when none ran, so
    an error already out of the recently resolved list came back. A later test still resolves newer errors."""
    store = ProjectStore(engine)
    for conn_id in (CONN, "conn-other"):
        store.add_connection(conn_id, source="example_ads", level="account", display_name="Example")
    queue = JobQueue(engine)
    t1, t2 = NOW - timedelta(days=20), NOW - timedelta(days=10)
    # two holds, each ended by a passed test an hour later; the next good pull runs only five days ago
    _job(queue, JobKind.PULL, "revenue", t1, error="401 first", error_kind="auth")
    store.mark_credential_checked(CONN, t1 + timedelta(hours=1))
    _job(queue, JobKind.PULL, "revenue", t2, error="403 second", error_kind="permission")
    store.mark_credential_checked(CONN, t2 + timedelta(hours=1))
    _job(queue, JobKind.PULL, "revenue", NOW - timedelta(days=5))

    def listed(at: datetime) -> list[tuple[str, datetime | None]]:
        errors = ConnectionStreamStore(engine, clock=lambda: at).activity(CONN).errors
        return [(e.error, e.resolved_at) for e in errors]

    assert listed(NOW) == []  # both left the list three or more days ago
    # a new 401, then the next passed tests; a test of another connection changes nothing here
    _job(queue, JobKind.PULL, "revenue", NOW - timedelta(days=3), error="401 new", error_kind="auth")
    store.mark_credential_checked("conn-other", NOW - timedelta(days=3, hours=-1))
    assert listed(NOW)[0] == ("401 new", None)
    store.mark_credential_checked(CONN, NOW - timedelta(days=2))
    store.mark_credential_checked(CONN, NOW - timedelta(hours=1))

    assert listed(NOW) == [("401 new", NOW - timedelta(days=2))]
    # each old error keeps its own test's time (read while that was recent)
    assert ("403 second", t2 + timedelta(hours=1)) in listed(t2 + timedelta(days=6))
    assert ("401 first", t1 + timedelta(hours=1)) in listed(t1 + timedelta(days=6))


def test_the_upgrade_keeps_the_resolution_of_the_last_recorded_test(tmp_path: Path) -> None:
    """P15.31, revision 0037: an error the last test had resolved before the upgrade keeps that test's time
    when the next one passes; open errors, pull errors and untested connections get no test time."""
    path = tmp_path / "old.sqlite"
    old = create_state_engine(path)
    with old.connect() as at_0036:
        command.upgrade(_config(at_0036), "0036")
    old.dispose()
    raw = sqlite3.connect(path)
    tested = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    for conn_id, checked in ((CONN, "2026-12-01T09:00:00Z"), ("untested", None)):
        raw.execute(
            "INSERT INTO connections (connection_id, source, level, display_name, status, created_at,"
            " credential_checked_at) VALUES (?, 'example_ads', 'account', 'Example', 'active',"
            " '2026-11-01T00:00:00Z', ?)",
            (conn_id, checked),
        )
    rows = (
        (CONN, "401 before", "auth", tested - timedelta(microseconds=1)),
        (CONN, "401 same moment", "auth", tested),
        (CONN, "403 after", "permission", tested + timedelta(days=1)),
        (CONN, "500 before", None, tested - timedelta(days=1)),
        ("untested", "401 untested", "auth", tested - timedelta(days=1)),
    )
    for i, (conn_id, error, kind, at) in enumerate(rows):
        raw.execute(
            "INSERT INTO jobs (kind, source_id, stream, priority, status, attempts, not_before, dedupe_key,"
            " created_at, finished_at, error, error_kind)"
            " VALUES ('pull', ?, 's', 1, 'failed', 1, ?, ?, ?, ?, ?, ?)",
            (conn_id, to_text(at), str(i), to_text(at), to_text(at), error, kind),
        )
    raw.commit()
    raw.close()

    upgraded = open_state(path)
    try:
        with upgraded.connect() as conn:
            rows_now = conn.execute(select(jobs.c.error, jobs.c.credential_checked_at)).all()
            stamps = {r.error: r.credential_checked_at for r in rows_now}
        assert stamps == {
            "401 before": "2026-12-01T09:00:00Z",
            "401 same moment": None,
            "403 after": None,
            "500 before": None,
            "401 untested": None,
        }
        ProjectStore(upgraded).mark_credential_checked(CONN, NOW - timedelta(hours=1))
        errors = ConnectionStreamStore(upgraded, clock=lambda: NOW).activity(CONN).errors
        resolved = {e.error: e.resolved_at for e in errors if e.error_kind is not None}
        # "401 before" was resolved eleven days ago: not listed
        assert resolved == {
            "401 same moment": NOW - timedelta(hours=1),
            "403 after": NOW - timedelta(hours=1),
        }
    finally:
        upgraded.dispose()


def _bulk(engine: Engine, rows: Sequence[Mapping[str, object]]) -> None:
    base = {
        "priority": int(Priority.BACKFILL),
        "attempts": 1,
        "window_start": None,
        "window_end": None,
        "error": None,
        "error_kind": None,
    }
    with engine.begin() as conn:
        conn.execute(insert(jobs), [{**base, **row} for row in rows])


def _vm_steps(engine: Engine, connection_id: str) -> int:
    """SQLite VM instructions (in thousands) one ``activity`` call executes: a deterministic cost measure."""
    steps = [0]

    def count() -> int:
        steps[0] += 1
        return 0

    def arm(conn: object, cursor: object, *_: object) -> None:
        conn.connection.dbapi_connection.set_progress_handler(count, 1000)  # type: ignore[attr-defined]

    event.listen(engine, "before_cursor_execute", arm)
    try:
        ConnectionStreamStore(engine, clock=lambda: NOW).activity(connection_id)
    finally:
        event.remove(engine, "before_cursor_execute", arm)
    return steps[0]


def test_open_error_lookup_does_not_rescan_good_jobs_per_failure(engine: Engine) -> None:
    """P15 review r1: finding the open failures costs one read of the good jobs, not one per failure. A
    connection with many failed, never-covered gap fills next to a large history of good jobs on other
    connections costs about the same whether it has 40 or 400 such failures."""
    t0 = NOW - timedelta(days=20)
    other = [
        {
            "kind": JobKind.PULL.value,
            "source_id": f"other-{i % 7}",
            "stream": "s",
            "status": "done",
            "not_before": to_text(t0),
            "dedupe_key": f"other-{i}",
            "created_at": to_text(t0),
            "started_at": to_text(t0 + timedelta(seconds=i)),
            "finished_at": to_text(t0 + timedelta(seconds=i)),
        }
        for i in range(20000)
    ]
    _bulk(engine, other)

    def failures(conn_id: str, n: int) -> list[dict[str, object]]:
        return [
            {
                "kind": JobKind.GAP_FILL.value,
                "source_id": conn_id,
                "stream": "hist",
                "status": "failed",
                "not_before": to_text(t0),
                "dedupe_key": f"{conn_id}-{i}",
                "created_at": to_text(t0),
                "started_at": to_text(t0 + timedelta(minutes=i)),
                "finished_at": to_text(t0 + timedelta(minutes=i)),
                "window_start": (date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                "window_end": (date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                "error": f"400 day {i}",
            }
            for i in range(n)
        ]

    _bulk(engine, failures("few", 40) + failures("many", 400))

    few, many = _vm_steps(engine, "few"), _vm_steps(engine, "many")

    assert many < 2 * few, (few, many)
