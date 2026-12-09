# SPDX-License-Identifier: AGPL-3.0-only

"""P14.04: an app on a shared store account that no project binds never holds, fails or leaks into a project
(docs/connectors/google-play.md, docs/connectors/app-store-connect.md).

- The per-app time-series and review streams (Play ``vitals_daily``, ``voided_purchases``, ``reviews``; ASC
  ``analytics_*`` and ``customer_reviews``) read only the apps ``scope`` binds; with nothing bound they read
  nothing. A call without ``scope`` (dev record, live check) still reads every app.
- The snapshot streams stay account-wide (hist reads a snapshot as the whole account), but an app bound to no
  project that fails is left out like an app out of reach: the snapshot is complete and nothing is held (with
  no app read at all it is written incomplete, never published; review r2). A
  bound app's failure keeps stopping the snapshot stream (P11.40, P11.60); a bound app's analytics failure is
  named in a warning and never stops the other bound apps' analytics (review r2).
- With nothing bound, the scheduler does not plan the per-app streams; binding a second app queues the
  history of the day-window per-app stream (Play vitals) again.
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
from mia.connectors.base import PermissionMissing, make_client
from mia.connectors.base.scope import PullScope
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.connectors.google_play.fake import MAGIC_WEATHER, POCKET_SKY, FakeGooglePlayApi
from mia.connectors.pulls import ConnectionPulls
from mia.lake.manifest import LakeIndex, PullRecord
from mia.lake.writer import LakeWriter
from mia.scheduler import Job, JobKind, JobQueue
from mia.state import open_state, state_path
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.vault import Secret, Vault, load_master_key

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
PLAY_KEY = play_fake.docs_key()
ASC_KEY = asc_fake.docs_key()

PKG_A = MAGIC_WEATHER  # bound
PKG_C = POCKET_SKY  # bound to no project, healthy
PKG_X = "com.example.unboundbroken"  # bound to no project, answers an optional 403 everywhere
APP_A = "1584931234"  # bound (MagicWeather)
APP_C = "1601234567"  # bound to no project, healthy (PocketSky)
APP_X = "999"  # bound to no project, answers an optional 403
PER_APP_PLAY = ("vitals_daily", "voided_purchases", "reviews")


def _play_api() -> FakeGooglePlayApi:
    dev = play_fake.docs_sample()
    dev.apps.append({"name": f"apps/{PKG_X}", "packageName": PKG_X, "displayName": "Broken"})
    return FakeGooglePlayApi(
        developer=dev,
        public_key=PLAY_KEY.public_key(),
        forbidden_for={PKG_X: frozenset({"edits", "monetization", "reviews", "voidedpurchases"})},
    )


def _play(api: FakeGooglePlayApi) -> GooglePlayConnector:
    return GooglePlayConnector(play_fake.docs_credential(PLAY_KEY), transport=api, now=lambda: NOW)


def _rows(lake: Path, records: list[PullRecord]) -> list[dict[str, Any]]:
    return [row for r in records for f in r.files for row in pq.read_table(lake / f.path).to_pylist()]


def _asked(seen: list[str], *apps: str) -> set[str]:
    return {a for a in apps for url in seen if a in url}


@pytest.mark.parametrize("stream", PER_APP_PLAY)
async def test_play_per_app_streams_read_only_the_bound_app(tmp_path: Path, stream: str) -> None:
    api = _play_api()
    connector = _play(api)
    records = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        date(2026, 1, 5), date(2026, 1, 6), scope=PullScope({"store_app": (PKG_A,)}),
    )  # fmt: skip
    assert _asked(api.seen, PKG_C, PKG_X) == set()  # the unbound apps are never requested
    assert _asked(api.seen, PKG_A) == {PKG_A}
    assert {row.get("package_name") for row in _rows(tmp_path, records)} <= {PKG_A}
    assert {r.store_app_ref for r in records} <= {PKG_A}


@pytest.mark.parametrize("stream", PER_APP_PLAY)
async def test_play_per_app_streams_read_nothing_with_nothing_bound(tmp_path: Path, stream: str) -> None:
    api = _play_api()
    connector = _play(api)
    records = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        date(2026, 1, 5), date(2026, 1, 6), scope=PullScope({}),
    )  # fmt: skip
    assert records == []
    assert not any("androidpublisher" in u or "playdeveloperreporting" in u for u in api.seen)


@pytest.mark.parametrize("stream", ["releases", "base_plan_prices"])
async def test_play_snapshot_ignores_an_unbound_apps_failure(tmp_path: Path, stream: str) -> None:
    api = _play_api()
    connector = _play(api)
    # no exception: the job ends done and the stream is never held
    [record] = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        NOW.date(), NOW.date(), scope=PullScope({"store_app": (PKG_A,)}),
    )  # fmt: skip
    assert record.complete  # published: the snapshot still covers the account (hist)
    packages = {row["package_name"] for row in _rows(tmp_path, [record])}
    assert PKG_X not in packages
    if stream == "releases":
        assert packages == {PKG_A, PKG_C}  # account-wide


async def test_play_snapshot_still_stops_for_a_bound_apps_failure(tmp_path: Path) -> None:
    api = _play_api()
    connector = _play(api)
    with pytest.raises(PermissionMissing, match=PKG_X):
        await connector.pull_stream_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), "releases",
            NOW.date(), NOW.date(), scope=PullScope({"store_app": (PKG_A, PKG_X)}),
        )  # fmt: skip
    [record] = LakeIndex.read(tmp_path).pulls
    assert not record.complete


def _asc_api() -> asc_fake.FakeAppStoreConnectApi:
    team = asc_fake.docs_sample()
    team.apps.append({"id": APP_X, "name": "Broken", "bundleId": "com.example.broken", "sku": "BR",
                      "primaryLocale": "en-US"})  # fmt: skip
    for app in team.apps:
        team.reviews.setdefault(app["id"], [])
    return asc_fake.FakeAppStoreConnectApi(
        team=team,
        public_key=ASC_KEY.public_key(),
        forbidden_for={APP_X: frozenset({"customerReviews", "analyticsReportRequests", "builds"})},
    )


def _asc(api: asc_fake.FakeAppStoreConnectApi) -> AppStoreConnectConnector:
    return AppStoreConnectConnector(asc_fake.docs_credential(ASC_KEY), transport=api, now=lambda: NOW)


@pytest.mark.parametrize("stream", ["analytics_downloads_daily", "customer_reviews"])
async def test_asc_per_app_streams_read_only_the_bound_app(tmp_path: Path, stream: str) -> None:
    api = _asc_api()
    connector = _asc(api)
    records = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        date(2026, 1, 5), date(2026, 1, 6), scope=PullScope({"store_app": (APP_A,)}),
    )  # fmt: skip
    assert _asked(api.seen, f"/apps/{APP_C}", f"/apps/{APP_X}") == set()
    assert _asked(api.seen, f"/apps/{APP_A}") == {f"/apps/{APP_A}"}
    assert {r.store_app_ref for r in records} <= {APP_A, None}
    nothing = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        date(2026, 1, 5), date(2026, 1, 6), scope=PullScope({}),
    )  # fmt: skip
    assert nothing == []


async def test_asc_snapshot_ignores_an_unbound_apps_failure(tmp_path: Path) -> None:
    api = _asc_api()
    connector = _asc(api)
    [record] = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), "builds",
        NOW.date(), NOW.date(), scope=PullScope({"store_app": (APP_A,)}),
    )  # fmt: skip
    assert record.complete
    with pytest.raises(PermissionMissing, match=APP_X):  # a bound app's failure still stops the stream
        await connector.pull_stream_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path / "b", clock=lambda: NOW),
            "builds", NOW.date(), NOW.date(), scope=PullScope({"store_app": (APP_A, APP_X)}),
        )  # fmt: skip


# --- P14 review r1: nothing bound, a stale bound app ------------------------------------------------------


@pytest.mark.parametrize("stream", ["releases", "base_plan_prices"])
async def test_play_snapshot_with_nothing_bound_is_never_held_by_unbound_failures(
    tmp_path: Path, stream: str, caplog: pytest.LogCaptureFixture
) -> None:
    """P14.04 (b): with no app bound, every app is unbound; their failures never stop (hold) the stream.
    Review r2: when no app of the account could be read, the snapshot is written incomplete (never published,
    so hist keeps the last good versions) and the failure is named in a warning."""
    dev = play_fake.docs_sample()
    denied = frozenset({"edits", "monetization", "reviews", "voidedpurchases"})
    api = FakeGooglePlayApi(
        developer=dev,
        public_key=PLAY_KEY.public_key(),
        forbidden_for={a["packageName"]: denied for a in dev.apps},
    )
    connector = _play(api)
    [record] = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), stream,
        NOW.date(), NOW.date(), scope=PullScope({}),
    )  # fmt: skip
    assert not record.complete
    assert any("no app" in r.getMessage() and stream in r.getMessage() for r in caplog.records)


async def test_asc_snapshot_with_nothing_bound_is_never_held_by_unbound_failures(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    team = asc_fake.docs_sample()
    api = asc_fake.FakeAppStoreConnectApi(
        team=team,
        public_key=ASC_KEY.public_key(),
        forbidden_for={str(a["id"]): frozenset({"builds"}) for a in team.apps},
    )
    connector = _asc(api)
    [record] = await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(tmp_path, clock=lambda: NOW), "builds",
        NOW.date(), NOW.date(), scope=PullScope({}),
    )  # fmt: skip
    assert not record.complete  # review r2: nothing read, never published as an empty account
    assert any("no app" in r.getMessage() and "builds" in r.getMessage() for r in caplog.records)


async def test_asc_analytics_reads_every_bound_app_despite_one_stale_binding(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A bound app whose analytics read fails (moved off the team, role missing) is isolated: the other bound
    apps' analytics are written and the failing app is named in a structured warning. The pull does not stop
    (review r2: a stop held the stream, so the healthy apps went stale from the next night on)."""
    api = _asc_api()
    connector = _asc(api)
    stale = "1000000000"  # sorts before APP_A; a binding of an app no longer on the team
    api.forbidden_for = {**api.forbidden_for, stale: frozenset({"analyticsReportRequests"})}
    lake = tmp_path / "lake"
    await connector.pull_stream_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(lake, clock=lambda: NOW),
        "analytics_downloads_daily", date(2026, 1, 5), date(2026, 1, 6),
        scope=PullScope({"store_app": (stale, APP_A)}),
    )  # fmt: skip
    [warned] = [r for r in caplog.records if getattr(r, "skipped_apps", None)]
    assert warned.__dict__["skipped_apps"] == (stale,)
    assert "1 of 2 app(s) skipped" in warned.getMessage()
    assert _asked(api.seen, f"/apps/{APP_A}") == {f"/apps/{APP_A}"}  # the healthy bound app was read


# --- the scheduler ---------------------------------------------------------------------------------------

PROJECT = "pilot"
OTHER = "other"
CONNECTION = "conn-play"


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


def _pulls(engine: Engine, lake: Path) -> ConnectionPulls:
    credential = play_fake.docs_credential(PLAY_KEY)
    shipped = GooglePlayConnector()
    return ConnectionPulls(
        engine, lake, lambda _: credential, lambda: {shipped.spec.id: shipped}, transport=_play_api(),
        clock=lambda: NOW,
    )  # fmt: skip


def test_per_app_streams_wait_for_a_binding_and_a_new_app_gets_its_vitals_history(
    engine: Engine, data_dir: Path
) -> None:
    pulls = _pulls(engine, data_dir / "lake")
    planned = {p.stream for p in pulls.plans()}
    assert not planned & set(PER_APP_PLAY)  # nothing bound: never planned
    assert {"releases", "base_plan_prices", "sales_reports"} <= planned

    store = ProjectStore(engine)
    store.bind(PROJECT, CONNECTION, "store_app", PKG_A)
    assert set(PER_APP_PLAY) <= {p.stream for p in pulls.plans()}
    queue = JobQueue(engine)

    def vitals_history() -> list[Job]:
        return [j for j in queue.jobs(kind=JobKind.BACKFILL) if j.stream == "vitals_daily"]

    first = vitals_history()
    assert first
    for job in first:  # the first app's history ran
        assert queue.claim(job.job_id, NOW)
        queue.complete(job.job_id, NOW)

    store.bind(OTHER, CONNECTION, "store_app", PKG_C)
    pulls.plans()
    again = [j for j in vitals_history() if j.job_id not in {f.job_id for f in first}]
    assert again  # the newly bound app's vitals history is queued
    pulls.plans()
    _pulls(engine, data_dir / "lake").plans()  # a later tick or a restart queues nothing more
    assert len([j for j in vitals_history() if j.job_id not in {f.job_id for f in first}]) == len(again)
