# SPDX-License-Identifier: AGPL-3.0-only

"""P11.61: ``sync_status`` and the overviews do not count a NothingBound pull as a failed feed.

A GA4 connection with no property bound stopped its earlier pulls with "no GA4 property of this connection
is bound to a project yet" and is now unscheduled while it waits for a binding (P11.51). The panel shows such
a stream as waiting; the MCP read tools must say the same (U-03 honest freshness): no ``failed`` health, no
``last_error``, no "last pull failed" warning and no ``failed_jobs`` in ``mia_overview``, and
``will_not_sync`` names the binding wait. Any other failure of the same connection still fails its stream.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Engine

from mia.connectors.base.scope import NothingBound, PullScope
from mia.connectors.ga4 import Ga4Connector
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state
from mia.state.projects import ProjectStore

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
PROJECT = "prj-a"
CONNECTION = "conn-ga4"
CALLER = Caller("tok_a", ("read",), (PROJECT,))
PORTFOLIO = Caller("tok_all", ("read",), None)


class _EmptyWorker:
    def query(self, sql: str, **_: Any) -> Any:
        class _R:
            columns: tuple[str, ...] = ()
            rows: tuple[tuple[Any, ...], ...] = ()

        return _R()


def _nothing_bound() -> str:
    try:
        PullScope().require("ga4_property", "GA4 property")
    except NothingBound as exc:
        return f"stopped: {exc}"
    raise AssertionError("an empty scope binds nothing")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id=PROJECT)
    projects.add_connection(
        CONNECTION, source="ga4", level="project", display_name="GA4", owner_project_id=PROJECT
    )
    try:
        yield engine
    finally:
        engine.dispose()


def _fail(engine: Engine, stream: str, error: str) -> None:
    queue = JobQueue(engine)
    job = queue.enqueue(JobKind.PULL, CONNECTION, stream, priority=Priority.PULL, now=T0)
    assert job is not None
    assert queue.claim(job, T0)
    queue.fail(job, T0, error)


def _reader(engine: Engine) -> ReadService:
    worker = cast("Worker", _EmptyWorker())
    reader = ReadService(lambda: engine, lambda: worker, clock=lambda: T0)
    reader.configure_sources(lambda: {}, lambda: {"ga4": Ga4Connector()})
    return reader


def test_an_old_nothing_bound_failure_is_a_binding_wait_not_a_failed_feed(engine: Engine) -> None:
    _fail(engine, "events_daily", _nothing_bound())
    reader = _reader(engine)

    streams = {s["stream"]: s for s in reader.sync_status(CALLER, PROJECT)["streams"]}
    waiting = streams["events_daily"]
    assert waiting["health"] == "never_synced"
    assert (waiting["last_error"], waiting["error_kind"]) == (None, None)
    assert waiting["will_not_sync"] == "MIA waits for a property to be bound; assign one to a project first"

    assert reader.mia_overview(PORTFOLIO)["failed_jobs"] == 0
    for overview in (reader.project_overview(CALLER, PROJECT), reader.mia_overview(PORTFOLIO)):
        assert not [w for w in overview["warnings"] if "last pull failed" in w]


def test_another_failure_of_the_same_connection_still_fails_its_stream(engine: Engine) -> None:
    _fail(engine, "events_daily", _nothing_bound())
    _fail(engine, "traffic_daily", "stopped: HTTP 403")
    reader = _reader(engine)

    streams = {s["stream"]: s for s in reader.sync_status(CALLER, PROJECT)["streams"]}
    assert streams["events_daily"]["health"] == "never_synced"
    assert streams["traffic_daily"]["health"] == "failed"
    assert streams["traffic_daily"]["last_error"] == "stopped: HTTP 403"
    assert reader.mia_overview(PORTFOLIO)["failed_jobs"] == 1
    for overview in (reader.project_overview(CALLER, PROJECT), reader.mia_overview(PORTFOLIO)):
        assert [w for w in overview["warnings"] if "last pull failed" in w] == [
            f"stream {CONNECTION}/traffic_daily: last pull failed"
        ]
