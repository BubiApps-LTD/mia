# SPDX-License-Identifier: AGPL-3.0-only

"""A stream's failure state follows its incremental lane in completion order (J-09, P4 review r1, P11.37).

The scheduler runs jobs by priority, so a later-enqueued pull can finish before an earlier one.
``sync_status`` and ``mia_overview`` judge the stream by the scheduled or manual pull that finished last
(``finished_at``, then ``job_id`` on a tie): a failure after an earlier success stays reported, and a success
after an earlier failure clears it. Backfill and gap-fill parts are the stream's history: they never fail
the stream and never clear a pull failure (P11.37).
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import insert
from sqlalchemy.engine import Engine

from mia.mcp.reader import Caller, ReadService
from mia.scheduler.model import to_text
from mia.state import open_state, state_path
from mia.state.schema import jobs

READER = Caller("tok-agent", ("read",), None)
T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
SOURCE = "con_meta"
STREAM = "campaign_country_daily"


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    engine = open_state(state_path(data_dir))
    try:
        yield engine
    finally:
        engine.dispose()


def _job(
    engine: Engine, job_id: int, kind: str, status: str, finished: datetime | None, error: str | None
) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(jobs).values(
                job_id=job_id,
                kind=kind,
                source_id=SOURCE,
                stream=STREAM,
                priority=10 if kind == "pull" else 50,
                status=status,
                attempts=1,
                not_before=to_text(T0),
                dedupe_key=f"{kind}:{job_id}",
                created_at=to_text(T0),
                started_at=to_text(T0),
                finished_at=None if finished is None else to_text(finished),
                error=error,
            )
        )


def _state(engine: Engine) -> tuple[dict[str, Any], dict[str, Any]]:
    service = ReadService(lambda: engine, lambda: None, clock=lambda: T0 + timedelta(hours=1))
    overview = service.mia_overview(READER)
    [stream] = [s for s in service.sync_status(READER, "portfolio")["streams"] if s["stream"] == STREAM]
    return overview, stream


def test_a_pull_failure_finishing_after_an_earlier_enqueued_success_stays_reported(engine: Engine) -> None:
    # pull job 1 is enqueued first; the manual pull job 2 finishes first, then job 1 fails
    _job(engine, 1, "pull", "failed", T0 + timedelta(minutes=5), "the source refused the window")
    _job(engine, 2, "pull", "done", T0 + timedelta(minutes=1), None)
    overview, stream = _state(engine)
    assert stream["last_error"] == "the source refused the window"
    assert stream["health"] == "failed"
    assert overview["failed_jobs"] == 1
    assert f"stream {SOURCE}/{STREAM}: last pull failed" in overview["warnings"]


def test_a_success_finishing_after_an_earlier_enqueued_failure_clears_it(engine: Engine) -> None:
    _job(engine, 1, "pull", "done", T0 + timedelta(minutes=5), None)
    _job(engine, 2, "pull", "failed", T0 + timedelta(minutes=1), "the source refused the window")
    overview, stream = _state(engine)
    assert stream["last_error"] is None
    assert stream["health"] == "ok"
    assert overview["failed_jobs"] == 0
    assert stream["jobs"] == {"pull_done": 1, "pull_failed": 1}


def test_a_tie_on_finished_at_is_broken_by_job_id(engine: Engine) -> None:
    same = T0 + timedelta(minutes=2)
    _job(engine, 1, "pull", "done", same, None)
    _job(engine, 2, "pull", "failed", same, "the source refused the window")
    overview, stream = _state(engine)
    assert stream["last_error"] == "the source refused the window"
    assert overview["failed_jobs"] == 1


def test_a_backfill_failure_after_a_pull_success_is_history_not_the_stream_health(engine: Engine) -> None:
    """P11.37: the change-events case: pull OK, a backfill chunk fails later, the stream stays OK."""
    _job(engine, 1, "pull", "done", T0 + timedelta(minutes=1), None)
    _job(engine, 2, "backfill", "failed", T0 + timedelta(minutes=5), "the source refused the window")
    overview, stream = _state(engine)
    assert (stream["health"], stream["last_error"]) == ("ok", None)
    assert stream["history"] == {"done": 0, "failed": 1, "pending": 0}
    assert overview["failed_jobs"] == 0
    assert not [w for w in overview["warnings"] if "failed" in w]


def test_history_successes_after_a_pull_failure_never_clear_it(engine: Engine) -> None:
    """P11.37: the vitals case: the daily pull fails, later backfill parts and a gap fill succeed."""
    _job(engine, 1, "pull", "failed", T0 + timedelta(minutes=1), "HTTP 400")
    _job(engine, 2, "backfill", "done", T0 + timedelta(minutes=5), None)
    _job(engine, 3, "gap_fill", "done", T0 + timedelta(minutes=6), None)
    _job(engine, 4, "backfill", "queued", None, None)
    overview, stream = _state(engine)
    assert (stream["health"], stream["last_error"]) == ("failed", "HTTP 400")
    assert stream["history"] == {"done": 2, "failed": 0, "pending": 1}
    assert overview["failed_jobs"] == 1


def test_a_queued_pull_of_a_failed_stream_reads_retrying(engine: Engine) -> None:
    _job(engine, 1, "pull", "failed", T0 + timedelta(minutes=1), "HTTP 500")
    _job(engine, 2, "pull", "queued", None, None)
    overview, stream = _state(engine)
    assert stream["health"] == "retrying"
    assert overview["failed_jobs"] == 1


def test_overview_warns_on_held_streams_and_binding_waits(engine: Engine) -> None:
    """P14.16: a held stream and a connection waiting for a binding are named in mia_overview's warnings and
    the held stream counts in failed_jobs and held_streams (both tools read the shared stream health)."""
    from typing import cast as _cast

    from mia import __version__
    from mia.connectors.ga4 import Ga4Connector
    from mia.mcp.sandbox.runner import Worker
    from mia.state.holds import StreamHoldStore, current_basis
    from mia.state.projects import ProjectStore

    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        "conn-play", source="google_play", level="project", display_name="Play", owner_project_id="prj-a"
    )
    projects.add_connection("ga4-unbound", source="ga4", level="account", display_name="GA4")
    StreamHoldStore(engine).hold(
        "conn-play",
        "releases",
        kind="permission",
        reason="HTTP 403: the caller lacks access",
        basis=current_basis(engine, "conn-play", __version__),
        now=T0,
    )

    class _Empty:
        def query(self, sql: str, **_: Any) -> Any:
            class _R:
                columns: tuple[str, ...] = ()
                rows: tuple[tuple[Any, ...], ...] = ()

            return _R()

    worker = _cast("Worker", _Empty())
    service = ReadService(lambda: engine, lambda: worker, clock=lambda: T0 + timedelta(hours=1))
    service.configure_sources(lambda: {}, lambda: {"ga4": Ga4Connector()})
    overview = service.mia_overview(READER)
    held = [w for w in overview["warnings"] if "conn-play/releases" in w]
    assert held, overview["warnings"]
    assert "needs attention (held: permission)" in held[0]
    assert "HTTP 403: the caller lacks access" in held[0]
    waits = [w for w in overview["warnings"] if "ga4-unbound" in w]
    assert waits == ["connection ga4-unbound (ga4): waiting for a binding, nothing is pulled"], overview[
        "warnings"
    ]
    assert overview["held_streams"] == 1
    assert overview["failed_jobs"] >= 1
    project = service.project_overview(Caller("tok-a", ("read",), ("prj-a",)), "prj-a")
    assert [w for w in project["warnings"] if "conn-play/releases" in w and "needs attention" in w]
    assert not [w for w in project["warnings"] if "ga4-unbound" in w]  # not this project's connection


def test_streams_of_a_rejected_connection_are_stopped_in_every_status_tool(engine: Engine) -> None:
    """P15.07: an auth_error connection stops every one of its streams, and sync_status, the overviews and
    mia doctor all say so: no stream of it reads 'ok' or counts as failing, and sync_status carries the
    connection status on each row and the connection warning."""
    from mia.doctor import Status, check_sources
    from mia.state.projects import ProjectStore

    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection("conn-asc", source="app_store_connect", level="account", display_name="ASC")
    projects.bind("prj-a", "conn-asc", "store_app", "1000000001")
    projects.set_connection_status("conn-asc", "auth_error")
    stopped_at = T0 - timedelta(hours=1)
    with engine.begin() as conn:
        for job_id, stream, job_status, finished, error, kind in (
            (1, "analytics_downloads_daily", "done", T0 - timedelta(hours=2), None, None),
            (
                2,
                "customer_reviews",
                "failed",
                stopped_at,
                "AuthError: HTTP 401 from api.appstoreconnect.apple.com",
                "auth",
            ),
        ):
            conn.execute(
                insert(jobs).values(
                    job_id=job_id,
                    kind="pull",
                    source_id="conn-asc",
                    stream=stream,
                    priority=10,
                    status=job_status,
                    attempts=1,
                    not_before=to_text(finished),
                    dedupe_key=f"pull:{job_id}",
                    created_at=to_text(finished),
                    started_at=to_text(finished),
                    finished_at=to_text(finished),
                    error=error,
                    error_kind=kind,
                )
            )
    caller = Caller("tok-a", ("read",), ("prj-a",))
    service = ReadService(lambda: engine, lambda: None, clock=lambda: T0)
    status = service.sync_status(caller, "prj-a")
    rows = {s["stream"]: s for s in status["streams"] if s["connection_id"] == "conn-asc"}
    assert set(rows) == {"analytics_downloads_daily", "customer_reviews"}, status["streams"]
    for row in rows.values():
        assert row["health"] == "stopped", row
        assert row["connection_status"] == "auth_error"
        assert row["stopped"] == {"connection_status": "auth_error", "since": "2026-03-01T11:00:00Z"}
        assert "connection conn-asc is auth_error" in row["will_not_sync"]
        assert "rejected the saved credential" in row["will_not_sync"]
    assert [w for w in status["warnings"] if "conn-asc (app_store_connect): status auth_error" in w], status[
        "warnings"
    ]
    overview = service.mia_overview(caller)
    assert overview["stopped_streams"] == 2
    assert overview["failing_streams"] == 0
    project = service.project_overview(caller, "prj-a")
    assert project["stopped_streams"] == 2
    assert project["failing_streams"] == 0
    check = check_sources(engine, now=T0)
    assert check.status is Status.WARN
    assert "connection conn-asc: auth_error, 2 stream(s) stopped" in check.detail
    assert "0 stream(s) ok" in check.detail
