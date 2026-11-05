# SPDX-License-Identifier: AGPL-3.0-only

"""P11.14: the pilot connectors pull through the app's scheduler.

RevenueCat, App Store Connect, Google Play, GA4 and Google Ads each have ``pull_stream_to_lake``: the app's
pull handler (``ConnectionPulls``) runs every declared stream of a saved connection against the connector's
fake API, with the parts bound to the connection (RevenueCat project, GA4 property) in its ``PullScope``. A
newly planned connection gets its history backfill queued once, newest chunk first, and the app's scheduler
gap-scans each connection's own days (its own lake accounts only, U-09).
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.base.scope import NothingBound, PullScope
from mia.connectors.base.spec import Cursor
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.ga4 import fake as ga4_fake
from mia.connectors.ga4.custom import agent_account, parse_definition
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_ads import fake as ads_fake
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.pulls import ConnectionPulls
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from mia.lake.manifest import LakeIndex
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, Scheduler, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.ga4 import SavedReportStore
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
PROJECT = "pilot"
RC_PROJECT = "proj1ab2c3d4"
RC_CREDENTIAL = {"secret_key": "sk_fixture_not_a_real_key"}


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    yield opened
    opened.dispose()


def _connect(
    engine: Engine,
    master_key_file: Path,
    connection_id: str,
    source: str,
    bindings: tuple[tuple[str, str], ...] = (),
    *,
    level: str = "account",
) -> None:
    store = ProjectStore(engine)
    owner = PROJECT if level == "project" else None
    store.add_connection(
        connection_id, source=source, level=level, display_name=source, owner_project_id=owner
    )
    Vault(load_master_key(master_key_file).key, _records(engine)).put(
        credential_record_id(connection_id), Secret("{}")
    )
    for selector_type, value in bindings:
        store.bind(PROJECT, connection_id, selector_type, value)


def _records(engine: Engine) -> SqliteRecordStore:
    return SqliteRecordStore(engine)


def _pulls(
    engine: Engine, lake: Path, shipped: Any, credential: dict[str, str], transport: Any, now: datetime = NOW
) -> ConnectionPulls:
    def decrypt(connection_id: str) -> dict[str, str]:
        if _records(engine).load(credential_record_id(connection_id)) is None:
            raise LookupError(connection_id)
        return credential

    return ConnectionPulls(
        engine,
        lake,
        decrypt,
        lambda: {shipped.spec.id: shipped},
        lambda _engine: None,
        transport=transport,
        clock=lambda: now,
    )


def _job(connection_id: str, stream: str, window: tuple[date, date] | None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, connection_id, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def _pull_every_stream(pulls: ConnectionPulls, shipped: Any, connection_id: str) -> None:
    for declared in shipped.spec.streams:
        dated = declared.cursor is Cursor.DATE_WINDOW
        await pulls.handlers()[JobKind.PULL](_job(connection_id, declared.name, WINDOW if dated else None))


def _pulled(lake: Path, source: str) -> dict[str, set[str]]:
    """Stream → lake accounts of every pull of ``source``."""
    out: dict[str, set[str]] = {}
    for record in LakeIndex.read(lake).pulls:
        if record.source == source:
            out.setdefault(record.stream, set()).add(record.account_id)
    return out


# --- every pilot connector pulls each declared stream with its fake API ----------------------------------


async def test_revenuecat_pulls_its_bound_project(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-rc", "revenuecat", (("rc_project", RC_PROJECT),), level="project")
    lake = data_dir / "lake"
    shipped = RevenueCatConnector()
    pulls = _pulls(engine, lake, shipped, RC_CREDENTIAL, FakeRevenueCatApi())
    await _pull_every_stream(pulls, shipped, "conn-rc")
    pulled = _pulled(lake, "revenuecat")
    # the customers scan wrote all five scan streams once; charts and offerings read the bound project
    assert set(pulled) == {
        "customers", "subscriptions", "purchases", "customer_attributes", "products", "charts", "offerings",
    }  # fmt: skip
    assert set().union(*pulled.values()) == {RC_PROJECT}
    assert sum(1 for r in LakeIndex.read(lake).pulls if r.stream == "subscriptions") == 1
    charts = [r for r in LakeIndex.read(lake).pulls if r.stream == "charts"]
    assert [(r.window_start, r.window_end) for r in charts] == [WINDOW]


async def test_a_pull_that_needs_a_bound_part_stops_with_the_reason(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-rc", "revenuecat", level="project")
    shipped = RevenueCatConnector()
    pulls = _pulls(engine, data_dir / "lake", shipped, RC_CREDENTIAL, FakeRevenueCatApi())
    with pytest.raises(StopJob, match="no RevenueCat project of this connection is bound"):
        await pulls.handlers()[JobKind.PULL](_job("conn-rc", "offerings", None))
    assert ProjectStore(engine).connection_status("conn-rc") == "active"  # not a credential problem
    with pytest.raises(NothingBound):
        PullScope().require("ga4_property", "GA4 property")


async def test_app_store_connect_pulls_every_stream_of_the_team(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-asc", "app_store_connect")
    lake = data_dir / "lake"
    key = asc_fake.docs_key()
    team = asc_fake.docs_sample()
    for app in team.apps:  # an app without reviews answers an empty list (the fake knows only some)
        team.reviews.setdefault(app["id"], [])
    api = asc_fake.FakeAppStoreConnectApi(team=team, public_key=key.public_key())
    shipped = AppStoreConnectConnector()
    pulls = _pulls(engine, lake, shipped, asc_fake.docs_credential(key), api)
    await _pull_every_stream(pulls, shipped, "conn-asc")
    pulled = _pulled(lake, "app_store_connect")
    assert set(pulled) >= {s.name for s in shipped.spec.streams if s.name != "finance_monthly"}
    assert set().union(*pulled.values()) == {asc_fake.DOCS_VENDOR}
    sales = [r for r in LakeIndex.read(lake).pulls if r.stream == "sales_summary_daily"]
    assert sorted((r.window_start, r.window_end) for r in sales) == [
        (date(2026, 1, d), date(2026, 1, d)) for d in (5, 6, 7)
    ]


async def test_google_play_pulls_every_stream_of_the_developer_account(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-play", "google_play")
    lake = data_dir / "lake"
    key = play_fake.docs_key()
    api = play_fake.FakeGooglePlayApi(developer=play_fake.docs_sample(), public_key=key.public_key())
    shipped = GooglePlayConnector()
    pulls = _pulls(engine, lake, shipped, play_fake.docs_credential(key), api)
    await _pull_every_stream(pulls, shipped, "conn-play")
    pulled = _pulled(lake, "google_play")
    assert {"vitals_daily", "voided_purchases", "reviews", "base_plan_prices", "releases"} <= set(pulled)
    assert {"stats_installs", "stats_crashes"} <= set(pulled)  # bucket families of the documented sample
    assert set().union(*pulled.values()) == {play_fake.DOCS_ACCOUNT}

    # a second bucket pull downloads nothing new: the lake holds every listed generation (V-08)
    before = len(LakeIndex.read(lake).pulls)
    await pulls.handlers()[JobKind.PULL](_job("conn-play", "stats_installs", None))
    assert len(LakeIndex.read(lake).pulls) == before


async def test_ga4_pulls_its_bound_properties_and_the_scheduled_definitions(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-ga4", "ga4", (("ga4_property", ga4_fake.DOCS_PROPERTY),))
    lake = data_dir / "lake"
    key = ga4_fake.docs_key()
    api = ga4_fake.FakeGa4Api(properties=ga4_fake.docs_sample(), public_key=key.public_key())
    shipped = Ga4Connector()
    report = parse_definition(
        {"kind": "report", "dimensions": ["date", "eventName"], "metrics": ["eventCount"], "last_days": 7},
        today=NOW.date(),
    )
    SavedReportStore(engine).save(
        PROJECT,
        ga4_fake.DOCS_PROPERTY,
        report.report_def_id,
        kind="report",
        title="Daily events",
        definition_json=report.to_json(),
        scheduled=True,
        created_by=None,
    )
    pulls = _pulls(engine, lake, shipped, ga4_fake.docs_credential(key), api)
    await _pull_every_stream(pulls, shipped, "conn-ga4")
    pulled = _pulled(lake, "ga4")
    assert set(pulled) == {s.name for s in shipped.spec.streams}
    assert pulled["events_daily"] == {ga4_fake.DOCS_PROPERTY}  # only the bound property is read
    assert pulled["agent_reports"] == {agent_account(ga4_fake.DOCS_PROPERTY, report.report_def_id)}


async def test_google_ads_pulls_every_stream_of_the_credentials_account(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-ads", "google_ads")
    lake = data_dir / "lake"
    api = ads_fake.FakeGoogleAdsApi(accounts=[ads_fake.docs_sample()])
    shipped = GoogleAdsConnector()
    pulls = _pulls(engine, lake, shipped, ads_fake.docs_credential(), api)
    await _pull_every_stream(pulls, shipped, "conn-ads")
    pulled = _pulled(lake, "google_ads")
    assert set(pulled) == {s.name for s in shipped.spec.streams}
    assert set().union(*pulled.values()) == {ads_fake.DOCS_CUSTOMER}


# --- backfill and gap scan in the app --------------------------------------------------------------------


def test_a_newly_planned_connection_queues_its_backfill_once_newest_first(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-ads", "google_ads")
    shipped = GoogleAdsConnector()
    pulls = _pulls(engine, data_dir / "lake", shipped, ads_fake.docs_credential(), None)
    pulls.plans()
    pulls.plans()  # a later tick queues nothing new
    queue = JobQueue(engine)
    backfill = [j for j in queue.jobs(kind=JobKind.BACKFILL) if j.stream == "campaign_country_daily"]
    declared = shipped.spec.stream("campaign_country_daily")
    newest = NOW.date() - timedelta(days=declared.schedule.publication_lag_days)
    oldest = NOW.date() - timedelta(days=declared.backfill_depth_days)
    assert backfill[0].window_end == newest  # the newest chunk is the first one queued
    assert min(j.window_start for j in backfill if j.window_start) == oldest
    assert all(j.priority == Priority.BACKFILL for j in backfill)
    assert len(backfill) == len({(j.window_start, j.window_end) for j in backfill})
    dispatched = queue.ready(NOW, kinds=[JobKind.BACKFILL])
    assert dispatched[0].window_end == newest  # dispatch order: newest window first
    # snapshot streams get no backfill; a fresh ConnectionPulls (an app restart) does not queue it again
    assert {j.stream for j in queue.jobs(kind=JobKind.BACKFILL)} == {
        s.name for s in shipped.spec.streams if s.cursor is Cursor.DATE_WINDOW and s.backfill_depth_days
    }
    count = len(queue.jobs(kind=JobKind.BACKFILL))
    _pulls(engine, data_dir / "lake", shipped, ads_fake.docs_credential(), None).plans()
    assert len(queue.jobs(kind=JobKind.BACKFILL)) == count


async def test_the_gap_scan_reads_only_the_connections_own_days(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-ads", "google_ads")
    lake = data_dir / "lake"
    api = ads_fake.FakeGoogleAdsApi(accounts=[ads_fake.docs_sample()])
    shipped = GoogleAdsConnector()
    pulls = _pulls(engine, lake, shipped, ads_fake.docs_credential(), api)
    stream = "campaign_country_daily"
    await pulls.handlers()[JobKind.PULL](_job("conn-ads", stream, WINDOW))
    covered = {date(2026, 1, d) for d in (5, 6, 7)}
    assert pulls.covered_days("conn-ads", stream) == covered
    assert pulls.covered_days("conn-ads", "campaigns") == set()  # snapshots are not gap-scanned
    assert pulls.covered_days("conn-missing", stream) == set()

    # another account's pull of the same source is not this connection's coverage (U-09)
    other = GoogleAdsConnector(ads_fake.docs_credential("9998887776"))
    assert other.lake_accounts(PullScope()) == ("9998887776",)
    _connect(engine, master_key_file, "conn-ads-2", "google_ads")
    pulls_2 = _pulls(engine, lake, shipped, ads_fake.docs_credential("9998887776"), api)
    assert pulls_2.covered_days("conn-ads-2", stream) == set()

    # the app's scheduler runs the daily gap scan for its connections and queues the missing days
    scheduler = Scheduler(
        JobQueue(engine),
        pulls.handlers(),
        plans=pulls.plans,
        coverage=pulls,
        only_handled=True,
        clock=lambda: NOW,
    )
    scheduler.enqueue_due()
    assert [j.kind for j in JobQueue(engine).jobs(kind=JobKind.GAP_SCAN)] == [JobKind.GAP_SCAN]
    assert scheduler.dispatch() >= 1  # the gap scan is dispatched by the only-handled app scheduler
    await _drain(scheduler)
    fills = JobQueue(engine).jobs(kind=JobKind.GAP_FILL)
    newest = NOW.date() - timedelta(days=shipped.spec.stream(stream).schedule.publication_lag_days)
    assert any(
        j.stream == stream and j.window_start == date(2026, 1, 8) and j.window_end == newest for j in fills
    )


async def _drain(scheduler: Scheduler) -> None:
    tasks = list(scheduler._tasks)
    if tasks:
        await asyncio.gather(*tasks)
