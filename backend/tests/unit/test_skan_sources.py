# SPDX-License-Identifier: AGPL-3.0-only

"""Remaining SKAN sources (P6.11, ADR-0030 SP-17).

- Tenjin: the ``skan_ad_network``, ``sk_ad_network`` and ``skan_apple`` reports, one stream each, asked by
  every postback dimension with the postback counts of Tenjin's Metric Definitions only (no sums or
  averages, U-01); one raw row per count; plan detection per report disables the refused one.
- Adjust: the ``skad_*`` metric names come from the Filters Data endpoint (only counts kept), the Report
  Service is asked for them per app; no offered metric or a 403 disables ``skad_daily`` (plan detection).
- ``core.ad_apple_attribution_daily``: Tenjin rows per report (assists are not winning, first download /
  redownload counts state redownload) and Adjust ``skad`` rows, with the ``mmp_app`` project; the newest
  pull of a stream's app day wins.
- AppsFlyer ``cv_schema``: one snapshot of the app's current CV schema a day (404 = no schema, 403 = plan).
- User-entered schemas: entered in the panel for an iOS app of the project (validated), copied to
  ``core.user_cv_schemas``; ``hist.conversion_value_schemas`` holds AppsFlyer versions from the snapshots
  and user versions valid until the app's next entered version.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest
from fastapi.testclient import TestClient

from mia.app import create_app
from mia.connectors.adjust import SKAD_DAILY, AdjustConnector
from mia.connectors.adjust.connector import DOCS_APP as ADJUST_APP
from mia.connectors.adjust.connector import DOCS_OTHER_APP as ADJUST_OTHER
from mia.connectors.adjust.connector import DOCS_TOKEN as ADJUST_TOKEN
from mia.connectors.adjust.fake import FakeAdjustApi
from mia.connectors.adjust.fake import docs_sample as adjust_sample
from mia.connectors.adjust.reports import FILTERS_PATH, skad_measures
from mia.connectors.appsflyer import AppsFlyerConnector
from mia.connectors.appsflyer.connector import DOCS_ANDROID_APP
from mia.connectors.appsflyer.connector import DOCS_APP as AF_APP
from mia.connectors.appsflyer.connector import DOCS_TOKEN as AF_TOKEN
from mia.connectors.appsflyer.cv_schema import CV_SCHEMA
from mia.connectors.appsflyer.fake import FakeAppsFlyerApi, cv_line
from mia.connectors.appsflyer.fake import docs_sample as af_sample
from mia.connectors.base import make_client
from mia.connectors.tenjin import TenjinConnector
from mia.connectors.tenjin.connector import DOCS_APP as TJ_APP
from mia.connectors.tenjin.connector import DOCS_TOKEN as TJ_TOKEN
from mia.connectors.tenjin.fake import SKAN_PATHS, FakeTenjinApi
from mia.connectors.tenjin.reports import SKAN_GROUP_BY, SKAN_METRICS, SKAN_STREAMS
from mia.lake.writer import LakeWriter
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import (
    App,
    Binding,
    Connection,
    CvEntry,
    CvSchema,
    Project,
    ProjectConflictError,
    ProjectModelError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._admin_setup import setup_code
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
NOW = datetime(2026, 1, 8, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SKAN_AD_NETWORK, SK_AD_NETWORK, SKAN_APPLE = SKAN_STREAMS
INFINITY = datetime.max  # noqa: DTZ901 - DuckDB answers TIMESTAMPTZ 'infinity' as the naive maximum
PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def http(api: Any, domains: frozenset[str]) -> Any:
    return make_client(domains, api)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def tenjin(api: FakeTenjinApi) -> TenjinConnector:
    return TenjinConnector({"api_token": TJ_TOKEN, "app_ids": TJ_APP}, transport=api, now=Clock())


def adjust(api: FakeAdjustApi, apps: str = ADJUST_APP) -> AdjustConnector:
    return AdjustConnector({"api_token": ADJUST_TOKEN, "app_tokens": apps}, transport=api, now=Clock())


def appsflyer(api: FakeAppsFlyerApi) -> AppsFlyerConnector:
    credential = {"api_token": AF_TOKEN, "app_ids": f"{AF_APP}, {DOCS_ANDROID_APP}"}
    return AppsFlyerConnector(credential, transport=api, now=Clock())


ENTRIES = (
    CvEntry(1, 0, "low", "Opened the app"),
    CvEntry(1, 24, "high", "Purchase 0.99-4.99"),
    CvEntry(2, None, "medium", "Second session"),
)


def snapshot(*schemas: CvSchema) -> ProjectSnapshot:
    return ProjectSnapshot(
        projects=(Project("prj-weather", "MagicWeather", (), None, None, CREATED),),
        connections=(
            Connection("conn-tj", "tenjin", "project", "prj-weather", "Tenjin", "active", None),
            Connection("conn-adj", "adjust", "project", "prj-weather", "Adjust", "active", None),
            Connection("conn-af", "appsflyer", "project", "prj-weather", "AppsFlyer", "active", None),
        ),
        bindings=(
            Binding("prj-weather", "conn-tj", "tenjin", "mmp_app", TJ_APP, "auto"),
            Binding("prj-weather", "conn-adj", "adjust", "mmp_app", ADJUST_APP, "auto"),
            Binding("prj-weather", "conn-af", "appsflyer", "mmp_app", AF_APP, "auto"),
        ),
        apps=(
            App(
                "app-ios",
                "prj-weather",
                "MagicWeather",
                "ios",
                "com.example.magicweather",
                None,
                None,
                None,
                CREATED,
            ),
        ),
        cv_schemas=schemas,
    )


def build(data_dir: Path, snap: ProjectSnapshot) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snap)
    return duckdb.connect(str(target), read_only=True)


# --- Tenjin ------------------------------------------------------------------------------------------------


async def test_tenjin_skan_reports_ask_postback_counts_by_every_postback_dimension() -> None:
    api = FakeTenjinApi()
    tj = tenjin(api)
    rows = await tj.report(http(api, tj.egress_domains), SKAN_AD_NETWORK, TJ_APP, *WINDOW)
    assert urlsplit(api.seen[0]).path == "/v2/reports/skan_ad_network"
    asked = query(api.seen[0])
    assert asked["group_by"].split(",") == list(SKAN_GROUP_BY)
    assert asked["metrics"].split(",") == list(SKAN_METRICS)
    assert not any(m.endswith(("_total", "_avg")) for m in asked["metrics"].split(","))  # U-01
    assert "cohort_strategy" not in asked
    spring = [r for r in rows if r["source_date"] == date(2026, 1, 5) and r["conversion_value"] == 12]
    assert {r["measure"]: r["value"] for r in spring} == {
        m: Decimal(v).quantize(Decimal("0.000000001"))
        for m, v in zip(SKAN_METRICS, (5, 4, 1, 2, 2, 0), strict=True)
    }
    first = spring[0]
    assert (first["report"], first["campaign_name"], first["ad_network_name"]) == (
        "skan_ad_network", "Spring Launch", "Network One",
    )  # fmt: skip
    assert (first["fidelity_type"], first["sk_ad_network_id"], first["sk_campaign_id"]) == (
        1, "net1.skadnetwork", "17",
    )  # fmt: skip
    assert first["extra_columns"] is None  # sums are never asked; icons and store ids are dropped


async def test_tenjin_plan_detection_disables_the_refused_skan_report(tmp_path: Path) -> None:
    api = FakeTenjinApi()  # the docs account refuses sk_ad_network for MagicWeather
    tj = tenjin(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    client = http(api, tj.egress_domains)
    [access] = await tj.pull_stream_to_lake(client, writer, "plan_access", *WINDOW)
    assert access.account_id == TJ_APP
    assert (TJ_APP, SK_AD_NETWORK) in tj.denied
    api.requests.clear()
    pulled = [r for s in SKAN_STREAMS for r in await tj.pull_stream_to_lake(client, writer, s, *WINDOW)]
    assert [r.stream for r in pulled] == [SKAN_AD_NETWORK, SKAN_APPLE]
    assert SKAN_PATHS[1] not in {req[0] for req in api.requests}  # the refused report is never asked


# --- Adjust ------------------------------------------------------------------------------------------------


def test_filters_data_keeps_only_skad_counts() -> None:
    body = {
        "metrics": [
            {"id": "skad_installs", "name": "SKAN installs", "formatting": None},
            {"id": "skad_total_installs", "name": "SKAN total installs", "formatting": "decimal_0"},
            {"id": "skad_revenue", "name": "SKAN revenue", "formatting": "money"},
            {"id": "skad_install_rate", "name": "Rate", "formatting": None},
            {"id": "skad_ecpi", "name": "eCPI", "formatting": None},
            {"id": "installs", "name": "Installs", "formatting": None},
            {"id": "skad_x; drop", "name": "odd", "formatting": None},
        ]
    }
    assert skad_measures(body, "test") == ("skad_installs", "skad_total_installs")
    assert skad_measures(b"", "test") == ()


async def test_adjust_skad_metrics_are_discovered_then_asked_per_app(tmp_path: Path) -> None:
    api = FakeAdjustApi()
    adj = adjust(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [record] = await adj.pull_stream_to_lake(http(api, adj.egress_domains), writer, SKAD_DAILY, *WINDOW)
    assert (record.stream, record.account_id, record.rows) == (SKAD_DAILY, ADJUST_APP, 18)  # 6 groups x 3
    discovery, report = api.seen[0], api.seen[1]
    assert urlsplit(discovery).path == FILTERS_PATH
    assert query(discovery) == {"required_filters": "metrics", "metrics__contains": "skad_"}
    asked = query(report)
    assert urlsplit(report).path == "/reports-service/parquet_report"
    assert asked["metrics"] == "skad_installs,skad_reinstalls,skad_total_installs"  # no money, no rate
    assert asked["dimensions"] == "day,app_token,network,campaign"
    assert (asked["utc_offset"], asked["attribution_source"], asked["cohort_maturity"]) == (
        "+00:00", "dynamic", "immature",
    )  # fmt: skip


async def test_adjust_skad_metrics_are_rediscovered_before_each_pull(tmp_path: Path) -> None:
    """P6.12: a ``skad_*`` count Filters Data renames between two pulls of one connector is asked by its new
    name; the old name is never asked again (no zero-valued old measure is published)."""
    account = adjust_sample()
    api = FakeAdjustApi(account=account)
    adj = adjust(api)
    client = http(api, adj.egress_domains)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    await adj.pull_stream_to_lake(client, writer, SKAD_DAILY, *WINDOW)
    account.skad_filters = tuple(
        {**item, "id": "skad_installs_v2"} if item["id"] == "skad_installs" else item
        for item in account.skad_filters
    )
    account.rows[ADJUST_APP] = [
        {("skad_installs_v2" if k == "skad_installs" else k): v for k, v in row.items()}
        for row in account.rows[ADJUST_APP]
    ]
    api.seen.clear()
    [record] = await adj.pull_stream_to_lake(client, writer, SKAD_DAILY, *WINDOW)
    assert urlsplit(api.seen[0]).path == FILTERS_PATH  # rediscovered before the pull
    assert query(api.seen[1])["metrics"] == "skad_installs_v2,skad_reinstalls,skad_total_installs"
    assert record.rows == 18
    lake = duckdb.connect()
    files = [str(f) for f in (tmp_path / "lake").rglob("*.parquet") if record.pull_id in str(f)]
    measures = lake.execute(
        "SELECT measure, sum(value) FROM read_parquet(?) GROUP BY measure ORDER BY measure", [files]
    ).fetchall()
    assert measures == [
        ("skad_installs_v2", Decimal(17)),
        ("skad_reinstalls", Decimal(3)),
        ("skad_total_installs", Decimal(20)),
    ]


async def test_adjust_plan_detection_disables_skad_when_refused_or_not_offered(tmp_path: Path) -> None:
    account = adjust_sample()
    account.skad_denied = {ADJUST_APP}
    api = FakeAdjustApi(account=account)
    adj = adjust(api, f"{ADJUST_APP},{ADJUST_OTHER}")
    client = http(api, adj.egress_domains)
    found = await adj.detect_access(client)
    skad = {app: next(r for r in rows if r["checked_stream"] == SKAD_DAILY) for app, rows in found.items()}
    assert (skad[ADJUST_APP]["access"], skad[ADJUST_APP]["http_status"]) == ("plan_or_permission", 403)
    assert adj.skad_denied == {ADJUST_APP, ADJUST_OTHER}
    assert ADJUST_APP not in adj.denied  # the Report Service itself still answers
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    assert await adj.pull_stream_to_lake(client, writer, SKAD_DAILY, *WINDOW) == []

    none_offered = adjust_sample()
    none_offered.skad_filters = ()
    api = FakeAdjustApi(account=none_offered)
    adj = adjust(api)
    found = await adj.detect_access(http(api, adj.egress_domains))
    row = next(r for r in found[ADJUST_APP] if r["checked_stream"] == SKAD_DAILY)
    assert (row["access"], row["http_status"]) == ("plan_or_permission", 200)
    assert "offers no skad_*" in row["detail"]
    assert await adj.pull_stream_to_lake(http(api, adj.egress_domains), writer, SKAD_DAILY, *WINDOW) == []


# --- AppsFlyer CV schema -----------------------------------------------------------------------------------


async def test_appsflyer_cv_schema_is_a_daily_snapshot_of_ios_apps(tmp_path: Path) -> None:
    account = af_sample()
    api = FakeAppsFlyerApi(account=account)
    af = appsflyer(api)
    client = http(api, af.egress_domains)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [record] = await af.pull_stream_to_lake(
        client, writer, CV_SCHEMA, *WINDOW
    )  # the Android app is not asked
    assert (record.account_id, record.rows) == (AF_APP, 3)
    assert urlsplit(api.seen[-1]).path == f"/api/skan-pull-cs-api/v1/conversion-studio-schema/app/{AF_APP}"
    rows = await af.cv_schema(client, AF_APP)
    assert [(r["postback_window"], r["fine_value"], r["coarse_value"], r["event_name"]) for r in rows] == [
        ("1", 0, "low", "af_app_opened"),
        ("1", 24, "high", "af_purchase"),
        ("2", None, "medium", "af_purchase"),
    ]
    assert rows[1]["extra_columns"] == '{"Revenue Range": "0.99-4.99"}'  # unknown columns stay in raw
    del account.cv_schemas[AF_APP]  # 404: no schema
    [empty] = await af.pull_stream_to_lake(client, writer, CV_SCHEMA, *WINDOW)
    assert empty.rows == 0
    account.denied.add((AF_APP, CV_SCHEMA))
    found = await af.detect_access(client)
    assert {r["checked_stream"]: r["access"] for r in found[AF_APP]}[CV_SCHEMA] == "plan_or_permission"
    assert await af.pull_stream_to_lake(client, writer, CV_SCHEMA, *WINDOW) == []


# --- user-entered schemas ----------------------------------------------------------------------------------


def _headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


@pytest.fixture
def panel(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


def test_user_schemas_are_validated_per_ios_app_of_the_project(panel: TestClient) -> None:
    store = ProjectStore(panel.app.state.state_engine)  # type: ignore[attr-defined]
    pid = store.create_project("MagicWeather")
    other = store.create_project("Other")
    ios = store.add_app(pid, platform="ios", name="MagicWeather", bundle_id="com.example.magicweather")
    android = store.add_app(pid, platform="android", name="MagicWeather", package_name="com.example.mw")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    sid = store.add_cv_schema(pid, ios, valid_from=start, entries=ENTRIES, note="v3.2")
    for bad in (
        (CvEntry(2, 24, "high", "fine value outside window 1"),),
        (CvEntry(1, 64, None, "too big"),),
        (CvEntry(1, None, None, "no value"),),
        (CvEntry(4, None, "low", "no such window"),),
        (CvEntry(1, 1, "top", "unknown coarse value"),),
        (CvEntry(1, 1, None, " "),),
        (CvEntry(1, 1, None, "twice"), CvEntry(1, 1, None, "twice")),
        (),
    ):
        with pytest.raises(ProjectModelError):
            store.add_cv_schema(pid, ios, valid_from=start + timedelta(days=9), entries=bad)
    with pytest.raises(ProjectModelError, match="only for iOS"):
        store.add_cv_schema(pid, android, valid_from=start, entries=ENTRIES)
    with pytest.raises(ProjectConflictError):
        store.add_cv_schema(pid, ios, valid_from=start, entries=ENTRIES)
    with pytest.raises(ProjectModelError):  # another project's app (U-09)
        store.add_cv_schema(other, ios, valid_from=start, entries=ENTRIES)
    [saved] = store.snapshot().cv_schemas
    assert (saved.schema_id, saved.app_id, saved.valid_from, saved.note) == (sid, ios, start, "v3.2")
    assert saved.entries == ENTRIES
    store.remove_app(pid, ios)  # an app's schemas go with it
    assert store.snapshot().cv_schemas == ()


def test_panel_routes_enter_list_and_remove_user_schemas(panel: TestClient) -> None:
    store = ProjectStore(panel.app.state.state_engine)  # type: ignore[attr-defined]
    pid = store.create_project("MagicWeather")
    ios = store.add_app(pid, platform="ios", name="MagicWeather", bundle_id="com.example.magicweather")
    path = f"/api/projects/{pid}/cv-schemas"
    body = {
        "app_id": ios,
        "valid_from": "2026-01-01",
        "note": "v3.2",
        "entries": [
            {"postback_window": 1, "fine_value": 24, "coarse_value": "high", "meaning": "Purchase"},
            {"postback_window": 2, "coarse_value": "medium", "meaning": "Second session"},
        ],
    }
    assert panel.post(path, json=body).status_code == 403  # CSRF
    assert panel.post(path, json=body, headers=_headers(panel)).status_code == 201
    later = {**body, "valid_from": "2026-02-01", "note": None}
    listed = panel.post(path, json=later, headers=_headers(panel)).json()
    assert [(v["valid_from"], v["valid_to"], v["note"]) for v in listed] == [
        ("2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z", "v3.2"),
        ("2026-02-01T00:00:00Z", None, None),
    ]
    assert listed[0]["entries"][1] == {
        "postback_window": 2, "fine_value": None, "coarse_value": "medium", "meaning": "Second session",
    }  # fmt: skip
    wrong = {**body, "entries": [{"postback_window": 2, "fine_value": 3, "meaning": "x"}]}
    refused = panel.post(path, json=wrong, headers=_headers(panel))
    assert refused.status_code == 422
    assert panel.post(path, json=body, headers=_headers(panel)).status_code == 409
    gone = panel.delete(f"{path}/{listed[0]['schema_id']}", headers=_headers(panel))
    assert [v["valid_to"] for v in gone.json()] == [None]
    assert panel.get("/api/projects/p-none/cv-schemas").status_code == 404


# --- warehouse ---------------------------------------------------------------------------------------------


async def test_core_table_holds_tenjin_reports_and_adjust_skad_counts(data_dir: Path) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    api = FakeTenjinApi()
    tj = tenjin(api)
    client = http(api, tj.egress_domains)
    for stream in SKAN_STREAMS:
        await tj.pull_stream_to_lake(client, writer, stream, *WINDOW)
    adj_api = FakeAdjustApi()
    adj = adjust(adj_api)
    await adj.pull_stream_to_lake(http(adj_api, adj.egress_domains), writer, SKAD_DAILY, *WINDOW)
    with build(data_dir, snapshot()) as conn:
        rows = conn.execute(
            "SELECT report, measure, value_count, fine_value, winning, redownload, fidelity_type, "
            "source_identifier, sk_ad_network_id, source_app_id, media_source, campaign_name, source_kind, "
            "project_id FROM core.ad_apple_attribution_daily WHERE source = 'tenjin' "
            "AND source_date = DATE '2026-01-05' AND fine_value = 12 ORDER BY report, measure"
        ).fetchall()
        assert [(r[0], r[1], r[2], r[4], r[5]) for r in rows] == [
            ("skan_ad_network", "assists", Decimal("2.000000000"), False, None),
            ("skan_ad_network", "conversion_value_count", Decimal("5.000000000"), True, None),
            ("skan_ad_network", "first_download_assists", Decimal("2.000000000"), False, False),
            ("skan_ad_network", "first_download_count", Decimal("4.000000000"), True, False),
            ("skan_ad_network", "redownload_assists", Decimal("0E-9"), False, True),
            ("skan_ad_network", "redownload_count", Decimal("1.000000000"), True, True),
            ("skan_apple", "assists", Decimal("0E-9"), False, None),
            ("skan_apple", "conversion_value_count", Decimal("6.000000000"), True, None),
            ("skan_apple", "first_download_assists", Decimal("0E-9"), False, False),
            ("skan_apple", "first_download_count", Decimal("5.000000000"), True, False),
            ("skan_apple", "redownload_assists", Decimal("0E-9"), False, True),
            ("skan_apple", "redownload_count", Decimal("1.000000000"), True, True),
        ]
        assert set(r[6:] for r in rows) == {
            (
                "1",
                "17",
                "net1.skadnetwork",
                "1234567890",
                "Network One",
                "Spring Launch",
                "mmp",
                "prj-weather",
            )
        }
        assert conn.execute(
            "SELECT count(*) FROM core.ad_apple_attribution_daily WHERE source = 'tenjin' "
            "AND report = 'sk_ad_network'"
        ).fetchone() == (0,)  # the refused report wrote nothing
        skad = conn.execute(
            "SELECT source_date, media_source, campaign_name, measure, value_count, report, date_basis, "
            "project_id FROM core.ad_apple_attribution_daily WHERE source = 'adjust' "
            "AND media_source = 'Google Ads' ORDER BY source_date, measure"
        ).fetchall()
        google = ("Google Ads", "Spring Launch")
        assert [(r[0], *r[1:3], r[3], r[4], r[5], r[6], r[7]) for r in skad[:3]] == [
            (
                date(2026, 1, 5),
                *google,
                "skad_installs",
                Decimal("11.000000000"),
                "skad",
                None,
                "prj-weather",
            ),
            (
                date(2026, 1, 5),
                *google,
                "skad_reinstalls",
                Decimal("1.000000000"),
                "skad",
                None,
                "prj-weather",
            ),
            (date(2026, 1, 5), *google, "skad_total_installs", Decimal(12), "skad", None, "prj-weather"),
        ]
        measures = conn.execute(
            "SELECT DISTINCT measure FROM core.ad_apple_attribution_daily WHERE source = 'adjust' ORDER BY 1"
        ).fetchall()
        assert measures == [("skad_installs",), ("skad_reinstalls",), ("skad_total_installs",)]  # no money


async def test_hist_holds_appsflyer_snapshot_versions_and_user_versions(data_dir: Path) -> None:
    account = af_sample()
    api = FakeAppsFlyerApi(account=account)
    af = appsflyer(api)
    client = http(api, af.egress_domains)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    [first] = await af.pull_stream_to_lake(client, writer, CV_SCHEMA, *WINDOW)
    [same] = await af.pull_stream_to_lake(client, writer, CV_SCHEMA, *WINDOW)
    assert same.status == "unchanged"  # V-08
    account.cv_schemas[AF_APP] = [*account.cv_schemas[AF_APP], cv_line("3", "", "high", "af_subscribe")]
    [changed] = await af.pull_stream_to_lake(client, writer, CV_SCHEMA, *WINDOW)
    v1 = CvSchema("s-1", "prj-weather", "app-ios", CREATED, ENTRIES, "v3.2", CREATED)
    v2 = CvSchema("s-2", "prj-weather", "app-ios", CREATED + timedelta(days=31), ENTRIES[:1], None, CREATED)
    with build(data_dir, snapshot(v1, v2)) as conn:
        versions = conn.execute(
            "SELECT source, app_id, schema_version, valid_from, valid_to, count(*), min(project_id), "
            "min(bundle_id), min(pull_id) FROM hist.conversion_value_schemas GROUP BY ALL "
            "ORDER BY source, schema_version"
        ).fetchall()
        bundle, feb = "com.example.magicweather", CREATED + timedelta(days=31)
        assert versions == [
            (
                "appsflyer",
                AF_APP,
                1,
                first.pulled_at,
                changed.pulled_at,
                3,
                "prj-weather",
                None,
                first.pull_id,
            ),
            ("appsflyer", AF_APP, 2, changed.pulled_at, INFINITY, 4, "prj-weather", None, changed.pull_id),
            ("user", "app-ios", 1, CREATED, feb, 3, "prj-weather", bundle, "s-1"),
            ("user", "app-ios", 2, feb, INFINITY, 1, "prj-weather", bundle, "s-2"),
        ]
        entry = conn.execute(
            "SELECT postback_window, fine_value, coarse_value, display_name, schema_name "
            "FROM hist.conversion_value_schemas WHERE source = 'user' AND schema_version = 1 "
            "ORDER BY value_index"
        ).fetchall()
        assert entry == [
            (1, 0, "low", "Opened the app", "v3.2"),
            (1, 24, "high", "Purchase 0.99-4.99", "v3.2"),
            (2, None, "medium", "Second session", "v3.2"),
        ]
        af_entry = conn.execute(
            "SELECT postback_window, fine_value, display_name, source_fields "
            "FROM hist.conversion_value_schemas WHERE source = 'appsflyer' AND schema_version = 1 "
            "AND value_index = 2"
        ).fetchone()
        assert af_entry == (1, 24, "af_purchase", '{"Revenue Range": "0.99-4.99"}')
        assert conn.execute("SELECT count(*) FROM core.user_cv_schemas").fetchone() == (4,)
