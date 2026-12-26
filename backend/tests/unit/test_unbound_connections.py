# SPDX-License-Identifier: AGPL-3.0-only

"""P11.51: connections with nothing bound are not scheduled.

A connector whose pulls read bound parts (``bound_selector``: GA4 properties, RevenueCat projects) is not
planned while nothing of the connection is bound: no scheduled pull, no ``next_due``, no gap scan, and
"Sync now" answers 409. ``SyncInfo.waiting_for`` says ``binding``, and the earlier NothingBound failures
are not failed feeds. After the first binding the next tick plans its streams and queues the history once.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mia.app import create_app
from mia.connectors.base.scope import NothingBound, PullScope
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4 import fake as ga4_fake
from mia.connectors.pulls import BACKFILLED_KEY, ConnectionPulls
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import JobKind, JobQueue, JobStatus, Priority, Scheduler
from mia.state import open_state, state_path
from mia.state.connections import ConnectionStreamStore, StreamSetting, credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.settings import get_setting
from mia.vault import Secret, Vault, load_master_key
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
START = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
PROJECT = "pilot"
CONNECTION = "ga4-dup"
SELECTOR = "ga4_property"


def _nothing_bound() -> str:
    """The error a pull of an unbound GA4 connection stored before P11.51 (``stopped: <reason>``)."""
    try:
        PullScope().require(SELECTOR, "GA4 property")
    except NothingBound as exc:
        return f"stopped: {exc}"
    raise AssertionError("an empty scope binds nothing")


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(CONNECTION, source="ga4", level="account", display_name="GA4 (duplicate)")
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _connection_jobs(engine: Engine, *kinds: JobKind) -> list[Any]:
    return [j for j in JobQueue(engine).jobs() if j.source_id == CONNECTION and j.kind in kinds]


async def _drain(scheduler: Scheduler) -> None:
    tasks = list(scheduler._tasks)
    if tasks:
        await asyncio.gather(*tasks)


async def test_an_unbound_connection_is_not_scheduled_until_a_property_is_bound(
    engine: Engine, data_dir: Path
) -> None:
    clock = _Clock(START)
    key = ga4_fake.docs_key()
    api = ga4_fake.FakeGa4Api(properties=ga4_fake.docs_sample(), public_key=key.public_key())
    shipped = Ga4Connector()
    pulls = ConnectionPulls(
        engine,
        data_dir / "lake",
        lambda _cid: ga4_fake.docs_credential(key),
        lambda: {"ga4": shipped},
        transport=api,
        clock=clock,
    )
    # the pilot's state: a first sync planned by the connection test and a pull queued before P11.51
    queue = JobQueue(engine)
    for declared in shipped.spec.streams:
        queue.set_next_due(CONNECTION, declared.name, START)
    queue.enqueue(JobKind.PULL, CONNECTION, "events_daily", priority=Priority.PULL, now=START)
    scheduler = Scheduler(
        queue, pulls.handlers(), plans=pulls.plans, coverage=pulls, only_handled=True, clock=clock
    )

    # three days of hourly ticks: the gap scan runs every day, nothing of the connection is planned
    for _ in range(72):
        scheduler.enqueue_due()
        scheduler.dispatch()
        await _drain(scheduler)
        clock.now += timedelta(hours=1)
    assert _connection_jobs(engine, JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL) == []
    assert all(queue.next_due(CONNECTION, s.name) is None for s in shipped.spec.streams)
    assert len(JobQueue(engine).jobs(kind=JobKind.GAP_SCAN)) >= 3  # the daily gap scan did run

    # bound: the next tick plans every stream at once and queues the history once
    ProjectStore(engine).bind(PROJECT, CONNECTION, SELECTOR, ga4_fake.DOCS_PROPERTY)
    scheduler.enqueue_due()
    settings = ConnectionStreamStore(engine).settings(CONNECTION)
    on = {s.name for s in shipped.spec.streams if settings.get(s.name, StreamSetting()).enabled}
    pulled = {j.stream for j in _connection_jobs(engine, JobKind.PULL)}
    assert pulled == on
    backfill = _connection_jobs(engine, JobKind.BACKFILL)
    assert backfill
    assert all(j.priority == Priority.BACKFILL for j in backfill)
    clock.now += timedelta(hours=1)
    scheduler.enqueue_due()
    assert len(_connection_jobs(engine, JobKind.BACKFILL)) == len(backfill)  # once


def test_unbinding_every_part_drops_the_queue_and_rebinding_queues_the_history_again(
    engine: Engine, data_dir: Path
) -> None:
    ProjectStore(engine).bind(PROJECT, CONNECTION, SELECTOR, ga4_fake.DOCS_PROPERTY)
    shipped = Ga4Connector()
    pulls = ConnectionPulls(
        engine, data_dir / "lake", lambda _cid: {}, lambda: {"ga4": shipped}, clock=lambda: START
    )
    assert {p.source_id for p in pulls.plans()} == {CONNECTION}
    backfill = len(_connection_jobs(engine, JobKind.BACKFILL))
    assert backfill
    ProjectStore(engine).unbind(PROJECT, CONNECTION, SELECTOR, ga4_fake.DOCS_PROPERTY)
    assert pulls.plans() == []
    assert _connection_jobs(engine, JobKind.BACKFILL) == []  # every chunk would stop with NothingBound
    assert not get_setting(engine, BACKFILLED_KEY + CONNECTION)
    ProjectStore(engine).bind(PROJECT, CONNECTION, SELECTOR, ga4_fake.DOCS_PROPERTY)
    assert {p.source_id for p in pulls.plans()} == {CONNECTION}
    assert len(_connection_jobs(engine, JobKind.BACKFILL)) == backfill


def test_nothing_bound_failures_are_not_failed_feeds(engine: Engine) -> None:
    queue = JobQueue(engine)
    for stream, error in (("events_daily", _nothing_bound()), ("traffic_daily", "stopped: HTTP 403")):
        job = queue.enqueue(JobKind.PULL, CONNECTION, stream, priority=Priority.PULL, now=START)
        assert job is not None
        assert queue.claim(job, START)
        queue.fail(job, START, error)
    assert {j.status for j in queue.jobs()} == {JobStatus.FAILED}
    activity = ConnectionStreamStore(engine).sync_activity()[CONNECTION]
    assert activity.failed_streams == frozenset({"traffic_daily"})


# --- panel API ---------------------------------------------------------------------------------------------


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app()
    app.state.source_connectors = {"ga4": Ga4Connector()}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        engine = c.app.state.state_engine  # type: ignore[attr-defined]
        store = ProjectStore(engine)
        store.create_project("Pilot", project_id=PROJECT)
        store.add_connection(CONNECTION, source="ga4", level="account", display_name="GA4 (duplicate)")
        Vault(c.app.state.master_key.key, SqliteRecordStore(engine)).put(  # type: ignore[attr-defined]
            credential_record_id(CONNECTION), Secret(json.dumps({"service_account_json": "{}"}))
        )
        yield c


def _sync(client: TestClient) -> dict[str, Any]:
    listed = {c["connection_id"]: c for c in client.get("/api/connections").json()}
    detail = client.get(f"/api/connections/{CONNECTION}").json()["connection"]
    assert listed[CONNECTION]["sync"] == detail["sync"]
    sync: dict[str, Any] = detail["sync"]
    return sync


def test_sync_now_on_an_unbound_connection_is_refused_and_queues_nothing(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    queue = JobQueue(engine)
    queue.set_next_due(CONNECTION, "events_daily", START)  # a stale schedule row is not a plan
    job = queue.enqueue(JobKind.PULL, CONNECTION, "events_daily", priority=Priority.PULL, now=START)
    assert job is not None
    assert queue.claim(job, START)
    queue.fail(job, START, _nothing_bound())

    sync = _sync(client)
    assert (sync["waiting_for"], sync["waiting_part"]) == ("binding", "property")
    assert (sync["can_sync_now"], sync["next_run_at"], sync["feeds_failed"]) == (False, None, 0)
    refused = client.post(f"/api/connections/{CONNECTION}/sync", headers=_headers(client))
    assert refused.status_code == 409
    assert "waits for a property to be bound" in refused.json()["detail"]
    assert queue.jobs(status=JobStatus.QUEUED) == []

    # bound: the connection is scheduled again and Sync now queues its pulls
    ProjectStore(engine).bind(PROJECT, CONNECTION, SELECTOR, "123456789")
    sync = _sync(client)
    assert (sync["waiting_for"], sync["waiting_part"], sync["can_sync_now"]) == (None, None, True)
    assert client.post(f"/api/connections/{CONNECTION}/sync", headers=_headers(client)).status_code == 200
    assert {j.stream for j in queue.jobs(status=JobStatus.QUEUED)}
