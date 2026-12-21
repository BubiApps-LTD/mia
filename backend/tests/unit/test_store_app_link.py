# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.02: ``link.store_app``, store app discovery candidates and their confirmation.

The App Store Connect team app list and a Google Play report go into the lake the way their connectors
write them; the app registry of ``state.sqlite`` gives the store keys. A store app whose Apple ID, reported
bundle ID or package name a registered app has exactly is a ``candidate``: it gets no project until the user
confirms it on the panel's Unassigned page, which writes a ``store_app`` binding. An app picked through a
store connection is ``confirmed`` right away. Keys that differ in any character, or only share the app's
name, never match (V-07).
"""

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.app_store_connect.connector import APPS_SCHEMA
from mia.connectors.google_play.vitals import VITALS_SCHEMA
from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeWriter, PullMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from tests._admin_setup import setup_code
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
WEATHER, SKY = "prj-weather", "prj-sky"
WEATHER_IOS, WEATHER_ANDROID, WEATHER_LITE = "app-weather-ios", "app-weather-android", "app-weather-lite"
SKY_IOS, SKY_WATCH = "app-sky-ios", "app-sky-watch"
ADAM_WEATHER, ADAM_SKY, ADAM_NEAR, ADAM_BOTH = "1500000001", "1500000003", "1500000005", "1500000007"
BUNDLE_WEATHER = "com.example.magicweather.ios"
PKG_WEATHER, PKG_PRO = "com.example.magicweather", "com.example.magicweather.pro"
ASC, PLAY = "app_store_connect-acc", "google_play-acc"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _filled(schema: pa.Schema, row: Mapping[str, Any]) -> dict[str, Any]:
    return {f.name: row.get(f.name) for f in schema}


def snapshot(
    writer: LakeWriter, source: str, stream: str, schema: pa.Schema, rows: Sequence[Mapping[str, Any]]
) -> None:
    meta = PullMeta(source=source, stream=stream, account_id=f"{source}-acc", api_version="v1")
    batch = pa.RecordBatch.from_pylist([_filled(schema, r) for r in rows], schema=schema)
    writer.write_pull(meta, schema, [batch])


def write_store_apps(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock())
    snapshot(writer, "app_store_connect", "apps", APPS_SCHEMA, [
        # registered by bundle ID only: the bundle ID the list reports makes it a candidate
        {"app_id": ADAM_WEATHER, "bundle_id": BUNDLE_WEATHER, "name": "MagicWeather"},
        # picked through the store connection: already bound
        {"app_id": ADAM_SKY, "bundle_id": "com.example.pocketsky", "name": "PocketSky"},
        # the registered app's name, its bundle ID in another case: never a match
        {"app_id": ADAM_NEAR, "bundle_id": "Com.Example.MagicWeather.iOS", "name": "MagicWeather"},
        # its Apple ID is one registered app's, its bundle ID another's
        {"app_id": ADAM_BOTH, "bundle_id": "com.example.pocketsky.watch", "name": "Both"},
    ])  # fmt: skip
    vitals = {
        "source_date": date(2026, 1, 5), "source_tz": "America/Los_Angeles",
        "metric_set": "crashRateMetricSet", "aggregation_period": "DAILY", "dimensions_json": "{}",
        "metric": "crashRate", "value": "0.01",
    }  # fmt: skip
    snapshot(writer, "google_play", "vitals_daily", VITALS_SCHEMA, [
        {**vitals, "package_name": PKG_WEATHER},
        {**vitals, "package_name": PKG_PRO},
    ])  # fmt: skip


def registry(store: ProjectStore) -> None:
    store.create_project("MagicWeather", project_id=WEATHER)
    store.create_project("PocketSky", project_id=SKY)
    store.add_connection("conn-asc", source="app_store_connect", level="account", display_name="ASC")
    store.add_connection("conn-play", source="google_play", level="account", display_name="Play")
    store.add_app(WEATHER, platform="ios", name="MagicWeather", bundle_id=BUNDLE_WEATHER,
                  app_id=WEATHER_IOS)  # fmt: skip
    store.add_app(WEATHER, platform="android", name="MagicWeather", package_name=PKG_WEATHER,
                  app_id=WEATHER_ANDROID)  # fmt: skip
    store.add_app(WEATHER, platform="ios", name="Lite", bundle_id="com.example.lite",
                  apple_adam_id=ADAM_BOTH, app_id=WEATHER_LITE)  # fmt: skip
    store.add_app(SKY, platform="ios", name="PocketSky", bundle_id="com.example.pocketsky",
                  apple_adam_id=ADAM_SKY, connection_id="conn-asc", app_id=SKY_IOS)  # fmt: skip
    store.add_app(SKY, platform="ios", name="PocketSky Watch", bundle_id="com.example.pocketsky.watch",
                  app_id=SKY_WATCH)  # fmt: skip


def build(folder: Path, snapshot_: ProjectSnapshot) -> Path:
    target = folder / WAREHOUSE_FILE
    rebuild_warehouse(
        folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot_
    )
    return target


def link_rows(target: Path) -> dict[tuple[str, str], tuple[Any, ...]]:
    with duckdb.connect(str(target), read_only=True) as conn:
        rows = conn.execute(
            "SELECT source, store_app_ref, account_id, store_key_type, matched_app_id, app_id, project_id,"
            " method, status FROM link.store_app"
        ).fetchall()
    return {(r[0], r[1]): tuple(r[2:]) for r in rows}


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        registry(ProjectStore(c.app.state.state_engine))  # type: ignore[attr-defined]
        write_store_apps(data_dir / "lake")
        yield c


def _rebuild(client: TestClient, folder: Path) -> Path:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    target = build(folder, ProjectStore(engine).snapshot())
    publish_warehouse(target, folder, GenerationStore(engine))
    return target


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def test_discovered_store_apps_are_candidates_until_confirmed(client: TestClient, data_dir: Path) -> None:
    target = _rebuild(client, data_dir)
    assert link_rows(target) == {
        ("app_store_connect", ADAM_WEATHER): (ASC, "adam_id", WEATHER_IOS, None, None, None, "candidate"),
        ("app_store_connect", ADAM_SKY): (ASC, "adam_id", SKY_IOS, SKY_IOS, SKY, "manual", "confirmed"),
        ("app_store_connect", ADAM_NEAR): (ASC, "adam_id", None, None, None, None, "unmatched"),
        ("app_store_connect", ADAM_BOTH): (ASC, "adam_id", None, None, None, None, "ambiguous"),
        ("google_play", PKG_WEATHER): (PLAY, "package_name", WEATHER_ANDROID, None, None, None, "candidate"),
        ("google_play", PKG_PRO): (PLAY, "package_name", None, None, None, None, "unmatched"),
    }
    with duckdb.connect(str(target), read_only=True) as conn:
        # a candidate carries no project into the store facts until it is confirmed (U-09)
        assert conn.execute("SELECT DISTINCT project_id FROM core.store_vitals_daily").fetchall() == [(None,)]

    body = client.get("/api/unassigned").json()
    listed = {
        (a["source"], a["value"]): (a["reason"], a["name"], a["suggested_project_id"], a["suggested_app_id"])
        for a in body["store_apps"]
    }
    assert listed == {
        ("app_store_connect", ADAM_WEATHER): ("candidate", "MagicWeather", WEATHER, WEATHER_IOS),
        ("app_store_connect", ADAM_NEAR): ("unmatched", "MagicWeather", None, None),
        ("app_store_connect", ADAM_BOTH): ("ambiguous", "Both", None, None),
        ("google_play", PKG_WEATHER): ("candidate", None, WEATHER, WEATHER_ANDROID),
        ("google_play", PKG_PRO): ("unmatched", None, None, None),
    }

    # manual confirmation in the panel: one click assigns the suggested project
    for connection_id, value in (("conn-asc", ADAM_WEATHER), ("conn-play", PKG_WEATHER)):
        confirm = {"kind": "store_app", "connection_id": connection_id, "value": value, "project_id": WEATHER}
        assert client.post("/api/unassigned/assign", json=confirm, headers=_csrf(client)).status_code == 200
    target = _rebuild(client, data_dir)
    rows = link_rows(target)
    assert rows[("app_store_connect", ADAM_WEATHER)] == (
        ASC, "adam_id", WEATHER_IOS, WEATHER_IOS, WEATHER, "manual", "confirmed",
    )  # fmt: skip
    assert rows[("google_play", PKG_WEATHER)][-4:] == (WEATHER_ANDROID, WEATHER, "manual", "confirmed")
    with duckdb.connect(str(target), read_only=True) as conn:
        assert conn.execute(
            "SELECT store_app_ref, project_id FROM core.store_vitals_daily ORDER BY 1"
        ).fetchall() == [(PKG_WEATHER, WEATHER), (PKG_PRO, None)]
    values = {a["value"] for a in client.get("/api/unassigned").json()["store_apps"]}
    assert values == {ADAM_NEAR, ADAM_BOTH, PKG_PRO}


def test_a_store_app_bound_to_another_project_keeps_no_app_id(client: TestClient, data_dir: Path) -> None:
    """Assigning an unregistered store app by hand gives it the project, never an app it does not match."""
    confirm = {"kind": "store_app", "connection_id": "conn-play", "value": PKG_PRO, "project_id": SKY}
    assert client.post("/api/unassigned/assign", json=confirm, headers=_csrf(client)).status_code == 200
    rows = link_rows(_rebuild(client, data_dir))
    assert rows[("google_play", PKG_PRO)] == (PLAY, "package_name", None, None, SKY, "manual", "confirmed")


def test_matching_is_exact_on_the_store_reported_keys_only(tmp_path: Path) -> None:
    """V-07: no probabilistic matching. A bundle ID in another case or a shared app name never matches;
    removing the registered app turns its candidate into unmatched."""
    from mia.state import open_state

    write_store_apps(tmp_path / "lake")
    store = ProjectStore(open_state(tmp_path / "state.sqlite"))
    registry(store)
    rows = link_rows(build(tmp_path, store.snapshot()))
    assert rows[("app_store_connect", ADAM_NEAR)][-1] == "unmatched"  # same name, bundle ID case differs
    assert rows[("google_play", PKG_PRO)][-1] == "unmatched"  # the registered package name plus a suffix
    store.remove_app(WEATHER, WEATHER_IOS)
    store.remove_app(WEATHER, WEATHER_ANDROID)
    rows = link_rows(build(tmp_path, store.snapshot()))
    assert rows[("app_store_connect", ADAM_WEATHER)][-1] == "unmatched"
    assert rows[("google_play", PKG_WEATHER)][-1] == "unmatched"
    assert rows[("app_store_connect", ADAM_SKY)][-1] == "confirmed"  # its binding still stands
