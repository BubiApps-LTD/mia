# SPDX-License-Identifier: AGPL-3.0-only

"""P11.71: an unreadable Play app stops no stream (docs/connectors/google-play.md).

On the pilot one of the 17 apps the service account lists was suspended: every ``releases`` pull stopped with
the optional 403 "The app is suspended" and every ``voided_purchases`` pull with the 404 "No application was
found", so ``releases`` was never published and ``voided_purchases`` kept "Needs attention" on the
connection. Google's answer (suspended / not found) means the app is out of reach: the other apps are read
as complete, the job ends ``done`` and the unreachable app is named once in the pull's log.
"""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from sqlalchemy import Engine

from mia.connectors.base import PermissionMissing, RequestRejected, make_client
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.connector import unreachable_app
from mia.connectors.google_play.fake import MAGIC_WEATHER, POCKET_SKY, FakeGooglePlayApi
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
CONNECTION = "conn-play"
SUSPENDED = "com.example.suspended"
REMOVED = "com.example.removed"
KEY = play_fake.docs_key()
NOW = datetime(2026, 12, 4, 1, 2, 0, tzinfo=UTC)


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    ProjectStore(opened).create_project("Pilot", project_id=PROJECT)
    yield opened
    opened.dispose()


def _account() -> play_fake.FakeDeveloper:
    """The docs account plus one suspended and one removed app, all four listed by ``apps:search``."""
    dev = play_fake.docs_sample()
    for package in (SUSPENDED, REMOVED):
        dev.apps.append({"name": f"apps/{package}", "packageName": package, "displayName": package})
    return dev


def _api() -> FakeGooglePlayApi:
    return FakeGooglePlayApi(
        developer=_account(),
        public_key=KEY.public_key(),
        suspended=frozenset({SUSPENDED}),
        removed=frozenset({REMOVED}),
    )


def _pulls(engine: Engine, lake: Path, api: FakeGooglePlayApi) -> ConnectionPulls:
    credential = play_fake.docs_credential(KEY)
    shipped = GooglePlayConnector()
    return ConnectionPulls(
        engine, lake, lambda _: credential, lambda: {shipped.spec.id: shipped}, transport=api,
        clock=lambda: NOW,
    )  # fmt: skip


def _connect(engine: Engine, master_key_file: Path) -> None:
    store = ProjectStore(engine)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "active")
    # P14.04: the per-app streams read only bound apps, and only a bound app's failure stops a snapshot
    for package in (MAGIC_WEATHER, POCKET_SKY, SUSPENDED, REMOVED):
        store.bind(PROJECT, CONNECTION, "store_app", package)
    Vault(load_master_key(master_key_file).key, SqliteRecordStore(engine)).put(
        credential_record_id(CONNECTION), Secret("{}")
    )


def _job(stream: str) -> Job:
    return Job(1, JobKind.PULL, CONNECTION, stream, None, None, Priority.PULL, 1, JobStatus.RUNNING)


async def test_the_fake_answers_what_google_answered_on_the_pilot() -> None:
    """The suspended app: 403 "The app is suspended" on the edit, 404 "No application was found" on
    voided purchases; the removed app: 404 on both."""
    api = _api()
    connector = GooglePlayConnector(play_fake.docs_credential(KEY), transport=api, now=lambda: NOW)
    client, tokens = make_client(connector.egress_domains, api), connector._tokens_for(None)
    with pytest.raises(PermissionMissing, match="The app is suspended") as suspended:
        await connector.releases(client, tokens, SUSPENDED)
    day = NOW.date()
    with pytest.raises(RequestRejected, match="No application was found") as voided:
        await connector.voided_purchases(client, tokens, SUSPENDED, day, day, times=connector.voided_range())
    with pytest.raises(RequestRejected, match="No application was found") as removed:
        await connector.releases(client, tokens, REMOVED)
    assert all(unreachable_app(e.value) for e in (suspended, voided, removed))
    # an ordinary 403 or 400 is not "out of reach": it still holds the stream (P11.40)
    assert not unreachable_app(PermissionMissing("HTTP 403: The current user has insufficient permissions."))
    assert not unreachable_app(RequestRejected("HTTP 404 from x: Not Found", 404))
    assert not unreachable_app(RequestRejected("HTTP 400: No application was found", 400))


@pytest.mark.parametrize("stream", ["releases", "voided_purchases", "reviews", "base_plan_prices"])
async def test_an_unreachable_app_is_named_once_and_the_stream_ends_done(
    engine: Engine,
    data_dir: Path,
    master_key_file: Path,
    caplog: pytest.LogCaptureFixture,
    stream: str,
) -> None:
    _connect(engine, master_key_file)
    lake = data_dir / "lake"
    api = _api()
    pulls = _pulls(engine, lake, api)
    with caplog.at_level(logging.WARNING, logger="mia.connectors.google_play"):
        # no StopJob: the job ends done, so the stream is not held and the connection needs no attention
        await pulls.handlers()[JobKind.PULL](_job(stream))
    written = [r for r in LakeIndex.read(lake).pulls if r.stream == stream]
    assert written
    assert all(r.complete for r in written)  # a snapshot of every reachable app is published (V-02)
    packages = {
        row["package_name"]
        for r in written
        for f in r.files
        for row in pq.read_table(lake / f.path).to_pylist()
    }
    assert SUSPENDED not in packages
    assert REMOVED not in packages
    if stream == "releases":
        assert packages == {MAGIC_WEATHER, POCKET_SKY}
        assert api.open_edits == {}
    # each unreachable app is named once, in one line of the pull's log
    named = [r.getMessage() for r in caplog.records if "out of reach" in r.getMessage()]
    assert len(named) == 1
    assert named[0].count(SUSPENDED) == 1
    assert named[0].count(REMOVED) == 1
    assert ProjectStore(engine).connection_status(CONNECTION) == "active"


async def test_an_unreachable_app_and_a_skipped_app_still_stop_the_stream(
    engine: Engine, data_dir: Path, master_key_file: Path
) -> None:
    """A real permission gap on a readable app keeps the P11.40 behaviour: the stream stops naming only that
    app, and the snapshot that missed it is not published."""
    _connect(engine, master_key_file)
    lake = data_dir / "lake"
    api = _api()
    api.forbidden_for = {POCKET_SKY: frozenset({"edits"})}
    with pytest.raises(StopJob) as caught:
        await _pulls(engine, lake, api).handlers()[JobKind.PULL](_job("releases"))
    text = str(caught.value)
    assert f"1 of 2 app(s) skipped ({POCKET_SKY})" in text
    assert SUSPENDED not in text
    assert REMOVED not in text
    [record] = [r for r in LakeIndex.read(lake).pulls if r.stream == "releases"]
    assert not record.complete


async def test_every_app_unreachable_writes_nothing_and_names_them(tmp_path: Path) -> None:
    dev = play_fake.FakeDeveloper(
        apps=[{"name": f"apps/{p}", "packageName": p, "displayName": p} for p in (SUSPENDED, REMOVED)]
    )
    api = FakeGooglePlayApi(
        developer=dev,
        public_key=KEY.public_key(),
        suspended=frozenset({SUSPENDED}),
        removed=frozenset({REMOVED}),
    )
    connector = GooglePlayConnector(play_fake.docs_credential(KEY), transport=api, now=lambda: NOW)
    with pytest.raises((PermissionMissing, RequestRejected)) as caught:
        await connector.pull_releases_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=Clock())
        )
    assert "2 of 2 app(s) skipped" in str(caught.value)
    assert not LakeIndex.read(tmp_path).pulls
