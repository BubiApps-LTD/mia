# SPDX-License-Identifier: AGPL-3.0-only

"""P11.22: Apple Ads pulls through the app's scheduler, like the pilot connectors of P11.14.

``AppleAdsConnector.pull_stream_to_lake`` lets the app's pull handler (``ConnectionPulls``) run every
declared stream of a saved connection against the fake Apple Ads API (the Platform API shape the owner's real
account answered): a queued "Sync now" pull of every stream ends with the connection's data available. A newly
planned connection gets its history backfill queued once, newest chunk first; the daily gap scan covers the
credential's own ad account only (U-09); a stream without a pull stops its job at once.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.apple_ads import AppleAdsConnector
from mia.connectors.apple_ads.fake import DOCS_ACCOUNT, FakeAppleAdsApi, docs_credential, docs_sample
from mia.connectors.base import UnknownStream, job_signal, make_client
from mia.connectors.base.scope import PullScope
from mia.connectors.base.spec import Cursor
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, Scheduler, StopJob
from mia.state import open_state, state_path
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
PROJECT = "pilot"
CONNECTION = "conn-asa"
OTHER_ACCOUNT = "4000002"


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    _connect(opened, master_key_file, CONNECTION)
    yield opened
    opened.dispose()


def _connect(engine: Engine, master_key_file: Path, connection_id: str) -> None:
    ProjectStore(engine).add_connection(
        connection_id, source="apple_ads", level="account", display_name="Apple Ads"
    )
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(connection_id), Secret("{}")
    )


def _pulls(engine: Engine, lake: Path, credential: dict[str, str] | None = None) -> ConnectionPulls:
    shipped = AppleAdsConnector()
    values = credential or docs_credential()
    return ConnectionPulls(
        engine,
        lake,
        lambda _connection_id: values,
        lambda: {shipped.spec.id: shipped},
        lambda _engine: None,
        transport=FakeAppleAdsApi(accounts=[docs_sample()]),
        clock=lambda: NOW,
    )


def _job(stream: str, window: tuple[date, date] | None) -> Job:
    start, end = window if window is not None else (None, None)
    return Job(1, JobKind.PULL, CONNECTION, stream, start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def test_every_declared_apple_ads_stream_pulls_through_the_app(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake)
    spec = AppleAdsConnector().spec
    for declared in spec.streams:
        dated = declared.cursor is Cursor.DATE_WINDOW
        await pulls.handlers()[JobKind.PULL](_job(declared.name, WINDOW if dated else None))
    records = [r for r in LakeIndex.read(lake).pulls if r.source == "apple_ads"]
    assert {r.stream for r in records} == {s.name for s in spec.streams}
    assert {r.account_id for r in records} == {DOCS_ACCOUNT}  # the credential's ad account only
    audit = [r for r in records if r.stream == "audit_history"]
    assert [(r.window_start, r.window_end, r.rows) for r in audit] == [(*WINDOW, 7)]


async def test_a_queued_sync_now_pull_reaches_data_available(engine: Engine, data_dir: Path) -> None:
    pulls = _pulls(engine, data_dir / "lake")
    spec = AppleAdsConnector().spec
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


def test_a_newly_planned_apple_ads_connection_queues_its_backfill_once_newest_first(
    engine: Engine, data_dir: Path
) -> None:
    pulls = _pulls(engine, data_dir / "lake")
    pulls.plans()
    pulls.plans()  # a later tick queues nothing new
    spec = AppleAdsConnector().spec
    queue = JobQueue(engine)
    backfill = queue.jobs(kind=JobKind.BACKFILL)
    assert {j.stream for j in backfill} == {
        s.name for s in spec.streams if s.cursor is Cursor.DATE_WINDOW and s.backfill_depth_days
    }
    audit = [j for j in backfill if j.stream == "audit_history"]
    declared = spec.stream("audit_history")
    assert audit[0].window_end == NOW.date()  # the newest chunk is queued first
    assert min(j.window_start for j in audit if j.window_start) == NOW.date() - timedelta(days=180)
    assert all((j.window_end - j.window_start).days < declared.max_window_days for j in audit if j.window_end
               and j.window_start)  # fmt: skip
    assert queue.ready(NOW, kinds=[JobKind.BACKFILL])[0].window_end is not None
    count = len(backfill)
    _pulls(engine, data_dir / "lake").plans()  # an app restart queues nothing twice
    assert len(queue.jobs(kind=JobKind.BACKFILL)) == count


async def test_the_gap_scan_covers_only_the_credentials_ad_account(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake)
    await pulls.handlers()[JobKind.PULL](_job("campaign_country_daily", WINDOW))
    await pulls.handlers()[JobKind.PULL](_job("audit_history", WINDOW))
    covered = {date(2026, 1, d) for d in (5, 6, 7)}
    assert pulls.covered_days(CONNECTION, "campaign_country_daily") == covered
    assert pulls.covered_days(CONNECTION, "audit_history") == covered
    assert pulls.covered_days(CONNECTION, "campaigns") == set()  # snapshots are not gap-scanned
    assert pulls.covered_days(CONNECTION, "search_term_popularity") == set()  # weekly, dated by Sunday

    # another ad account's connection of the same source does not see these days (U-09)
    other = AppleAdsConnector(docs_credential(ad_account_id=OTHER_ACCOUNT))
    assert other.lake_accounts(PullScope()) == (OTHER_ACCOUNT,)
    _connect(engine, master_key_file, "conn-asa-2")
    pulls_2 = _pulls(engine, lake, docs_credential(ad_account_id=OTHER_ACCOUNT))
    assert pulls_2.covered_days("conn-asa-2", "campaign_country_daily") == set()


async def test_an_unknown_apple_ads_stream_stops_the_job(tmp_path: Path) -> None:
    api = FakeAppleAdsApi(accounts=[docs_sample()])
    connector = AppleAdsConnector(docs_credential(), transport=api, now=lambda: NOW)
    client = make_client(connector.egress_domains, api)
    with pytest.raises(UnknownStream) as pulled:
        await connector.pull_stream_to_lake(client, LakeWriter(tmp_path / "lake"), "no_such_stream", *WINDOW)
    assert isinstance(job_signal(pulled.value), StopJob)  # not retried as transient
