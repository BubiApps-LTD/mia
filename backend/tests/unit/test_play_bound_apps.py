# SPDX-License-Identifier: AGPL-3.0-only

"""P11.41: the Google Play report-bucket pulls read only bound apps (docs/connectors/google-play.md).

- Two packages in the fake bucket, one bound: a scheduled bucket pull downloads only the bound package's
  files (and account-wide files); discovery still lists both apps.
- Binding the second package queues one history pull of each ``file_listing`` stream once, and that pull
  downloads the new package's files.
- Unbinding a package keeps its lake files (U-04); its rewritten files are no longer downloaded.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.bucket import BUCKET_FAMILIES
from mia.connectors.google_play.fake import MAGIC_WEATHER, POCKET_SKY, FakeGooglePlayApi
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex
from mia.scheduler import Job, JobKind, JobQueue, JobStatus, Priority
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

PROJECT = "pilot"
OTHER = "other"
CONNECTION = "conn-play"
NOW = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
KEY = play_fake.docs_key()
LISTING_STREAMS = {f.stream for f in BUCKET_FAMILIES}


@pytest.fixture
def engine(data_dir: Path, master_key_file: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    store.create_project("Pilot", project_id=PROJECT)
    store.create_project("Other", project_id=OTHER)
    store.add_connection(CONNECTION, source="google_play", level="account", display_name="Google Play")
    store.set_connection_status(CONNECTION, "active")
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


def _api(developer: play_fake.FakeDeveloper | None = None) -> FakeGooglePlayApi:
    return FakeGooglePlayApi(developer=developer or play_fake.docs_sample(), public_key=KEY.public_key())


def _job(stream: str, kind: JobKind = JobKind.PULL) -> Job:
    return Job(1, kind, CONNECTION, stream, None, None, Priority.PULL, 1, JobStatus.RUNNING)


def _downloaded(api: FakeGooglePlayApi) -> set[str]:
    return {u for u in api.seen if "alt=media" in u}


def _objects(lake: Path) -> set[str]:
    return {
        r.source_revision.rsplit("@", 1)[0]
        for r in LakeIndex.read(lake).pulls
        if r.source == "google_play" and r.source_revision is not None and "@" in r.source_revision
    }


async def test_a_bucket_pull_downloads_only_the_bound_packages_files(engine: Engine, data_dir: Path) -> None:
    ProjectStore(engine).bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    lake, api = data_dir / "lake", _api()
    pulls = _pulls(engine, lake, api)
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    held = _objects(lake)
    assert held
    assert all(MAGIC_WEATHER in name for name in held)
    assert not any(POCKET_SKY in url for url in _downloaded(api))
    # discovery ("Find apps and campaigns") still lists every app the service account sees
    parts = await GooglePlayConnector(play_fake.docs_credential(KEY), transport=api).discover(
        play_fake.docs_credential(KEY)
    )
    assert {p.selector_value for p in parts} == {MAGIC_WEATHER, POCKET_SKY}


async def test_account_wide_files_are_read_with_nothing_bound(engine: Engine, data_dir: Path) -> None:
    lake, api = data_dir / "lake", _api()
    pulls = _pulls(engine, lake, api)
    assert {p.stream for p in pulls.plans()} >= LISTING_STREAMS  # planned with nothing bound
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    await pulls.handlers()[JobKind.PULL](_job("sales_reports"))
    held = _objects(lake)
    assert held
    assert all(name.startswith("sales/") for name in held)  # the account-wide sales report only


async def test_binding_a_second_package_queues_its_history_pull_once(engine: Engine, data_dir: Path) -> None:
    store = ProjectStore(engine)
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    lake, api = data_dir / "lake", _api()
    pulls = _pulls(engine, lake, api)
    queue = JobQueue(engine)

    def listing_backfills() -> list[Job]:
        return [j for j in queue.jobs(kind=JobKind.BACKFILL) if j.stream in LISTING_STREAMS]

    pulls.plans()
    first = listing_backfills()
    assert {j.stream for j in first} == LISTING_STREAMS  # the first bound app's history, one job a stream
    assert all(j.window_start == j.window_end == NOW.date() for j in first)
    for job in first:
        assert queue.claim(job.job_id, NOW)
        queue.complete(job.job_id, NOW)
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    assert not any(POCKET_SKY in name for name in _objects(lake))

    store.bind(OTHER, CONNECTION, "store_app", POCKET_SKY)
    pulls.plans()
    queued = [j for j in listing_backfills() if j.status is JobStatus.QUEUED]
    assert {j.stream for j in queued} == LISTING_STREAMS
    pulls.plans()  # a later tick (and a restart: the parts are kept in settings) queues nothing again
    _pulls(engine, lake, api).plans()
    assert len([j for j in listing_backfills() if j.status is JobStatus.QUEUED]) == len(queued)

    # the history pull downloads the newly bound package's files
    await pulls.handlers()[JobKind.BACKFILL](_job("stats_installs", JobKind.BACKFILL))
    assert f"stats/installs/installs_{POCKET_SKY}_202601_country.csv" in _objects(lake)


async def test_an_unbound_packages_lake_files_are_kept(engine: Engine, data_dir: Path) -> None:
    store = ProjectStore(engine)
    store.bind(PROJECT, CONNECTION, "store_app", MAGIC_WEATHER)
    store.bind(OTHER, CONNECTION, "store_app", POCKET_SKY)
    developer = play_fake.docs_sample()
    lake, api = data_dir / "lake", _api(developer)
    pulls = _pulls(engine, lake, api)
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    sky = f"stats/installs/installs_{POCKET_SKY}_202601_country.csv"
    before = [r for r in LakeIndex.read(lake).pulls if (r.source_revision or "").startswith(sky + "@")]
    assert len(before) == 1

    assert store.unbind(OTHER, CONNECTION, "store_app", POCKET_SKY)
    developer.put(sky, developer.objects[sky].data + b"\x00\x00")  # Google rewrites the file
    seen = len(_downloaded(api))
    await pulls.handlers()[JobKind.PULL](_job("stats_installs"))
    assert len(_downloaded(api)) == seen  # the unbound app's new generation is not downloaded
    after = [r for r in LakeIndex.read(lake).pulls if (r.source_revision or "").startswith(sky + "@")]
    assert after == before  # its file stays in the lake and in the manifest (U-04)
    assert all(f.absolute(lake).exists() for r in after for f in r.files)
