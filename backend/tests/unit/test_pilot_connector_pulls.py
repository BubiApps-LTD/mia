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
from mia.connectors.base.plannable import ConnectionFacts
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
from mia.scheduler import DropJob, Job, JobKind, JobQueue, JobStatus, Priority, RetryLater, Scheduler, StopJob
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
        transport=transport,
        clock=lambda: now,
    )


def _job(connection_id: str, stream: str, window: tuple[date, date] | None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, connection_id, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def _pull_every_stream(
    pulls: ConnectionPulls,
    shipped: Any,
    connection_id: str,
    unpublished: frozenset[str] = frozenset(),
    unplanned: frozenset[str] = frozenset(),
) -> None:
    """Pull each declared stream at ``NOW``; a stream in ``unpublished`` has nothing published yet at ``NOW``
    (the connector runs on the pulls' clock) and waits for it. A stream in ``unplanned`` is one the
    connector's ``plannable`` hook refuses (P11.52): the scheduler never plans it, and a job for it is
    dropped when it runs (P14.14)."""
    for declared in shipped.spec.streams:
        dated = declared.cursor is Cursor.DATE_WINDOW
        job = _job(connection_id, declared.name, WINDOW if dated else None)
        if declared.name in unplanned:
            with pytest.raises(DropJob, match="not scheduled: "):
                await pulls.handlers()[JobKind.PULL](job)
        elif declared.name in unpublished:
            with pytest.raises(RetryLater, match="not published yet"):
                await pulls.handlers()[JobKind.PULL](job)
        else:
            await pulls.handlers()[JobKind.PULL](job)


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
    # the scan sub-streams are written by the customers scan; webhook events arrive only by webhook and
    # transactions read only an export bucket, which this credential has not (P11.52, P14.14)
    scan_written = frozenset({
        "subscriptions", "purchases", "customer_attributes", "products",
        "subscription_transactions", "customer_events",
    })  # fmt: skip
    unplanned = scan_written | {"webhook_events", "transactions"}
    # P24.57 (INDIE-15): the panel shows the reason after "Not scheduled: ", with no schedule beside it
    facts = ConnectionFacts("conn-rc", credential_fields=frozenset({"secret_key"}))
    for stream in scan_written:
        assert shipped.plannable(stream, facts) == "comes with the nightly customers scan"
    await _pull_every_stream(pulls, shipped, "conn-rc", unplanned=unplanned)
    pulled = _pulled(lake, "revenuecat")
    # the customers scan wrote all seven scan streams once; charts and offerings read the bound project
    assert set(pulled) == {
        "customers", "subscriptions", "purchases", "customer_attributes", "products",
        "subscription_transactions", "customer_events", "charts", "offerings",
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
    team = asc_fake.docs_sample()
    # P14.04: the per-app streams (analytics, reviews) read the apps bound to a project
    _connect(engine, master_key_file, "conn-asc", "app_store_connect", (("store_app", team.apps[0]["id"]),))
    lake = data_dir / "lake"
    key = asc_fake.docs_key()
    for app in team.apps:  # an app without reviews answers an empty list (the fake knows only some)
        team.reviews.setdefault(app["id"], [])
    api = asc_fake.FakeAppStoreConnectApi(team=team, public_key=key.public_key())
    shipped = AppStoreConnectConnector()
    pulls = _pulls(engine, lake, shipped, asc_fake.docs_credential(key), api)
    # on 2026-01-10 the January financial report is not published yet: that pull waits for it
    await _pull_every_stream(pulls, shipped, "conn-asc", unpublished=frozenset({"finance_monthly"}))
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
    # P11.41: the bucket pulls read only bound apps' files (and account-wide files)
    _connect(engine, master_key_file, "conn-play", "google_play", (("store_app", play_fake.MAGIC_WEATHER),))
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

    # the app's scheduler runs the daily gap scan for its connections and queues the missing days; ten
    # days on, so the missing days are older than the restatement window the scheduled pull re-reads
    later = NOW + timedelta(days=10)
    scheduler = Scheduler(
        JobQueue(engine),
        pulls.handlers(),
        plans=pulls.plans,
        coverage=pulls,
        only_handled=True,
        clock=lambda: later,
    )
    scheduler.enqueue_due()
    assert [j.kind for j in JobQueue(engine).jobs(kind=JobKind.GAP_SCAN)] == [JobKind.GAP_SCAN]
    assert scheduler.dispatch() >= 1  # the gap scan is dispatched by the only-handled app scheduler
    await _drain(scheduler)
    fills = JobQueue(engine).jobs(kind=JobKind.GAP_FILL)
    declared = shipped.spec.stream(stream)
    # P11.34: never today, and the next scheduled pull re-reads the restatement window itself
    published = later.date() - timedelta(days=declared.schedule.publication_lag_days)
    newest = min(later.date() - timedelta(days=1), published - timedelta(days=declared.restatement_days + 1))
    windows = [(j.window_start, j.window_end) for j in fills if j.stream == stream]
    assert windows  # the connection's own missing days were queued
    assert min(s for s, _ in windows if s is not None) >= date(2026, 1, 8)  # its own 01-05..07 are held
    assert max(e for _, e in windows if e is not None) == newest


async def _drain(scheduler: Scheduler) -> None:
    tasks = list(scheduler._tasks)
    if tasks:
        await asyncio.gather(*tasks)


# --- backfill of the bound parts (P11 review r1) -----------------------------------------------------------


def _backfill_of(engine: Engine, connection_id: str, stream: str) -> list[Job]:
    return [j for j in JobQueue(engine).jobs(kind=JobKind.BACKFILL) if (j.source_id, j.stream) == (
        connection_id, stream
    )]  # fmt: skip


def _finish_backfill(engine: Engine) -> None:
    """Every queued backfill chunk ran (the history arrived)."""
    queue = JobQueue(engine)
    for job in queue.jobs(kind=JobKind.BACKFILL, status=JobStatus.QUEUED):
        assert queue.claim(job.job_id, NOW)
        queue.complete(job.job_id, NOW)


def test_a_bound_part_connection_queues_its_backfill_once_the_part_is_bound(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    # the connection passed its test before the user bound a RevenueCat project: nothing to backfill yet
    _connect(engine, master_key_file, "conn-rc", "revenuecat", level="project")
    shipped = RevenueCatConnector()
    pulls = _pulls(engine, data_dir / "lake", shipped, RC_CREDENTIAL, FakeRevenueCatApi())
    pulls.plans()
    pulls.plans()
    assert _backfill_of(engine, "conn-rc", "charts") == []

    # binding the project queues the year of charts history on the next tick, once (an app restart too)
    ProjectStore(engine).bind(PROJECT, "conn-rc", "rc_project", RC_PROJECT)
    pulls.plans()
    charts = _backfill_of(engine, "conn-rc", "charts")
    declared = shipped.spec.stream("charts")
    assert min(j.window_start for j in charts if j.window_start) == NOW.date() - timedelta(
        days=declared.backfill_depth_days
    )
    assert charts[0].window_end == NOW.date() - timedelta(days=declared.schedule.publication_lag_days)
    pulls.plans()
    _pulls(engine, data_dir / "lake", shipped, RC_CREDENTIAL, FakeRevenueCatApi()).plans()
    assert len(_backfill_of(engine, "conn-rc", "charts")) == len(charts)


async def test_a_part_bound_later_gets_its_own_backfill_and_only_it_is_pulled(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file, "conn-ga4", "ga4", (("ga4_property", ga4_fake.DOCS_PROPERTY),))
    lake = data_dir / "lake"
    key = ga4_fake.docs_key()
    properties = [*ga4_fake.docs_sample(), ga4_fake.FakeProperty(ga4_fake.OTHER_PROPERTY, "Other app")]
    api = ga4_fake.FakeGa4Api(properties=properties, public_key=key.public_key())
    shipped = Ga4Connector()
    pulls = _pulls(engine, lake, shipped, ga4_fake.docs_credential(key), api)
    pulls.plans()
    first = _backfill_of(engine, "conn-ga4", "events_daily")
    assert first
    backfill = Job(1, JobKind.BACKFILL, "conn-ga4", "events_daily", *WINDOW, Priority.BACKFILL, 1,
                   JobStatus.RUNNING)  # fmt: skip
    await pulls.handlers()[JobKind.BACKFILL](backfill)
    assert _pulled(lake, "ga4")["events_daily"] == {ga4_fake.DOCS_PROPERTY}
    _finish_backfill(engine)
    pulls.plans()
    assert len(_backfill_of(engine, "conn-ga4", "events_daily")) == len(first)  # nothing new to backfill

    # a second property bound later gets the history backfill queued again
    ProjectStore(engine).bind(PROJECT, "conn-ga4", "ga4_property", ga4_fake.OTHER_PROPERTY)
    pulls.plans()
    queued = [j for j in _backfill_of(engine, "conn-ga4", "events_daily") if j.status is JobStatus.QUEUED]
    assert len(queued) == len(first)
    # its chunks read only the property that misses the window: the first one already holds it
    before = sum(1 for r in LakeIndex.read(lake).pulls if r.stream == "events_daily")
    await pulls.handlers()[JobKind.BACKFILL](backfill)
    pulls_now = [r for r in LakeIndex.read(lake).pulls if r.stream == "events_daily"]
    assert len(pulls_now) == before + 1
    assert _pulled(lake, "ga4")["events_daily"] == {ga4_fake.DOCS_PROPERTY, ga4_fake.OTHER_PROPERTY}
    assert pulls.covered_days("conn-ga4", "events_daily") >= {date(2026, 1, d) for d in (5, 6, 7)}
    # once every bound property holds the window, a backfill chunk of it pulls nothing
    await pulls.handlers()[JobKind.BACKFILL](backfill)
    assert sum(1 for r in LakeIndex.read(lake).pulls if r.stream == "events_daily") == len(pulls_now)


def test_a_part_bound_while_a_backfill_chunk_runs_gets_that_chunk_queued_after_it(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    # property A's oldest backfill chunk is running (its scope holds only A) when property B is bound
    _connect(engine, master_key_file, "conn-ga4", "ga4", (("ga4_property", ga4_fake.DOCS_PROPERTY),))
    key = ga4_fake.docs_key()
    api = ga4_fake.FakeGa4Api(properties=ga4_fake.docs_sample(), public_key=key.public_key())
    pulls = _pulls(engine, data_dir / "lake", Ga4Connector(), ga4_fake.docs_credential(key), api)
    pulls.plans()
    queue = JobQueue(engine)
    oldest = min(_backfill_of(engine, "conn-ga4", "events_daily"), key=lambda j: j.window_start or date.max)
    assert queue.claim(oldest.job_id, NOW)
    ProjectStore(engine).bind(PROJECT, "conn-ga4", "ga4_property", ga4_fake.OTHER_PROPERTY)
    pulls.plans()  # the running chunk deduplicates its window: B's part of it is still owed
    pulls.plans()  # a tick while it still runs queues nothing twice
    window = (oldest.window_start, oldest.window_end)
    assert [j.status for j in _backfill_of(engine, "conn-ga4", "events_daily")
            if (j.window_start, j.window_end) == window] == [JobStatus.RUNNING]  # fmt: skip

    # the chunk finishes for A only; the next tick queues its window again for B, once
    queue.complete(oldest.job_id, NOW)
    pulls.plans()
    again = [j for j in _backfill_of(engine, "conn-ga4", "events_daily")
             if (j.window_start, j.window_end) == window and j.status is JobStatus.QUEUED]  # fmt: skip
    assert len(again) == 1
    queue.claim(again[0].job_id, NOW)
    queue.complete(again[0].job_id, NOW)
    pulls.plans()
    _pulls(engine, data_dir / "lake", Ga4Connector(), ga4_fake.docs_credential(key), api).plans()
    assert not [j for j in _backfill_of(engine, "conn-ga4", "events_daily")
                if (j.window_start, j.window_end) == window and j.status is JobStatus.QUEUED]  # fmt: skip
