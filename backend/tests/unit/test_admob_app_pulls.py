# SPDX-License-Identifier: AGPL-3.0-only

"""P14.08: AdMob pulls through the app's scheduler, like the connectors of P11.14 and P11.22.

Before, AdMob had no ``pull_stream_to_lake``: the panel saved its key, but every job stopped with "MIA can't
pull AdMob data on a schedule in this version yet" and no ad revenue ever reached ``core.ad_revenue_daily``.
Now a queued "Sync now" pull of every declared stream ends with the connection's data available, a newly
planned connection gets its history backfill queued once, a dated pull through the fake AdMob API reaches
``core.ad_revenue_daily`` with the bound ad units' project, and a stream AdMob does not declare stops its job.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from sqlalchemy import Engine

from mia.connectors.admob import AdMobConnector
from mia.connectors.admob.fake import (
    DOCS_PUBLISHER,
    SKY_BANNER,
    WEATHER_BANNER,
    WEATHER_IOS_INTERSTITIAL,
    WEATHER_REWARDED,
    FakeAdMobApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.base import UnknownStream, job_signal, make_client
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import Cursor
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, Scheduler, StopJob
from mia.state import open_state, state_path
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot, ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
PROJECT = "pilot"
CONNECTION = "conn-admob"
CREATED = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    ProjectStore(opened).add_connection(CONNECTION, source="admob", level="account", display_name="AdMob")
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


def _pulls(engine: Engine, lake: Path) -> ConnectionPulls:
    shipped = AdMobConnector()
    return ConnectionPulls(
        engine,
        lake,
        lambda _connection_id: docs_credential(),
        lambda: {shipped.spec.id: shipped},
        transport=FakeAdMobApi(accounts=[docs_sample()]),
        clock=lambda: NOW,
    )


def _job(stream: str, window: tuple[date, date] | None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, CONNECTION, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def test_admob_pulls_through_the_app_into_core_ad_revenue_daily(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake)
    spec = AdMobConnector().spec
    assert {p.stream for p in pulls.plans() if p.source_id == CONNECTION} == {s.name for s in spec.streams}
    for declared in spec.streams:
        await pulls.handlers()[JobKind.PULL](_job(declared.name, WINDOW))
    records = [r for r in LakeIndex.read(lake).pulls if r.source == "admob"]
    assert {r.stream for r in records} == {"network_daily", "mediation_daily"}
    assert {r.account_id for r in records} == {DOCS_PUBLISHER}  # the account the credential reaches
    assert {(r.window_start, r.window_end) for r in records} == {WINDOW}

    # the MagicWeather ad units are bound to the project; PocketSky's banner is not
    snapshot = ProjectSnapshot(
        projects=(Project(PROJECT, "Pilot", (), None, None, CREATED),),
        connections=(Connection(CONNECTION, "admob", "account", None, "AdMob", "active", None),),
        bindings=tuple(
            Binding(PROJECT, CONNECTION, "admob", "ad_unit", unit, "manual")
            for unit in (WEATHER_BANNER, WEATHER_REWARDED, WEATHER_IOS_INTERSTITIAL)
        ),
    )
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot)
    with duckdb.connect(str(target), read_only=True) as conn:
        network = conn.execute(
            "SELECT source_date, ad_unit_id, country, revenue, currency, impressions, project_id "
            "FROM core.ad_revenue_daily WHERE source = 'admob' AND report = 'network' "
            "AND source_date = DATE '2026-01-05' ORDER BY ad_unit_id"
        ).fetchall()
        reports = conn.execute(
            "SELECT DISTINCT report FROM core.ad_revenue_daily WHERE source = 'admob' ORDER BY report"
        ).fetchall()
    day = date(2026, 1, 5)
    assert network == [
        (day, WEATHER_BANNER, "TR", Decimal("1.250000000"), "USD", 900, PROJECT),
        (day, WEATHER_REWARDED, "TR", Decimal("3.400000000"), "USD", 120, PROJECT),
        (day, WEATHER_IOS_INTERSTITIAL, "US", Decimal("5.120000000"), "USD", 210, PROJECT),
        (day, SKY_BANNER, "DE", Decimal("0.410000000"), "USD", 300, None),
    ]
    assert reports == [("mediation",), ("network",)]


async def test_a_queued_sync_now_pull_reaches_data_available(engine: Engine, data_dir: Path) -> None:
    pulls = _pulls(engine, data_dir / "lake")
    spec = AdMobConnector().spec
    queue = JobQueue(engine)
    for declared in spec.streams:  # what the panel's "Sync now" queues
        queue.enqueue(JobKind.PULL, CONNECTION, declared.name, priority=Priority.MANUAL, now=NOW)
    moment = [NOW]
    scheduler = Scheduler(queue, pulls.handlers(), only_handled=True, clock=lambda: moment[0])
    for _ in range(4 * len(spec.streams)):  # the source bucket starts them one after another
        scheduler.dispatch()
        await asyncio.gather(*list(scheduler._tasks))
        moment[0] += timedelta(minutes=1)
    activity = ConnectionStreamStore(engine).sync_activity()[CONNECTION]
    # "Data available": every feed has a finished pull, none failed, nothing queued or running
    assert activity.done_streams == {s.name for s in spec.streams}
    assert (activity.failed_streams, activity.queued, activity.running) == (frozenset(), 0, 0)
    assert {j.status for j in queue.jobs(kind=JobKind.PULL)} == {JobStatus.DONE}


def test_a_newly_planned_admob_connection_queues_its_backfill_once_newest_first(
    engine: Engine, data_dir: Path
) -> None:
    pulls = _pulls(engine, data_dir / "lake")
    pulls.plans()
    pulls.plans()  # a later tick queues nothing new
    spec = AdMobConnector().spec
    queue = JobQueue(engine)
    backfill = queue.jobs(kind=JobKind.BACKFILL)
    assert (
        {j.stream for j in backfill}
        == {s.name for s in spec.streams if s.cursor is Cursor.DATE_WINDOW and s.backfill_depth_days}
        == {"network_daily", "mediation_daily"}
    )
    network = [j for j in backfill if j.stream == "network_daily"]
    assert network[0].window_end == NOW.date()  # the newest chunk is queued first (publication lag 0)
    assert min(j.window_start for j in network if j.window_start) == NOW.date() - timedelta(days=1095)
    assert all(j.window_start is not None and j.window_end is not None
               and (j.window_end - j.window_start).days < 31 for j in network)  # fmt: skip
    count = len(backfill)
    _pulls(engine, data_dir / "lake").plans()  # an app restart queues nothing twice
    assert len(queue.jobs(kind=JobKind.BACKFILL)) == count


def test_lake_accounts_name_the_configured_publisher_only() -> None:
    configured = AdMobConnector(docs_credential(publisher_id="pub-9876543210"))
    assert configured.lake_accounts(PullScope()) == ("pub-9876543210",)
    # without a configured publisher the account is only known after a call; the recorded accounts count
    assert AdMobConnector(docs_credential()).lake_accounts(PullScope()) == ()


async def test_an_unknown_admob_stream_stops_the_job(tmp_path: Path) -> None:
    api = FakeAdMobApi(accounts=[docs_sample()])
    connector = AdMobConnector(docs_credential(), transport=api, now=lambda: NOW)
    client = make_client(connector.egress_domains, api)
    with pytest.raises(UnknownStream) as pulled:
        await connector.pull_stream_to_lake(client, LakeWriter(tmp_path / "lake"), "no_such_stream", *WINDOW)
    assert isinstance(job_signal(pulled.value), StopJob)  # not retried as transient
