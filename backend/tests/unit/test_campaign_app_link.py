# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.01: ``link.campaign_app``, the automatic campaign → app → project assignment.

Campaign snapshots of the four ad networks go into the lake the way their connectors write them; the app
registry of ``state.sqlite`` gives the store keys. Each campaign is assigned automatically through the key
its network reports for the promoted app (Google Ads ``app_id``, Meta store URL, Apple Ads
``promotedObjectId`` of an ``APPSTORE_APP`` campaign, TikTok ``app_id`` through the advertiser's app list);
other promotion types are stored as ``unsupported``, campaigns without an app as ``no_app``, keys no app has
as ``unmatched``. A manual binding overrides the automatic assignment. The match is exact equality on the
reported store key: a near miss (case, prefix, the app's name) never matches (V-07). The Unassigned page
lists the campaigns without a project with their reason.
"""

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.apple_ads.entities import CAMPAIGNS_SCHEMA as APPLE_CAMPAIGNS
from mia.connectors.google_ads.gaql import CAMPAIGNS_SCHEMA as GOOGLE_CAMPAIGNS
from mia.connectors.meta_ads.entities import ADSETS_SCHEMA as META_ADSETS
from mia.connectors.meta_ads.entities import CAMPAIGNS_SCHEMA as META_CAMPAIGNS
from mia.connectors.tiktok_ads.entities import APPS_SCHEMA as TIKTOK_APPS
from mia.connectors.tiktok_ads.entities import CAMPAIGNS_SCHEMA as TIKTOK_CAMPAIGNS
from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeWriter, PullMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
WEATHER, SKY = "prj-weather", "prj-sky"
WEATHER_IOS, WEATHER_ANDROID, SKY_IOS = "app-weather-ios", "app-weather-android", "app-sky-ios"
ADAM_WEATHER, ADAM_SKY = "1500000001", "1500000003"
PKG_WEATHER = "com.example.magicweather"
APPLE_URL = f"https://apps.apple.com/us/app/magicweather/id{ADAM_WEATHER}"
PLAY_URL = f"https://play.google.com/store/apps/details?id={PKG_WEATHER}&hl=en"
TIKTOK_IOS, TIKTOK_ANDROID, TIKTOK_UNKNOWN = (
    "7200000000000000001",
    "7200000000000000002",
    "7200000000000000009",
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _filled(schema: pa.Schema, row: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in schema:
        if f.name in row:
            out[f.name] = row[f.name]
        elif f.nullable:
            out[f.name] = None
        else:
            out[f.name] = "[]" if f.name.endswith("s_json") else "{}"
    return out


def snapshot(
    writer: LakeWriter, source: str, stream: str, schema: pa.Schema, rows: Sequence[Mapping[str, Any]]
) -> None:
    meta = PullMeta(source=source, stream=stream, account_id=f"{source}-acc", api_version="v1")
    batch = pa.RecordBatch.from_pylist([_filled(schema, r) for r in rows], schema=schema)
    writer.write_pull(meta, schema, [batch])


def write_campaigns(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock())
    snapshot(writer, "google_ads", "campaigns", GOOGLE_CAMPAIGNS, [
        {"campaign_id": "g-ios", "campaign_name": "MW iOS", "promoted_app_ref": ADAM_WEATHER,
         "app_store": "APPLE_APP_STORE"},
        {"campaign_id": "g-android", "campaign_name": "MW Android", "promoted_app_ref": PKG_WEATHER,
         "app_store": "GOOGLE_APP_STORE"},
        {"campaign_id": "g-nostore", "campaign_name": "Sky", "promoted_app_ref": ADAM_SKY},
        {"campaign_id": "g-case", "campaign_name": "Near miss",
         "promoted_app_ref": "Com.Example.MagicWeather", "app_store": "GOOGLE_APP_STORE"},
        {"campaign_id": "g-unknown", "campaign_name": "Other app", "promoted_app_ref": "com.example.other",
         "app_store": "GOOGLE_APP_STORE"},
        {"campaign_id": "g-moved", "campaign_name": "MW iOS moved", "promoted_app_ref": ADAM_WEATHER,
         "app_store": "APPLE_APP_STORE"},
    ])  # fmt: skip
    snapshot(writer, "meta_ads", "campaigns", META_CAMPAIGNS, [
        {"campaign_id": "m-ios", "campaign_name": "MW iOS", "promoted_app_ref": APPLE_URL},
        {"campaign_id": "m-adsets", "campaign_name": "MW Android by ad sets"},
        {"campaign_id": "m-mixed", "campaign_name": "Two apps by ad sets"},
        {"campaign_id": "m-web", "campaign_name": "Website traffic"},
        {"campaign_id": "m-other-store", "campaign_name": "Other store",
         "promoted_app_ref": "https://www.amazon.com/gp/product/B000000001"},
        {"campaign_id": "m-prefix", "campaign_name": "MagicWeather",
         "promoted_app_ref": f"https://apps.apple.com/app/id{ADAM_WEATHER}1"},
    ])  # fmt: skip
    snapshot(writer, "meta_ads", "adsets", META_ADSETS, [
        {"adset_id": "ma-1", "campaign_id": "m-adsets", "promoted_app_ref": PLAY_URL},
        {"adset_id": "ma-2", "campaign_id": "m-adsets", "promoted_app_ref": PLAY_URL},
        {"adset_id": "ma-3", "campaign_id": "m-mixed", "promoted_app_ref": PLAY_URL},
        {"adset_id": "ma-4", "campaign_id": "m-mixed", "promoted_app_ref": APPLE_URL},
    ])  # fmt: skip
    snapshot(writer, "apple_ads", "campaigns", APPLE_CAMPAIGNS, [
        {"campaign_id": "a-sky", "campaign_name": "Sky search", "promoted_app_ref": ADAM_SKY,
         "config_json": '{"adamId": 1500000003}'},
        {"campaign_id": "a-typed", "campaign_name": "Weather typed", "promoted_app_ref": ADAM_WEATHER,
         "config_json": '{"promotedObjectType": "APPSTORE_APP", "promotedObjectId": "1500000001"}'},
        {"campaign_id": "a-maps", "campaign_name": "Maps brand",
         "config_json": '{"promotedObjectType": "APPLE_MAPS_BRAND", "promotedObjectId": "8800000001"}'},
    ])  # fmt: skip
    snapshot(writer, "tiktok_ads", "campaigns", TIKTOK_CAMPAIGNS, [
        {"campaign_id": "t-ios", "campaign_name": "MW iOS", "promoted_app_ref": TIKTOK_IOS},
        {"campaign_id": "t-android", "campaign_name": "MW Android", "promoted_app_ref": TIKTOK_ANDROID},
        {"campaign_id": "t-unknown", "campaign_name": "Not in the app list",
         "promoted_app_ref": TIKTOK_UNKNOWN},
        {"campaign_id": "t-web", "campaign_name": "Site traffic"},
    ])  # fmt: skip
    snapshot(writer, "tiktok_ads", "apps", TIKTOK_APPS, [
        {"tiktok_app_id": TIKTOK_IOS, "app_name": "MagicWeather", "platform": "IOS",
         "download_url": APPLE_URL},
        {"tiktok_app_id": TIKTOK_ANDROID, "app_name": "MagicWeather", "platform": "ANDROID",
         "package_name": PKG_WEATHER},
    ])  # fmt: skip


def registry(store: ProjectStore) -> None:
    store.create_project("MagicWeather", project_id=WEATHER)
    store.create_project("PocketSky", project_id=SKY)
    store.add_app(WEATHER, platform="ios", name="MagicWeather", bundle_id="com.example.magicweather.ios",
                  apple_adam_id=ADAM_WEATHER, app_id=WEATHER_IOS)  # fmt: skip
    store.add_app(WEATHER, platform="android", name="MagicWeather", package_name=PKG_WEATHER,
                  app_id=WEATHER_ANDROID)  # fmt: skip
    store.add_app(SKY, platform="ios", name="PocketSky", bundle_id="com.example.pocketsky",
                  apple_adam_id=ADAM_SKY, app_id=SKY_IOS)  # fmt: skip
    for source in ("google_ads", "meta_ads", "apple_ads", "tiktok_ads"):
        store.add_connection(f"conn-{source}", source=source, level="account", display_name=source)


def build(folder: Path, snapshot_: ProjectSnapshot) -> Path:
    target = folder / WAREHOUSE_FILE
    rebuild_warehouse(
        folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot_
    )
    return target


def link_rows(target: Path) -> dict[tuple[str, str], tuple[Any, ...]]:
    with duckdb.connect(str(target), read_only=True) as conn:
        rows = conn.execute(
            "SELECT platform, campaign_id, store_key_type, store_key, app_id, project_id, method, status "
            "FROM link.campaign_app"
        ).fetchall()
    return {(r[0], r[1]): tuple(r[2:]) for r in rows}


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        registry(ProjectStore(c.app.state.state_engine))  # type: ignore[attr-defined]
        write_campaigns(data_dir / "lake")
        yield c


def _rebuild(client: TestClient, folder: Path) -> Path:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    target = build(folder, ProjectStore(engine).snapshot())
    publish_warehouse(target, folder, GenerationStore(engine))
    return target


def test_campaigns_are_assigned_through_the_key_their_network_reports(
    client: TestClient, data_dir: Path
) -> None:
    rows = link_rows(_rebuild(client, data_dir))
    assert rows == {
        # Google Ads app_id: App Store ID or package name by app_store; without app_store either
        ("google_ads", "g-ios"): ("adam_id", ADAM_WEATHER, WEATHER_IOS, WEATHER, "auto", "assigned"),
        ("google_ads", "g-android"): (
            "package_name",
            PKG_WEATHER,
            WEATHER_ANDROID,
            WEATHER,
            "auto",
            "assigned",
        ),
        ("google_ads", "g-nostore"): ("any", ADAM_SKY, SKY_IOS, SKY, "auto", "assigned"),
        ("google_ads", "g-case"): ("package_name", "Com.Example.MagicWeather", None, None, None, "unmatched"),
        ("google_ads", "g-unknown"): ("package_name", "com.example.other", None, None, None, "unmatched"),
        ("google_ads", "g-moved"): ("adam_id", ADAM_WEATHER, WEATHER_IOS, WEATHER, "auto", "assigned"),
        # Meta store URL: the campaign's own, else the one URL of its ad sets
        ("meta_ads", "m-ios"): ("adam_id", ADAM_WEATHER, WEATHER_IOS, WEATHER, "auto", "assigned"),
        ("meta_ads", "m-adsets"): ("package_name", PKG_WEATHER, WEATHER_ANDROID, WEATHER, "auto", "assigned"),
        ("meta_ads", "m-mixed"): (None, None, None, None, None, "no_app"),
        ("meta_ads", "m-web"): (None, None, None, None, None, "no_app"),
        ("meta_ads", "m-other-store"): (None, None, None, None, None, "unsupported"),
        ("meta_ads", "m-prefix"): ("adam_id", f"{ADAM_WEATHER}1", None, None, None, "unmatched"),
        # Apple Ads promotedObjectId of APPSTORE_APP campaigns (adamId when the type is not reported)
        ("apple_ads", "a-sky"): ("adam_id", ADAM_SKY, SKY_IOS, SKY, "auto", "assigned"),
        ("apple_ads", "a-typed"): ("adam_id", ADAM_WEATHER, WEATHER_IOS, WEATHER, "auto", "assigned"),
        ("apple_ads", "a-maps"): (None, None, None, None, None, "unsupported"),
        # TikTok app_id through the advertiser's app list
        ("tiktok_ads", "t-ios"): ("adam_id", ADAM_WEATHER, WEATHER_IOS, WEATHER, "auto", "assigned"),
        ("tiktok_ads", "t-android"): (
            "package_name",
            PKG_WEATHER,
            WEATHER_ANDROID,
            WEATHER,
            "auto",
            "assigned",
        ),
        ("tiktok_ads", "t-unknown"): (None, None, None, None, None, "unmatched"),
        ("tiktok_ads", "t-web"): (None, None, None, None, None, "no_app"),
    }
    with duckdb.connect(str(data_dir / WAREHOUSE_FILE), read_only=True) as conn:
        # fact and entity models take the project from the link (U-09)
        assert conn.execute(
            "SELECT platform, campaign_id, project_id FROM core.ad_campaigns "
            "WHERE campaign_id IN ('g-ios', 'a-sky', 'm-web') ORDER BY 2"
        ).fetchall() == [
            ("apple_ads", "a-sky", SKY),
            ("google_ads", "g-ios", WEATHER),
            ("meta_ads", "m-web", None),
        ]


def test_matching_is_exact_on_the_reported_store_key_only(data_dir: Path, tmp_path: Path) -> None:
    """V-07: no probabilistic matching. Keys that differ by case, by a digit, or only share the app's name
    never match; removing the app from the registry leaves its campaigns unmatched."""
    from mia.state import open_state

    write_campaigns(tmp_path / "lake")
    store = ProjectStore(open_state(tmp_path / "state.sqlite"))
    registry(store)
    rows = link_rows(build(tmp_path, store.snapshot()))
    assert rows[("google_ads", "g-case")][-1] == "unmatched"  # case differs from the package name
    assert rows[("meta_ads", "m-prefix")][-1] == "unmatched"  # App Store ID plus a digit; name is the app's
    store.remove_app(WEATHER, WEATHER_IOS)
    rows = link_rows(build(tmp_path, store.snapshot()))
    assert rows[("google_ads", "g-ios")] == ("adam_id", ADAM_WEATHER, None, None, None, "unmatched")
    assert rows[("tiktok_ads", "t-ios")][-1] == "unmatched"
    assert rows[("google_ads", "g-android")][-1] == "assigned"  # the Android app is still registered


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def test_unassigned_lists_reasons_and_a_manual_assignment_overrides_and_persists(
    client: TestClient, data_dir: Path
) -> None:
    _rebuild(client, data_dir)
    body = client.get("/api/unassigned").json()
    reasons = {(c["source"], c["value"]): (c["reason"], c["promoted_app_ref"]) for c in body["campaigns"]}
    assert reasons == {
        ("google_ads", "g-case"): ("unmatched", "Com.Example.MagicWeather"),
        ("google_ads", "g-unknown"): ("unmatched", "com.example.other"),
        ("meta_ads", "m-mixed"): ("no_app", None),
        ("meta_ads", "m-web"): ("no_app", None),
        ("meta_ads", "m-other-store"): ("unsupported", "https://www.amazon.com/gp/product/B000000001"),
        ("meta_ads", "m-prefix"): ("unmatched", f"https://apps.apple.com/app/id{ADAM_WEATHER}1"),
        ("apple_ads", "a-maps"): ("unsupported", "8800000001"),
        ("tiktok_ads", "t-unknown"): ("unmatched", TIKTOK_UNKNOWN),
        ("tiktok_ads", "t-web"): ("no_app", None),
    }

    def assign(connection_id: str, value: str, project_id: str) -> None:
        body = {"kind": "campaign", "connection_id": connection_id, "value": value, "project_id": project_id}
        assert client.post("/api/unassigned/assign", json=body, headers=_csrf(client)).status_code == 200

    # an unsupported campaign is assigned by hand; an automatically assigned one is moved by hand
    assign("conn-apple_ads", "a-maps", SKY)
    assign("conn-google_ads", "g-moved", SKY)
    rows = link_rows(_rebuild(client, data_dir))
    assert rows[("apple_ads", "a-maps")] == (None, None, None, SKY, "manual", "assigned")
    # the manual binding wins over the automatic match; the app is another project's, so no app_id
    assert rows[("google_ads", "g-moved")] == ("adam_id", ADAM_WEATHER, None, SKY, "manual", "assigned")
    # it persists through the next runs and leaves the Unassigned list
    rows = link_rows(_rebuild(client, data_dir))
    assert rows[("google_ads", "g-moved")][3:] == (SKY, "manual", "assigned")
    values = {c["value"] for c in client.get("/api/unassigned").json()["campaigns"]}
    assert "a-maps" not in values
    assert "g-moved" not in values
