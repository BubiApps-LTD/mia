# SPDX-License-Identifier: AGPL-3.0-only

"""P11.60: App Store Connect optional roles at pull time (docs/connectors/app-store-connect.md).

- Every role the connection test reports as optional (Finance, Customer Support, App Manager) is an optional
  ``PermissionMissing`` at pull time: the connection stays ``active``, only the failing stream stops (and is
  held by P11.39). The Sales and Reports role stays required.
- Per-app streams (customer reviews, the App Manager snapshots) skip only the app that failed and write the
  others; a snapshot that skipped an app is written ``complete = false`` and never published.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
from sqlalchemy import Engine

from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.app_store_connect.connector import ROLE_APP_MANAGER, ROLE_FINANCE, ROLE_REVIEWS
from mia.connectors.base import PermissionMissing, make_client
from mia.connectors.base.errors import PERMISSION
from mia.connectors.base.jobs import credential_hold
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobStatus, Priority, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
CONNECTION = "conn-asc"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
MAGIC_WEATHER = "1584931234"
POCKET_SKY = "1601234567"
KEY = asc_fake.docs_key()


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.add_connection(CONNECTION, source="app_store_connect", level="account", display_name="ASC")
    store.set_connection_status(CONNECTION, "active")
    for app_id in (MAGIC_WEATHER, POCKET_SKY):  # P14.04: per-app streams read bound apps only
        store.bind(PROJECT, CONNECTION, "store_app", app_id)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


def _api(**fake: Any) -> asc_fake.FakeAppStoreConnectApi:
    team = asc_fake.docs_sample()
    for app in team.apps:  # an app without reviews answers an empty list
        team.reviews.setdefault(app["id"], [])
    return asc_fake.FakeAppStoreConnectApi(team=team, public_key=KEY.public_key(), **fake)


def _pulls(engine: Engine, lake: Path, api: asc_fake.FakeAppStoreConnectApi) -> ConnectionPulls:
    credential = asc_fake.docs_credential(KEY)
    shipped = AppStoreConnectConnector()
    return ConnectionPulls(
        engine,
        lake,
        lambda _: credential,
        lambda: {shipped.spec.id: shipped},
        transport=api,
        clock=lambda: NOW,
    )


def _job(stream: str, window: tuple[date, date] | None = None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, CONNECTION, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def _stopped(pulls: ConnectionPulls, job: Job) -> StopJob:
    with pytest.raises(StopJob) as caught:
        await pulls.handlers()[JobKind.PULL](job)
    return caught.value


def _status(engine: Engine) -> str | None:
    return ProjectStore(engine).connection_status(CONNECTION)


@pytest.mark.parametrize(
    ("job", "forbidden", "role"),
    [
        (_job("finance_monthly", (date(2025, 12, 1), date(2025, 12, 31))), "financeReports", ROLE_FINANCE),
        (_job("customer_reviews"), "customerReviews", ROLE_REVIEWS),
        (_job("price_schedules"), "inAppPurchasesV2", ROLE_APP_MANAGER),
        (_job("builds"), "builds", ROLE_APP_MANAGER),
        (_job("custom_product_pages"), "appCustomProductPages", ROLE_APP_MANAGER),
        (_job("product_page_experiments"), "appStoreVersionExperimentsV2", ROLE_APP_MANAGER),
    ],
)
async def test_an_optional_role_missing_at_pull_time_leaves_the_connection_active(
    engine: Engine, data_dir: Path, job: Job, forbidden: str, role: str
) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, _api(forbidden=frozenset({forbidden})))
    stop = await _stopped(pulls, job)
    assert stop.kind == PERMISSION
    assert role in str(stop)
    assert _status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(CONNECTION)
    assert not [r for r in LakeIndex.read(lake).pulls if r.stream == job.stream]  # every app failed
    # only the stream is held (P11.39); the other streams keep being planned and pulled
    pulls.on_stopped(job, stop.kind or "", str(stop))
    planned = {p.stream for p in pulls.plans()}
    assert job.stream not in planned
    assert "sales_summary_daily" in planned
    await pulls.handlers()[JobKind.PULL](_job("sales_summary_daily", (date(2026, 1, 5), date(2026, 1, 5))))
    assert any(r.stream == "sales_summary_daily" for r in LakeIndex.read(lake).pulls)


async def test_the_sales_role_stays_required(engine: Engine, data_dir: Path) -> None:
    pulls = _pulls(engine, data_dir / "lake", _api(forbidden=frozenset({"salesReports"})))
    stop = await _stopped(pulls, _job("sales_summary_daily", (date(2026, 1, 5), date(2026, 1, 5))))
    assert stop.kind == PERMISSION
    assert _status(engine) == "auth_error"


async def test_one_apps_403_on_reviews_writes_the_other_apps_reviews(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, _api(forbidden_for={POCKET_SKY: frozenset({"customerReviews"})}))
    stop = await _stopped(pulls, _job("customer_reviews"))
    assert stop.kind == PERMISSION
    assert f"1 of 2 app(s) skipped ({POCKET_SKY})" in str(stop)
    assert ROLE_REVIEWS in str(stop)
    [record] = [r for r in LakeIndex.read(lake).pulls if r.stream == "customer_reviews"]
    assert record.complete
    assert record.rows == 3  # MagicWeather's reviews
    assert _status(engine) == "active"


async def test_one_apps_403_on_an_app_manager_read_writes_the_other_apps_snapshot(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, _api(forbidden_for={POCKET_SKY: frozenset({"builds"})}))
    stop = await _stopped(pulls, _job("builds"))
    assert stop.kind == PERMISSION
    assert f"1 of 2 app(s) skipped ({POCKET_SKY})" in str(stop)
    assert ROLE_APP_MANAGER in str(stop)
    # the other app's builds are written; the snapshot misses an app, so it is never published (V-02)
    [record] = [r for r in LakeIndex.read(lake).pulls if r.stream == "builds"]
    assert not record.complete
    rows = pq.read_table(lake / record.files[0].path).to_pylist()
    assert {r["app_id"] for r in rows} == {MAGIC_WEATHER}
    assert _status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(CONNECTION)


async def test_every_app_failing_writes_no_snapshot(tmp_path: Path) -> None:
    api = _api(forbidden=frozenset({"inAppPurchasesV2"}))
    connector = AppStoreConnectConnector(asc_fake.docs_credential(KEY), transport=api, now=lambda: NOW)
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_price_schedules_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW)
        )
    assert caught.value.optional
    assert caught.value.permission == ROLE_APP_MANAGER
    assert "2 of 2 app(s) skipped" in str(caught.value)
    assert not LakeIndex.read(tmp_path).pulls


async def _scheduled(pulls: ConnectionPulls, job: Job) -> StopJob | None:
    """One run as the scheduler does it: a stop reaches the ``stopped`` hook (which may hold the stream)."""
    try:
        await pulls.handlers()[JobKind.PULL](job)
    except StopJob as stop:
        pulls.on_stopped(job, stop.kind or "", str(stop))
        return stop
    return None


async def test_one_unreadable_bound_app_never_holds_the_other_apps_analytics(
    engine: Engine, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """P14 review r2: a bound app whose analytics are permanently unreadable (moved off the team, a role it
    lacks) is named, but the stream is not held, so the healthy bound app is read again on the next night."""
    stream = "analytics_downloads_daily"
    api = _api(forbidden_for={POCKET_SKY: frozenset({"analyticsReportRequests"})})
    pulls = _pulls(engine, data_dir / "lake", api)
    for night in (1, 2):
        api.seen.clear()
        assert stream in {p.stream for p in pulls.plans()}, f"night {night}: the stream is planned"
        caplog.clear()
        assert await _scheduled(pulls, _job(stream)) is None, f"night {night}: the job ends normally"
        assert any(f"/apps/{MAGIC_WEATHER}" in url for url in api.seen), f"night {night}: healthy app read"
        warned = [r for r in caplog.records if getattr(r, "skipped_apps", None)]
        assert warned, f"night {night}: the unreadable app is named"
        assert warned[0].__dict__["skipped_apps"] == (POCKET_SKY,)
        assert f"1 of 2 app(s) skipped ({POCKET_SKY})" in warned[0].getMessage()
    assert _status(engine) == "active"


async def test_every_bound_app_unreadable_still_holds_the_analytics_stream(
    engine: Engine, data_dir: Path
) -> None:
    """With no bound app readable, the error itself stops the stream (a key-wide role or credential
    problem) and holds it, as before."""
    stream = "analytics_downloads_daily"
    api = _api(forbidden=frozenset({"analyticsReportRequests"}))
    pulls = _pulls(engine, data_dir / "lake", api)
    stop = await _scheduled(pulls, _job(stream))
    assert stop is not None
    assert stop.kind == PERMISSION
    assert stream not in {p.stream for p in pulls.plans()}
