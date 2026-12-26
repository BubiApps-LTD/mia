# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance tests for P11.44: Sync now really syncs.

``mia.scheduler.manual.request_pulls`` holds Sync now's guards and enqueue: a pull already queued for later
(a scheduled pull held to a future ``not_before``) is promoted to a manual pull that may start now, except a
source rate-limit wait, which it keeps and reports; a running pull is reported with its job id; refusals keep
the panel's reasons. The panel route goes through it, a Sync now job starts while backfill of its own source
runs (P11.36's reserve), and "Retry failed parts" queues exactly the failed history windows of one feed.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from mia.app import create_app
from mia.connectors.base.spec import CONNECTOR_DISPATCH, ConnectorSpec, load_spec
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, RetryLater, Scheduler
from mia.scheduler.manual import SyncRefused, request_pulls
from mia.scheduler.model import RATE_LIMITED, from_text
from mia.state import SqliteRecordStore, open_state
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.holds import StreamHoldStore
from mia.state.projects import ProjectStore
from mia.state.schema import jobs
from mia.vault import MasterKey, Secret, Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "example" / "connector.yaml"
NOW = datetime(2026, 11, 27, 0, 30, tzinfo=UTC)
CONN = "conn-asc"


@pytest.fixture
def spec() -> ConnectorSpec:
    return load_spec(EXAMPLE)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = open_state(tmp_path / "state.sqlite")
    yield eng
    eng.dispose()


@pytest.fixture
def vault(engine: Engine) -> Vault:
    return Vault(MasterKey.generate(), SqliteRecordStore(engine))


def _connection(engine: Engine, vault: Vault, *, credential: bool = True) -> None:
    ProjectStore(engine).add_connection(CONN, source="example_ads", level="account", display_name="Example")
    if credential:
        vault.put(credential_record_id(CONN), Secret('{"token": "t"}'))


def _row(engine: Engine, job_id: int) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(jobs).where(jobs.c.job_id == job_id)).one()


def _pull_rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(jobs).where(jobs.c.kind == JobKind.PULL.value)).all())


# --- promotion -----------------------------------------------------------------------------------------


def test_sync_now_promotes_a_scheduled_pull_held_19_hours_to_a_manual_pull_ready_now(
    engine: Engine, vault: Vault, spec: ConnectorSpec
) -> None:
    _connection(engine, vault)
    queue = JobQueue(engine)
    held = queue.enqueue(
        JobKind.PULL, CONN, "campaigns", priority=Priority.PULL, now=NOW, not_before=NOW + timedelta(hours=19)
    )
    assert held is not None

    result = request_pulls(engine, vault, {spec.id: spec}, CONN, ["campaigns"], NOW)

    assert [(r.stream, r.job_id, r.state, r.waiting_for) for r in result] == [
        ("campaigns", held, "promoted", None)
    ]
    rows = [r for r in _pull_rows(engine) if r.stream == "campaigns"]
    assert len(rows) == 1  # exactly one job: promoted, never duplicated
    assert (rows[0].priority, from_text(rows[0].not_before)) == (Priority.MANUAL, NOW)
    assert [j.job_id for j in queue.ready(NOW)] == [held]  # ready now
    # asked again: the job is already a manual pull that may start now; nothing changes
    again = request_pulls(engine, vault, {spec.id: spec}, CONN, ["campaigns"], NOW)
    assert [(r.job_id, r.state) for r in again] == [(held, "already_queued")]
    assert len(_pull_rows(engine)) == 1


def test_every_stream_that_is_on_gets_a_new_manual_pull(
    engine: Engine, vault: Vault, spec: ConnectorSpec
) -> None:
    _connection(engine, vault)
    result = request_pulls(engine, vault, {spec.id: spec}, CONN, None, NOW)
    assert sorted((r.stream, r.state) for r in result) == [
        ("campaigns", "queued"),
        ("insights_daily_country", "queued"),
    ]
    assert {(r.job_id, r.priority) for r in _pull_rows(engine)} == {
        (r.job_id, Priority.MANUAL) for r in result
    }


def test_a_rate_limit_wait_is_kept_and_reported(engine: Engine, vault: Vault, spec: ConnectorSpec) -> None:
    _connection(engine, vault)
    queue = JobQueue(engine)
    job_id = queue.enqueue(JobKind.PULL, CONN, "campaigns", priority=Priority.PULL, now=NOW)
    assert job_id is not None
    assert queue.claim(job_id, NOW)
    until = NOW + timedelta(minutes=20)
    queue.retry(job_id, until, "retry later: 429", count_attempt=False, error_kind=RATE_LIMITED)

    [result] = request_pulls(engine, vault, {spec.id: spec}, CONN, ["campaigns"], NOW)

    assert (result.job_id, result.state) == (job_id, "promoted")
    assert result.waiting_for == "rate limit until 2026-11-27T00:50:00Z"
    row = _row(engine, job_id)
    assert (row.priority, from_text(row.not_before)) == (Priority.MANUAL, until)  # the wait is kept


async def test_a_source_rate_limit_marks_the_queued_job_and_a_not_published_wait_does_not(
    engine: Engine,
) -> None:
    queue = JobQueue(engine)
    limited = queue.enqueue(JobKind.PULL, CONN, "campaigns", priority=Priority.PULL, now=NOW)
    later = queue.enqueue(JobKind.PULL, CONN, "insights_daily_country", priority=Priority.PULL, now=NOW)

    async def handler(job: Job) -> None:
        raise RetryLater(timedelta(minutes=5), "429", penalize_source=job.stream == "campaigns")

    sched = Scheduler(queue, {JobKind.PULL: handler}, clock=lambda: NOW, default_bucket=CONNECTOR_DISPATCH)
    await sched.run_once()
    assert limited is not None
    assert later is not None
    assert queue.error_kind_of(limited) == RATE_LIMITED
    assert queue.error_kind_of(later) is None  # NotPublished: Sync now may start it at once


# --- running pulls and refusals -------------------------------------------------------------------------


def test_a_running_pull_is_already_running_with_its_job_id(
    engine: Engine, vault: Vault, spec: ConnectorSpec
) -> None:
    _connection(engine, vault)
    queue = JobQueue(engine)
    running = queue.enqueue(JobKind.PULL, CONN, "campaigns", priority=Priority.PULL, now=NOW)
    assert running is not None
    assert queue.claim(running, NOW)

    result = request_pulls(engine, vault, {spec.id: spec}, CONN, None, NOW)

    by_stream = {r.stream: r for r in result}
    assert (by_stream["campaigns"].job_id, by_stream["campaigns"].state) == (running, "already_running")
    assert by_stream["insights_daily_country"].state == "queued"
    assert _row(engine, running).status == JobStatus.RUNNING.value
    assert len(_pull_rows(engine)) == 2


def test_refusals_keep_the_panels_reasons(engine: Engine, vault: Vault, spec: ConnectorSpec) -> None:
    specs = {spec.id: spec}
    _connection(engine, vault, credential=False)
    with pytest.raises(SyncRefused, match="save a credential first"):
        request_pulls(engine, vault, specs, CONN, None, NOW)
    vault.put(credential_record_id(CONN), Secret('{"token": "t"}'))
    with pytest.raises(SyncRefused, match="can't sync example_ads yet"):
        request_pulls(engine, vault, {}, CONN, None, NOW)
    store = ConnectionStreamStore(engine)
    for s in spec.streams:
        store.set_stream(CONN, s.name, min_every=s.schedule.every, enabled=False)
    with pytest.raises(SyncRefused, match="every data feed is off"):
        request_pulls(engine, vault, specs, CONN, None, NOW)
    store.set_stream(CONN, "campaigns", min_every=spec.streams[0].schedule.every, enabled=True)
    ProjectStore(engine).set_connection_status(CONN, "auth_error")
    with pytest.raises(SyncRefused, match="renew it first"):
        request_pulls(engine, vault, specs, CONN, None, NOW)
    ProjectStore(engine).set_connection_status(CONN, "active")
    # a named feed that is off or does not exist is refused on its own; the others are queued
    result = request_pulls(engine, vault, specs, CONN, ["campaigns", "insights_daily_country", "nope"], NOW)
    assert [(r.stream, r.state) for r in result] == [
        ("campaigns", "queued"),
        ("insights_daily_country", "refused"),
        ("nope", "refused"),
    ]
    assert result[1].reason == "the data feed is off; switch it on first"
    assert len(_pull_rows(engine)) == 1
    assert _pull_rows(engine)[0].stream == "campaigns"


def test_a_named_feed_ends_only_its_own_hold(engine: Engine, vault: Vault, spec: ConnectorSpec) -> None:
    _connection(engine, vault)
    holds = StreamHoldStore(engine)
    for stream in ("campaigns", "insights_daily_country"):
        holds.hold(
            CONN, stream, kind="permission", reason="missing role", basis={"credential": None}, now=NOW
        )
    request_pulls(engine, vault, {spec.id: spec}, CONN, ["campaigns"], NOW)
    assert set(holds.holds(CONN)) == {(CONN, "insights_daily_country")}


# --- the panel route --------------------------------------------------------------------------------------


@pytest.fixture
def client(spec: ConnectorSpec) -> Iterator[TestClient]:
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        ProjectStore(c.app.state.state_engine).add_connection(  # type: ignore[attr-defined]
            CONN, source="example_ads", level="account", display_name="Example"
        )
        yield c


def _post(client: TestClient, path: str) -> Any:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return client.post(path, headers={CSRF_HEADER: csrf_token(token)})


def test_panel_sync_now_passes_through_the_helper_and_promotes(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    refused = _post(client, f"/api/connections/{CONN}/sync")
    assert (refused.status_code, refused.json()["detail"]) == (409, "save a credential first")
    vault = Vault(client.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
    vault.put(credential_record_id(CONN), Secret('{"token": "t"}'))
    queue = JobQueue(engine)
    now = datetime.now(UTC)
    held = queue.enqueue(
        JobKind.PULL, CONN, "campaigns", priority=Priority.PULL, now=now, not_before=now + timedelta(hours=19)
    )

    response = _post(client, f"/api/connections/{CONN}/sync")

    assert response.status_code == 200
    rows = {r.stream: r for r in _pull_rows(engine)}
    assert set(rows) == {"campaigns", "insights_daily_country"}
    assert rows["campaigns"].job_id == held
    assert rows["campaigns"].priority == Priority.MANUAL
    assert from_text(rows["campaigns"].not_before) <= datetime.now(UTC)


# --- dispatch while backfill runs ---------------------------------------------------------------------


class _Gate:
    def __init__(self) -> None:
        self.started: list[Job] = []
        self.open = asyncio.Event()

    async def __call__(self, job: Job) -> None:
        self.started.append(job)
        await self.open.wait()


async def test_a_sync_now_job_starts_while_two_backfill_jobs_of_its_source_run(
    engine: Engine, vault: Vault, spec: ConnectorSpec
) -> None:
    _connection(engine, vault)
    queue = JobQueue(engine)
    newest = date(2026, 11, 26)
    for i in range(30):
        day = newest - timedelta(days=i)
        queue.enqueue(
            JobKind.BACKFILL,
            CONN,
            "insights_daily_country",
            priority=Priority.BACKFILL,
            now=NOW,
            window=(day, day),
        )
    gate = _Gate()
    handlers = {k: gate for k in (JobKind.PULL, JobKind.BACKFILL)}
    sched = Scheduler(queue, handlers, clock=lambda: NOW, default_bucket=CONNECTOR_DISPATCH)
    sched.dispatch()
    await asyncio.sleep(0)
    assert [j.kind for j in gate.started] == [JobKind.BACKFILL, JobKind.BACKFILL]

    [result] = request_pulls(engine, vault, {spec.id: spec}, CONN, ["campaigns"], NOW)

    assert sched.dispatch() == 1
    await asyncio.sleep(0)
    assert (gate.started[-1].job_id, gate.started[-1].priority) == (result.job_id, Priority.MANUAL)
    gate.open.set()
    while sched._tasks:
        await asyncio.gather(*list(sched._tasks))


# --- retry failed history parts ---------------------------------------------------------------------------


def test_retry_failed_parts_requeues_exactly_the_failed_windows_of_one_stream(client: TestClient) -> None:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    queue = JobQueue(engine)
    days = [date(2026, 11, d) for d in range(1, 7)]
    ids: dict[tuple[str, date], int] = {}
    for stream in ("campaigns", "insights_daily_country"):
        for day in days:
            job_id = queue.enqueue(
                JobKind.BACKFILL, CONN, stream, priority=Priority.BACKFILL, now=NOW, window=(day, day)
            )
            assert job_id is not None
            assert queue.claim(job_id, NOW)
            ids[(stream, day)] = job_id
    failed = {days[1], days[4]}
    for (_stream, day), job_id in ids.items():
        if day in failed:
            queue.fail(job_id, NOW, "boom")
        else:
            queue.complete(job_id, NOW)
    assert _post(client, f"/api/connections/{CONN}/streams/nope/retry-history").status_code == 404

    response = _post(client, f"/api/connections/{CONN}/streams/campaigns/retry-history")

    assert response.status_code == 200
    history = response.json()["connection"]["sync"]["history"]["streams"]
    assert (history["campaigns"]["failed"], history["campaigns"]["pending"]) == (0, 2)
    assert history["insights_daily_country"]["failed"] == 2  # the other feed is left alone
    queued = queue.jobs(status=JobStatus.QUEUED)
    assert sorted(j.job_id for j in queued) == sorted(ids[("campaigns", d)] for d in failed)
    assert all((j.kind, j.priority, j.attempts) == (JobKind.BACKFILL, Priority.BACKFILL, 0) for j in queued)
    # nothing left to retry for that feed
    again = _post(client, f"/api/connections/{CONN}/streams/campaigns/retry-history")
    assert again.status_code == 409
