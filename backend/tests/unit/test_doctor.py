# SPDX-License-Identifier: AGPL-3.0-only

"""P14.16: ``mia doctor``'s sources check reads the current health of each stream (the shared status
helper of ``sync_status`` and the overviews), not every failed job ever.

A failure followed by a successful pull is history (an info count, labelled lifetime), never a warning; a
pull that stopped only because nothing was bound is a binding wait (P11.51/P11.61), not a failed feed; a
held stream and a stream whose newest pull failed warn, naming the stream.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia import __version__
from mia.connectors.base.scope import NothingBound, PullScope
from mia.doctor import Status, check_sources
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import ProjectStore

T0 = datetime(2026, 11, 26, 22, 50, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        "conn-play", source="google_play", level="project", display_name="Play", owner_project_id="prj-a"
    )
    projects.add_connection("ga4-unbound", source="ga4", level="account", display_name="GA4")
    try:
        yield engine
    finally:
        engine.dispose()


def _pull(engine: Engine, source_id: str, stream: str, at: datetime, error: str | None = None) -> None:
    queue = JobQueue(engine)
    job = queue.enqueue(JobKind.PULL, source_id, stream, priority=Priority.PULL, now=at)
    assert job is not None
    assert queue.claim(job, at)
    if error is None:
        queue.complete(job, at)
    else:
        queue.fail(job, at, error)


def _nothing_bound() -> str:
    try:
        PullScope().require("ga4_property", "GA4 property")
    except NothingBound as exc:
        return f"stopped: {exc}"
    raise AssertionError("an empty scope binds nothing")


def test_sources_reflect_current_health_not_lifetime(engine: Engine) -> None:
    for n in range(10):
        _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(minutes=n), "HTTP 400")
    _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(hours=1))
    for n in range(12):
        _pull(engine, "ga4-unbound", "events_daily", T0 + timedelta(minutes=n), _nothing_bound())
    check = check_sources(engine)
    assert check.status is Status.OK, check.detail
    assert "lifetime" in check.detail  # the history stays visible as an info count
    assert "failed 12" not in check.detail
    assert "ga4-unbound" in check.detail
    assert "waiting for a binding" in check.detail


def test_sources_warn_on_a_held_stream_and_a_failing_pull(engine: Engine) -> None:
    _pull(engine, "conn-play", "vitals_daily", T0)
    StreamHoldStore(engine).hold(
        "conn-play",
        "releases",
        kind="permission",
        reason="HTTP 403: the caller lacks access",
        basis=current_basis(engine, "conn-play", __version__),
        now=T0,
    )
    check = check_sources(engine)
    assert check.status is Status.WARN
    assert "conn-play/releases: held (permission)" in check.detail
    _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(hours=1), "HTTP 500")
    check = check_sources(engine)
    assert "conn-play/vitals_daily: last pull failed" in check.detail
