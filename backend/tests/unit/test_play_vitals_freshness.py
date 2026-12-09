# SPDX-License-Identifier: AGPL-3.0-only

"""P11.59: Google Play vitals stay inside each metric set's freshness (docs/connectors/google-play.md).

The pilot's scheduled ``vitals_daily`` pull of 2026-12-04T01:02Z stopped for all 17 apps with the HTTP 400
captured below (redacted: the package name is a sample one). The Reporting API refuses a query whose end is
after the metric set's ``freshnessInfo`` DAILY ``latestEndTime``; the pull now reads that freshness per app
and metric set, clamps its window to it, and raises ``NotPublished`` when nothing of the window is computed
yet. One app whose window is empty never stops the others' pulls.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from mia.connectors.base import NotPublished, RequestRejected, make_client
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.fake import MAGIC_WEATHER, POCKET_SKY, FakeGooglePlayApi, vitals_row
from mia.connectors.google_play.vitals import METRIC_SETS
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, RetryLater, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
CONNECTION = "conn-play"
NOW = datetime(2026, 12, 4, 1, 2, 0, tzinfo=UTC)  # the pilot's failed pull (job 3876)
FRESH_UNTIL = date(2026, 12, 2)  # "at most the current freshness 2026-12-02 00:00" (exclusive end)
CAPTURED_400 = "'timeline_spec.end_date' field should be at most the current freshness 2026-12-02 00:00"
KEY = play_fake.docs_key()


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _sample(fresh: dict[str, date]) -> play_fake.FakeDeveloper:
    """The docs sample with vitals for the days around the pilot's failure and per-app freshness."""
    dev = play_fake.docs_sample()
    days = [FRESH_UNTIL - timedelta(days=n) for n in range(5, -1, -1)]
    dev.vitals = {}
    for package in (MAGIC_WEATHER, POCKET_SKY):
        for metric_set in METRIC_SETS:
            metrics = dict.fromkeys(metric_set.metrics, "0.01")
            dims = dict.fromkeys(metric_set.dimensions, "COLD")
            dev.vitals[(package, metric_set.name)] = [vitals_row(d.isoformat(), metrics, dims) for d in days]
            if package in fresh:
                dev.freshness[(package, metric_set.name)] = fresh[package]
    return dev


def _connector(api: FakeGooglePlayApi) -> GooglePlayConnector:
    return GooglePlayConnector(play_fake.docs_credential(KEY), transport=api, now=lambda: NOW)


def _query_end(query: dict[str, Any]) -> date:
    end = query["timelineSpec"]["endTime"]
    return date(end["year"], end["month"], end["day"])


async def test_the_fake_answers_a_query_past_freshness_with_the_captured_400() -> None:
    api = FakeGooglePlayApi(developer=_sample({MAGIC_WEATHER: FRESH_UNTIL}), public_key=KEY.public_key())
    connector = _connector(api)
    client = make_client(connector.egress_domains, api)
    # the old request: the scheduled window ended on 2026-12-02, one day after the freshness allows
    with pytest.raises(RequestRejected) as caught:
        await connector.vitals(
            client, connector._tokens_for(None), MAGIC_WEATHER, METRIC_SETS[0],
            date(2026, 11, 25), date(2026, 12, 2),
        )  # fmt: skip
    assert caught.value.status == 400
    assert CAPTURED_400 in str(caught.value)


async def test_a_pull_clamps_its_window_to_the_oldest_metric_set_freshness(tmp_path: Path) -> None:
    dev = _sample({MAGIC_WEATHER: FRESH_UNTIL})
    dev.freshness[(MAGIC_WEATHER, "anrRateMetricSet")] = FRESH_UNTIL - timedelta(days=1)
    api = FakeGooglePlayApi(developer=dev, public_key=KEY.public_key())
    connector = _connector(api)
    records = await connector.pull_vitals_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=Clock()),
        MAGIC_WEATHER, date(2026, 11, 25), date(2026, 12, 2),
    )  # fmt: skip
    # every metric set ends at the day before the oldest freshness (2026-11-30), so the pull covers
    # exactly the days its window names and the gap scan re-reads the rest later
    assert [(r.window_start, r.window_end) for r in records] == [(date(2026, 11, 25), date(2026, 11, 30))]
    assert {_query_end(q) for q in api.queries} == {date(2026, 12, 1)}
    # the sample has 2026-11-27..12-02: the 4 days 11-27..11-30 x (crash 3, ANR 3, slow start 2 metrics)
    assert records[0].rows == 4 * (3 + 3 + 2)


async def test_a_window_wholly_after_freshness_is_not_published(tmp_path: Path) -> None:
    api = FakeGooglePlayApi(developer=_sample({MAGIC_WEATHER: FRESH_UNTIL}), public_key=KEY.public_key())
    connector = _connector(api)
    with pytest.raises(NotPublished, match=MAGIC_WEATHER):
        await connector.pull_vitals_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=Clock()),
            MAGIC_WEATHER, date(2026, 12, 2), date(2026, 12, 2),
        )  # fmt: skip
    assert not api.queries
    assert not LakeIndex.read(tmp_path).pulls


# --- the app's scheduled pull ----------------------------------------------------------------------------


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    store = ProjectStore(opened)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "active")
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    store.bind(PROJECT, CONNECTION, "store_app", POCKET_SKY)  # P14.04: vitals read bound apps only
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(opened)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )
    yield opened
    opened.dispose()


def _pulls(engine: Engine, lake: Path, api: FakeGooglePlayApi) -> ConnectionPulls:
    credential = play_fake.docs_credential(KEY)
    shipped = GooglePlayConnector()
    return ConnectionPulls(
        engine,
        lake,
        lambda _: credential,
        lambda: {shipped.spec.id: shipped},
        transport=api,
        clock=lambda: NOW,
    )


def _job(start: date | None = None, end: date | None = None) -> Job:
    kind = JobKind.PULL if start is None else JobKind.GAP_FILL
    return Job(1, kind, CONNECTION, "vitals_daily", start, end, Priority.PULL, 1, JobStatus.RUNNING)


async def test_the_scheduled_pull_of_the_pilot_failure_now_writes_every_app(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    fresh = {MAGIC_WEATHER: FRESH_UNTIL, POCKET_SKY: FRESH_UNTIL}
    api = FakeGooglePlayApi(developer=_sample(fresh), public_key=KEY.public_key())
    # like the pilot, the stream has history: the last pull reached 2026-11-30, so the window re-reads
    # the restatement days up to the newest published day (2026-12-02), one day past the freshness
    queue = JobQueue(engine)
    done = queue.enqueue(
        JobKind.GAP_FILL, CONNECTION, "vitals_daily", priority=Priority.PULL, now=NOW - timedelta(days=3),
        window=(date(2026, 11, 30), date(2026, 11, 30)),
    )  # fmt: skip
    assert done is not None
    assert queue.claim(done, NOW - timedelta(days=3))
    queue.complete(done, NOW - timedelta(days=3))
    await _pulls(engine, lake, api).handlers()[JobKind.PULL](_job())
    pulls = [r for r in LakeIndex.read(lake).pulls if r.stream == "vitals_daily"]
    assert len(pulls) == 2  # one pull per app, none skipped
    assert {(r.window_start, r.window_end) for r in pulls} == {(date(2026, 11, 23), date(2026, 12, 1))}
    assert {_query_end(q) for q in api.queries} <= {FRESH_UNTIL}
    assert ProjectStore(engine).connection_status(CONNECTION) == "active"


async def test_one_app_behind_its_freshness_leaves_the_other_apps_rows_written(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    # PocketSky's vitals end two days earlier: its window of the gap fill is empty, MagicWeather's is not
    fresh = {MAGIC_WEATHER: FRESH_UNTIL, POCKET_SKY: FRESH_UNTIL - timedelta(days=2)}
    api = FakeGooglePlayApi(developer=_sample(fresh), public_key=KEY.public_key())
    await _pulls(engine, lake, api).handlers()[JobKind.GAP_FILL](_job(date(2026, 12, 1), date(2026, 12, 1)))
    written = [r for r in LakeIndex.read(lake).pulls if r.stream == "vitals_daily"]
    assert len(written) == 1
    assert (written[0].window_start, written[0].window_end, written[0].rows) == (
        date(2026, 12, 1), date(2026, 12, 1), 3 + 3 + 2,
    )  # fmt: skip
    assert {q["package"] for q in api.queries} == {MAGIC_WEATHER}
    assert ProjectStore(engine).connection_status(CONNECTION) == "active"


async def test_every_app_behind_its_freshness_waits_instead_of_failing(
    engine: Engine, data_dir: Path
) -> None:
    lake = data_dir / "lake"
    fresh = {MAGIC_WEATHER: FRESH_UNTIL, POCKET_SKY: FRESH_UNTIL}
    api = FakeGooglePlayApi(developer=_sample(fresh), public_key=KEY.public_key())
    handler = _pulls(engine, lake, api).handlers()[JobKind.GAP_FILL]
    with pytest.raises(RetryLater) as caught:
        await handler(_job(date(2026, 12, 2), date(2026, 12, 2)))
    assert not isinstance(caught.value, StopJob)
    assert caught.value.penalize_source is False  # only this job waits (P11.34)
    assert "not published yet" in str(caught.value)
    assert not [r for r in LakeIndex.read(lake).pulls if r.stream == "vitals_daily"]
    assert ProjectStore(engine).connection_status(CONNECTION) == "active"


# --- an app behind the others for days the restatement window no longer re-reads (P11 review r1) --------

OLD_START, OLD_END = date(2026, 11, 10), date(2026, 11, 16)
"""A historical window: older than the 7-day restatement window of NOW (Pacific 2026-12-03)."""


@pytest.mark.parametrize(
    ("pocket_sky_fresh", "pocket_sky_until"),
    [
        (OLD_START, None),  # nothing of the window computed for PocketSky
        (date(2026, 11, 13), date(2026, 11, 12)),  # PocketSky computed only 11-10..11-12
    ],
)
async def test_an_app_behind_the_others_in_a_historical_window_keeps_the_job_waiting(
    engine: Engine, data_dir: Path, pocket_sky_fresh: date, pocket_sky_until: date | None
) -> None:
    # Review r1 regression: both apps write under the developer account, so MagicWeather's pull covered the
    # days for the gap scan and PocketSky's missing days, older than the restatement window, were never read
    lake = data_dir / "lake"
    dev = _sample({MAGIC_WEATHER: FRESH_UNTIL})
    for metric_set in METRIC_SETS:
        dev.freshness[(POCKET_SKY, metric_set.name)] = pocket_sky_fresh
    api = FakeGooglePlayApi(developer=dev, public_key=KEY.public_key())
    handler = _pulls(engine, lake, api).handlers()[JobKind.GAP_FILL]
    with pytest.raises(RetryLater) as caught:
        await handler(_job(OLD_START, OLD_END))
    assert not isinstance(caught.value, StopJob)
    assert caught.value.penalize_source is False
    assert "not published yet" in str(caught.value)
    assert POCKET_SKY in str(caught.value)
    written = {
        (r.window_start, r.window_end) for r in LakeIndex.read(lake).pulls if r.stream == "vitals_daily"
    }
    # MagicWeather's days are written all the same; the job reads the window again later for PocketSky
    expected = {(OLD_START, OLD_END)} | ({(OLD_START, pocket_sky_until)} if pocket_sky_until else set())
    assert written == expected
    assert ProjectStore(engine).connection_status(CONNECTION) == "active"


async def test_apps_equally_behind_in_a_historical_window_end_the_job(engine: Engine, data_dir: Path) -> None:
    lake = data_dir / "lake"
    dev = _sample({})
    for package in (MAGIC_WEATHER, POCKET_SKY):
        for metric_set in METRIC_SETS:
            dev.freshness[(package, metric_set.name)] = date(2026, 11, 13)
    api = FakeGooglePlayApi(developer=dev, public_key=KEY.public_key())
    await _pulls(engine, lake, api).handlers()[JobKind.GAP_FILL](_job(OLD_START, OLD_END))
    written = [
        (r.window_start, r.window_end) for r in LakeIndex.read(lake).pulls if r.stream == "vitals_daily"
    ]
    # no app holds a day another lacks: the gap scan sees 11-13..11-16 as missing and queues them
    assert written == [(OLD_START, date(2026, 11, 12))] * 2
