# SPDX-License-Identifier: AGPL-3.0-only

"""P11.40: Google Play request fixes (docs/connectors/google-play.md).

- Voided purchases stay inside the API's range: the fake refuses ``startTime`` older than now - 30 days and
  ``endTime`` after now with HTTP 400, as Google does; pulls at 00:00:01Z, 03:40Z and 23:59:59Z send
  in-range times and record the clamped window. The stream queues no history backfill.
- Every permission the connection test treats as optional (track releases, financial data, reviews,
  monetization) is an optional ``PermissionMissing`` at pull time: the connection stays ``active`` and its
  other streams keep being planned; only the failing stream stops (and is held by P11.39).
- Per-app streams skip only the app that failed (optional 403 or ``RequestRejected``) and write the others.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
from sqlalchemy import Engine

from mia.connectors.base import PermissionMissing, RequestRejected, make_client
from mia.connectors.base.errors import PERMISSION, REQUEST_REJECTED
from mia.connectors.base.jobs import credential_hold
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.connector import (
    PERMISSION_FINANCE,
    PERMISSION_MONETIZATION,
    PERMISSION_RELEASES,
    PERMISSION_REVIEWS,
)
from mia.connectors.google_play.fake import MAGIC_WEATHER, POCKET_SKY, FakeGooglePlayApi, query_of
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority, StopJob
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
NOW = datetime(2026, 11, 26, 3, 40, 56, tzinfo=UTC)
CONNECTION = "conn-play"
DAY_MS = 24 * 3600 * 1000


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


# --- voided purchases inside the API's range ------------------------------------------------------------


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 11, 27, 0, 0, 1, tzinfo=UTC),
        datetime(2026, 11, 26, 3, 40, 56, tzinfo=UTC),
        datetime(2026, 11, 27, 23, 59, 59, tzinfo=UTC),
    ],
)
async def test_voided_purchases_send_in_range_times_at_any_hour(tmp_path: Path, now: datetime) -> None:
    key = play_fake.docs_key()
    api = FakeGooglePlayApi(developer=play_fake.docs_sample(), public_key=key.public_key(), now=lambda: now)
    connector = GooglePlayConnector(play_fake.docs_credential(key), transport=api, now=lambda: now)
    client = make_client(connector.egress_domains, api)
    # the old request (today - 30 days .. the end of today) is what Google refuses
    today = now.date()
    with pytest.raises(RequestRejected, match="INVALID_ARGUMENT"):
        await connector.voided_purchases(
            client, connector._tokens_for(None), MAGIC_WEATHER, today - timedelta(days=30), today
        )
    writer = LakeWriter(tmp_path, clock=Clock(now))
    record = await connector.pull_voided_to_lake(client, writer, MAGIC_WEATHER)
    [url] = [u for u in api.seen if "voidedpurchases" in u][-1:]
    q = query_of(url)
    now_ms = int(now.timestamp() * 1000)
    first, last = int(q["startTime"]), int(q["endTime"])
    assert now_ms - 30 * DAY_MS < first <= last <= now_ms
    assert first == max(
        int(datetime.combine(today - timedelta(days=30), datetime.min.time(), UTC).timestamp() * 1000),
        now_ms - 30 * DAY_MS + 5 * 60 * 1000,
    )
    assert last == now_ms  # the end of today is in the future: the request ends now
    # the pull records the clamped window's UTC days
    first_day = datetime.fromtimestamp(first / 1000, tz=UTC).date()
    assert (record.window_start, record.window_end) == (first_day, today)


def test_voided_purchases_queue_no_history_backfill_on_first_plan(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file)
    pulls = _pulls(engine, data_dir / "lake", FakeGooglePlayApi())
    planned = {p.stream for p in pulls.plans()}
    assert "voided_purchases" in planned  # still pulled every day
    backfill = {j.stream for j in JobQueue(engine).jobs(kind=JobKind.BACKFILL)}
    assert "voided_purchases" not in backfill
    assert "vitals_daily" in backfill  # other dated streams keep their history


# --- optional permissions and per-app isolation in the app's pulls ---------------------------------------


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    yield opened
    opened.dispose()


def _connect(engine: Engine, master_key_file: Path) -> None:
    store = ProjectStore(engine)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "active")
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)  # P11.41: the bucket reads bound apps only
    store.bind(
        PROJECT, CONNECTION, "store_app", POCKET_SKY
    )  # P14.04: the per-app streams read bound apps only
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )


def _api(**fake: Any) -> FakeGooglePlayApi:
    return FakeGooglePlayApi(developer=play_fake.docs_sample(), public_key=KEY.public_key(), **fake)


KEY = play_fake.docs_key()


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


def _job(stream: str) -> Job:
    return Job(1, JobKind.PULL, CONNECTION, stream, None, None, Priority.PULL, 1, JobStatus.RUNNING)


async def _stopped(pulls: ConnectionPulls, stream: str) -> StopJob:
    with pytest.raises(StopJob) as caught:
        await pulls.handlers()[JobKind.PULL](_job(stream))
    return caught.value


def _status(engine: Engine) -> str | None:
    return ProjectStore(engine).connection_status(CONNECTION)


async def test_a_403_on_one_apps_edit_writes_the_other_apps_tracks_and_keeps_the_connection(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file)
    lake = data_dir / "lake"
    api = _api(forbidden_for={MAGIC_WEATHER: frozenset({"edits"})})
    pulls = _pulls(engine, lake, api)
    stop = await _stopped(pulls, "releases")
    # the skip is recorded on the job: the skipped app and the permission it needs
    assert stop.kind == PERMISSION
    assert f"1 of 2 app(s) skipped ({MAGIC_WEATHER})" in str(stop)
    assert PERMISSION_RELEASES in str(stop)
    assert POCKET_SKY not in str(stop).split(";")[0]
    # the other app's tracks are written; the snapshot misses an app, so it is never published (V-02)
    [record] = [r for r in LakeIndex.read(lake).pulls if r.stream == "releases"]
    assert not record.complete
    rows = pq.read_table(lake / record.files[0].path).to_pylist()
    assert {r["package_name"] for r in rows} == {POCKET_SKY}
    assert api.open_edits == {}  # the opened edit is deleted
    # the connection stays active, is not held, and its other streams keep being planned and pulled
    assert _status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(CONNECTION)
    pulls.on_stopped(_job("releases"), stop.kind or "", str(stop))  # the scheduler's hook (P11.39)
    planned = {p.stream for p in pulls.plans()}
    assert "releases" not in planned
    assert {"stats_installs", "vitals_daily", "reviews"} <= planned
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    assert any(r.stream == "stats_installs" for r in LakeIndex.read(lake).pulls)


@pytest.mark.parametrize(
    ("stream", "fake", "permission"),
    [
        ("reviews", {"forbidden": frozenset({"reviews"})}, PERMISSION_REVIEWS),
        ("sales_reports", {"forbidden": frozenset({"sales/"})}, PERMISSION_FINANCE),
        ("base_plan_prices", {"forbidden": frozenset({"monetization"})}, PERMISSION_MONETIZATION),
        ("voided_purchases", {"forbidden": frozenset({"voidedpurchases"})}, PERMISSION_FINANCE),
    ],
)
async def test_an_optional_permission_missing_at_pull_time_leaves_the_connection_active(
    engine: Engine, data_dir: Path, master_key_file: Path, stream: str, fake: dict[str, Any], permission: str
) -> None:
    _connect(engine, master_key_file)
    pulls = _pulls(engine, data_dir / "lake", _api(**fake))
    stop = await _stopped(pulls, stream)
    assert stop.kind == PERMISSION
    assert permission in str(stop)
    assert _status(engine) == "active"
    assert not credential_hold(ProjectStore(engine))(CONNECTION)


async def test_a_required_permission_still_puts_the_connection_on_auth_error(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    """The app list and vitals ('View app information') are the connection's core permission (J-09)."""
    _connect(engine, master_key_file)
    pulls = _pulls(engine, data_dir / "lake", _api(forbidden=frozenset({"vitals"})))
    stop = await _stopped(pulls, "vitals_daily")
    assert stop.kind == "permission"
    assert _status(engine) == "auth_error"


async def test_one_apps_optional_403_on_reviews_writes_the_other_apps_reviews(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file)
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, _api(forbidden_for={POCKET_SKY: frozenset({"reviews"})}))
    stop = await _stopped(pulls, "reviews")
    assert stop.kind == PERMISSION
    assert f"skipped ({POCKET_SKY})" in str(stop)
    written = [r for r in LakeIndex.read(lake).pulls if r.stream == "reviews"]
    [review_pull] = written
    assert review_pull.complete
    assert review_pull.rows == 2  # MagicWeather's reviews
    assert _status(engine) == "active"


async def test_one_apps_rejected_request_is_recorded_and_the_other_app_is_written(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    _connect(engine, master_key_file)
    lake = data_dir / "lake"
    pulls = _pulls(engine, lake, _api(rejected_for=frozenset({POCKET_SKY})))
    with pytest.raises(StopJob) as caught:
        await pulls.handlers()[JobKind.PULL](
            Job(1, JobKind.PULL, CONNECTION, "vitals_daily", date(2026, 1, 5), date(2026, 1, 7),
                Priority.PULL, 1, JobStatus.RUNNING)
        )  # fmt: skip
    stop = caught.value
    assert stop.kind == REQUEST_REJECTED
    assert stop.retry_once is not None  # P11.39: one rejected request is retried once before the hold
    assert f"skipped ({POCKET_SKY})" in str(stop)
    assert "INVALID_ARGUMENT" in str(stop)
    assert any(r.stream == "vitals_daily" for r in LakeIndex.read(lake).pulls)
    assert _status(engine) == "active"


async def test_every_app_failing_writes_no_snapshot(tmp_path: Path) -> None:
    api = _api(forbidden=frozenset({"edits"}))
    connector = GooglePlayConnector(play_fake.docs_credential(KEY), transport=api, now=lambda: NOW)
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_releases_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=Clock())
        )
    assert caught.value.optional
    assert caught.value.permission == PERMISSION_RELEASES
    assert "2 of 2 app(s) skipped" in str(caught.value)
    assert not LakeIndex.read(tmp_path).pulls
