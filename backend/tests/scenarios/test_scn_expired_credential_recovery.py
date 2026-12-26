# SPDX-License-Identifier: AGPL-3.0-only

"""scn_expired_credential_recovery (J-09): a rejected credential stops the stream; renewal leaves no gap.

A Meta Ads connection (C-09) is created from its source card, bound to a project and pulled by the real
scheduler through ``credential_guard`` against the fake Graph API. Then Meta stops accepting the system user
token (error 190):

1. the next pull is rejected: a single 401 only retries the job ten minutes later (P15.02, ADR-0047); the
   third rejection within the hour fails it (no attempt used up), the connection's status becomes
   ``auth_error`` and the source card turns red;
2. the connection is held: on the following days no pull of it is queued and the source gets no request;
3. ``mia_overview`` warns that the credential was rejected and the data ends at the last pull, and
   ``sync_status`` names the stream's error, the scope's failed job and its stale ``next_due``;
4. the owner saves a new token (status ``untested``, the hold ends) and the card test passes (``active``);
5. the next tick gap-scans the connection and the scheduled pull re-reads from its last successful day: every
   day from the connection date through the newest published day is covered again, the next daily gap
   scan closes every open gap, and neither tool warns any more.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.base import make_client, pull_window
from mia.connectors.base.http import Request, Response
from mia.connectors.base.jobs import AUTH_ERROR, AuthStrikes, credential_guard, credential_hold
from mia.connectors.meta_ads import MetaAdsConnector
from mia.connectors.meta_ads.fake import FakeMetaApi, docs_credential, docs_sample
from mia.connectors.meta_ads.insights import CAMPAIGN_COUNTRY_DAILY
from mia.lake.coverage import ConnectionLake, LakeCoverage
from mia.lake.writer import LakeWriter
from mia.mcp.reader import Caller, ReadService
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.scheduler import BucketPolicy, Job, JobKind, JobQueue, JobStatus, Scheduler, StreamPlan
from mia.state import SqliteRecordStore
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import Vault
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
OLD_TOKEN = "EAAGoldSystemUserToken1234567890"  # noqa: S105 - fake system user tokens for the fake API
NEW_TOKEN = "EAAGnewSystemUserToken0987654321"  # noqa: S105
CONNECTED = date(2026, 1, 5)
T0 = datetime(2026, 1, 8, 12, 0, tzinfo=UTC)
STREAM = CAMPAIGN_COUNTRY_DAILY.name
META_IOS = "120210000000000111"
UNLIMITED = BucketPolicy(capacity=1000, refill_per_second=1000, max_concurrent=100)
READER = Caller("tok-agent", ("read",), None)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class PullClock:
    """Distinct ``pulled_at`` per lake write, following the scheduler's day."""

    def __init__(self, day: Clock) -> None:
        self._day = day
        self._n = 0

    def __call__(self) -> datetime:
        self._n += 1
        return self._day() + timedelta(microseconds=self._n)


async def no_wait(_: float) -> None:
    return None


def credential(token: str = OLD_TOKEN) -> dict[str, str]:
    return {**docs_credential(), "access_token": token}


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def api() -> FakeMetaApi:
    return FakeMetaApi(accounts=[docs_sample()], token=OLD_TOKEN)


@pytest.fixture
def panel(api: FakeMetaApi) -> Iterator[TestClient]:
    app = create_app()
    meta = MetaAdsConnector(transport=api, sleep=no_wait)
    # P14.08: the shipped Meta card saves no key until Meta has a scheduler entry point; this scenario drives
    # its own pull handler, so its card connector is the one that may be connected
    meta.schedulable = True
    app.state.source_connectors = {"meta_ads": meta}
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


def _card_status(panel: TestClient, connection_id: str) -> str:
    [card] = [c for c in panel.get("/api/sources").json() if c["source"] == "meta_ads"]
    [connection] = [c for c in card["connections"] if c["connection_id"] == connection_id]
    return str(connection["status"])


def _covered_every_day(coverage: LakeCoverage, connection_id: str, newest: date) -> list[date]:
    covered = coverage.covered_days(connection_id, STREAM)
    missing = []
    day = CONNECTED
    while day <= newest:
        if day not in covered:
            missing.append(day)
        day += timedelta(days=1)
    return missing


async def test_scn_expired_credential_recovery(panel: TestClient, api: FakeMetaApi, data_dir: Path) -> None:
    engine = panel.app.state.state_engine  # type: ignore[attr-defined]
    store = ProjectStore(engine)
    store.create_project("MagicWeather", project_id="prj-weather")

    # the source card: a Meta Ads connection with the system user token, tested and bound to the project
    created = panel.post(
        "/api/sources/meta_ads/connections",
        json={"display_name": "Meta Ads", "values": credential()},
        headers=_headers(panel),
    )
    assert created.status_code == 201, created.text
    connection_id = str(created.json()["connection"]["connection_id"])
    tested = panel.post(f"/api/connections/{connection_id}/test", headers=_headers(panel)).json()
    assert (tested["ok"], tested["status"]) == (True, "active")
    store.bind("prj-weather", connection_id, "campaign", META_IOS)
    assert _card_status(panel, connection_id) == "active"

    # the writer side: the scheduler pulls the connection with the credential from the vault
    clock = Clock()
    requests: list[str] = []

    async def counted(request: Request) -> Response:
        requests.append(request.url)
        return await api(request)

    vault = Vault(panel.app.state.master_key.key, SqliteRecordStore(engine))  # type: ignore[attr-defined]
    writer = LakeWriter(data_dir / "lake", clock=PullClock(clock))
    declared = MetaAdsConnector().spec.stream(STREAM)
    coverage = LakeCoverage(data_dir / "lake", {connection_id: ConnectionLake("meta_ads")})

    async def pull(job: Job) -> None:
        credential = json.loads(vault.get(credential_record_id(job.source_id)).reveal())
        connector = MetaAdsConnector(credential, sleep=no_wait)
        client = make_client(connector.egress_domains, counted)
        if job.window_start is not None and job.window_end is not None:
            window: tuple[date, date] | None = (job.window_start, job.window_end)
        else:  # the scheduled pull re-reads from its last successful day (restatement window)
            window = pull_window(
                max(coverage.covered_days(job.source_id, job.stream), default=None),
                restatement_days=declared.restatement_days,
                backfill_depth_days=declared.backfill_depth_days,
                today=clock().date(),
                publication_lag_days=1,
            )
        if window is not None:
            await connector.pull_window_to_lake(client, writer, CAMPAIGN_COUNTRY_DAILY, *window)

    handler = credential_guard(pull, store, AuthStrikes(clock))
    plan = StreamPlan(
        connection_id,
        STREAM,
        every=timedelta(days=1),
        max_window_days=declared.max_window_days,
        expected_from=CONNECTED,
        retention_days=declared.backfill_depth_days,
    )
    queue = JobQueue(engine)
    # the app runs here without its scheduler (tests), so the passed test planned no first sync;
    # this scenario's own scheduler plans it on its clock
    assert queue.next_due(connection_id, STREAM) is None
    scheduler = Scheduler(
        queue,
        {JobKind.PULL: handler, JobKind.GAP_FILL: handler},
        plans=[plan],
        coverage=coverage,
        default_bucket=UNLIMITED,
        clock=clock,
        held=credential_hold(store),
    )
    service = ReadService(lambda: engine, lambda: None, clock=clock)

    # day 1: the scheduled pull and the gap fills of the connection date hold every day so far
    await scheduler.run_once()
    await scheduler.run_once()
    assert _covered_every_day(coverage, connection_id, date(2026, 1, 7)) == []
    assert not queue.jobs(status=JobStatus.FAILED)

    # Meta stops accepting the token (error 190): the first two rejections only retry the pull ten minutes
    # later (P15.02); the third within the hour fails it and the card turns red
    api.token = NEW_TOKEN
    for minutes in (0, 10):
        clock.now = T0 + timedelta(days=1, minutes=minutes)
        await scheduler.run_once()
        assert store.connection_status(connection_id) == "active"
        assert not queue.jobs(status=JobStatus.FAILED)
    clock.now = T0 + timedelta(days=1, minutes=20)
    await scheduler.run_once()
    [failed] = queue.jobs(status=JobStatus.FAILED)
    assert (failed.kind, failed.attempts) == (JobKind.PULL, 1)  # a credential error is not retried
    assert "the system user token was rejected" in (queue.error_of(failed.job_id) or "")
    assert store.connection_status(connection_id) == AUTH_ERROR
    assert _card_status(panel, connection_id) == AUTH_ERROR

    # held: for the next 40 days nothing of the connection is pulled and Meta gets no request
    asked = len(requests)
    for day in range(2, 42):
        clock.now = T0 + timedelta(days=day)
        await scheduler.run_once()
    assert len(requests) == asked
    assert [j.job_id for j in queue.jobs(status=JobStatus.FAILED)] == [failed.job_id]
    pulls = [j.job_id for j in queue.jobs(kind=JobKind.PULL) if j.source_id == connection_id]
    assert pulls[-1] == failed.job_id  # no pull queued since
    missed = _covered_every_day(coverage, connection_id, clock().date() - timedelta(days=1))
    assert missed[0] == date(2026, 1, 8)
    assert len(missed) == 41

    # the agent sees why the data is stale: mia_overview and sync_status
    overview: dict[str, Any] = service.mia_overview(READER)
    [connection] = overview["connections"]
    assert connection["status"] == AUTH_ERROR
    assert any(
        w.startswith(f"connection {connection_id} (meta_ads): status auth_error")
        and "data ends at the last successful pull" in w
        for w in overview["warnings"]
    )
    # P15.07: the stream is stopped by the connection, reported once by its warning, not as a failing pull
    assert f"stream {connection_id}/{STREAM}: last pull failed" not in overview["warnings"]
    assert (overview["stopped_streams"], overview["failing_streams"]) == (1, 0)
    status = service.sync_status(READER, "prj-weather")
    [stream] = [s for s in status["streams"] if s["stream"] == STREAM]
    assert (stream["health"], stream["connection_status"]) == ("stopped", AUTH_ERROR)
    assert "the system user token was rejected" in stream["last_error"]
    assert stream["jobs"]["pull_failed"] == 1
    assert stream["next_due"] < clock().strftime("%Y-%m-%dT%H:%M:%S")  # overdue while held
    assert NEW_TOKEN not in json.dumps([overview, status])
    assert OLD_TOKEN not in json.dumps([overview, status])

    # the owner saves the new token (the hold ends) and the card test passes
    replaced = panel.put(
        f"/api/connections/{connection_id}/credential",
        json={"values": credential(NEW_TOKEN)},
        headers=_headers(panel),
    )
    assert replaced.status_code == 200, replaced.text
    assert store.connection_status(connection_id) == "untested"
    assert NEW_TOKEN not in replaced.text  # U-08
    retested = panel.post(f"/api/connections/{connection_id}/test", headers=_headers(panel)).json()
    assert (retested["ok"], retested["status"]) == (True, "active")
    assert _card_status(panel, connection_id) == "active"

    # the next tick re-pulls the missed window: no day from the connection date onwards is left out
    clock.now = T0 + timedelta(days=42)
    await scheduler.run_once()
    assert len(requests) > asked
    newest = clock().date() - timedelta(days=1)
    assert _covered_every_day(coverage, connection_id, newest) == []

    # the next daily gap scan closes every gap; neither tool warns any more
    clock.now = T0 + timedelta(days=43)
    await scheduler.run_once()
    assert _covered_every_day(coverage, connection_id, clock().date() - timedelta(days=1)) == []
    assert [g for g in queue.gaps(connection_id, STREAM) if g.status.value == "open"] == []
    overview = service.mia_overview(READER)
    assert overview["warnings"] == []
    assert overview["open_gaps"] == 0
    assert overview["failed_jobs"] == 0  # the recovered stream is no longer counted as failing
    status = service.sync_status(READER, "prj-weather")
    [stream] = [s for s in status["streams"] if s["stream"] == STREAM]
    assert stream["last_error"] is None  # cleared by the later successful pull
    assert stream["jobs"]["pull_failed"] == 1  # the job history stays
    assert stream["gaps"].get("open", 0) == 0
    assert stream["jobs"].get("gap_fill_done", 0) >= 1
