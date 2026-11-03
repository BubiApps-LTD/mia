# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer (P6.05): declaration, plan detection, aggregate and raw pulls, hour splitting, models.

- Declaration: a project-level MMP source; one connection names a V2 API token and the project's app IDs;
  aggregate streams re-read 14 days in windows of at most 31 days and keep 25 months; raw streams pull one
  UTC day per request, re-read the day before (D-1 + one day of overlap) and declare AppsFlyer's retention
  (installs 90 days, events 31) so a missed day is retried before it is gone (V-06).
- Plan detection (ADR-0030): one small test call per app and stream; 403 marks the stream
  ``plan_or_permission`` and disables it for that app (a data pull refused with 403 is recorded and skipped,
  never failed, and not asked again), 401 stops with ``AuthError``; the connection test fails on the Zero
  plan, where AppsFlyer refuses everything. ``meta.capabilities`` carries ``plan_detection`` rows from the
  newest detection.
- Raw pulls ask ``maximum_rows`` 1,000,000; a day whose answer reaches the limit is read again hour by hour
  (no line lost or kept twice at the hour edge); an hour still at the limit writes nothing (V-02).
- Models: ``core.mmp_aggregate_daily`` (both reports, ratios left in raw), ``core.mmp_installs`` and
  ``core.mmp_events`` with the ``mmp_app`` project, Meta-attributed campaign fields only in the hidden
  ``meta_amm_fields``; a newer pull replaces its app day.
- The committed fixture (``fixture_origin: docs``) is the recorder's output of the docs sample and replays
  to the golden raw rows twice; regenerate with ``MIA_REGENERATE_FIXTURES=1``.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.connectors.appsflyer import (
    AD_REVENUE,
    AGG_GEO,
    AGG_PARTNERS,
    API_VERSION,
    DATA_STREAMS,
    IN_APP_EVENTS,
    INSTALLS,
    MAX_ROWS,
    ORGANIC_IN_APP_EVENTS,
    ORGANIC_INSTALLS,
    PLAN_ACCESS,
    SKAN_DAILY,
    UNINSTALLS,
    AppsFlyerConnector,
)
from mia.connectors.appsflyer.connector import DOCS_ANDROID_APP, DOCS_APP, DOCS_TOKEN
from mia.connectors.appsflyer.cv_schema import CV_SCHEMA
from mia.connectors.appsflyer.fake import FakeAppsFlyerApi, docs_sample, raw_line, zero_plan
from mia.connectors.appsflyer.reports import aggregate_rows, raw_url
from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    make_client,
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter
from mia.state.projects import SELECTOR_TYPES, Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
AF_FIXTURE = FIXTURES / "connectors" / "appsflyer" / "2026-01-05_2026-01-07.json"
AF_GOLDEN = FIXTURES / "golden" / "appsflyer" / "raw_geo_by_date.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"appsflyer-docs-fixture"
NOW = datetime(2026, 1, 8, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
BOTH = {"api_token": DOCS_TOKEN, "app_ids": f"{DOCS_APP}, {DOCS_ANDROID_APP}"}
RAW_STREAMS = (INSTALLS, ORGANIC_INSTALLS, IN_APP_EVENTS, ORGANIC_IN_APP_EVENTS, UNINSTALLS, AD_REVENUE)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-af", "appsflyer", "project", "prj-weather", "AppsFlyer", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-af", "appsflyer", "mmp_app", DOCS_APP, "auto"),
        Binding("prj-weather", "conn-af", "appsflyer", "mmp_app", DOCS_ANDROID_APP, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def connector(
    api: FakeAppsFlyerApi | None = None, credential: dict[str, str] | None = None, **kw: Any
) -> AppsFlyerConnector:
    return AppsFlyerConnector(credential or BOTH, transport=api or FakeAppsFlyerApi(), now=Clock(), **kw)


def client(api: FakeAppsFlyerApi) -> Any:
    return make_client(AppsFlyerConnector().egress_domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_mmp_of_named_apps() -> None:
    af = connector_by_id("appsflyer")
    assert isinstance(af, AppsFlyerConnector)
    spec = af.spec
    assert (spec.category, spec.connection_level, spec.auth.type) == (
        Category.MMP,
        ConnectionLevel.PROJECT,
        AuthType.API_KEY,
    )
    assert spec.auth.credential_schema["required"] == ["api_token", "app_ids"]
    assert "Zero plan" in (spec.auth.notice or "")
    assert af.egress_domains == {"hq1.appsflyer.com"}
    assert API_VERSION == "v5"
    assert f"/installs_report/{API_VERSION}?" in raw_url(DOCS_APP, INSTALLS, *WINDOW[:2])
    assert "api_token" in af.secret_fields
    assert {"AppsFlyer ID", "Customer User ID", "IP"} <= af.personal_fields
    assert "mmp_app" in SELECTOR_TYPES
    assert set(af.RAW_SCHEMAS) == {*DATA_STREAMS, CV_SCHEMA, PLAN_ACCESS}
    assert {f"appsflyer__{s}" for s in af.RAW_SCHEMAS} <= set(declared_raw_schemas())


def test_streams_follow_appsflyer_history_restatement_and_retention() -> None:
    spec = AppsFlyerConnector().spec
    for name in (AGG_GEO, AGG_PARTNERS):
        s = spec.stream(name)
        assert (s.max_window_days, s.restatement_days, s.backfill_depth_days) == (31, 14, 760)
        assert s.replacement.mode is ReplacementMode.REPLACE_SCOPE
        assert s.replacement.scope == ("account", "source_date")
    for name in RAW_STREAMS:
        s = spec.stream(name)
        assert (s.max_window_days, s.restatement_days) == (1, 1)  # D-1 + one day of overlap
        assert s.replacement.scope == ("account", "source_date")
    assert spec.stream(INSTALLS).retention_window_days == 90
    assert spec.stream(INSTALLS).backfill_depth_days == 60
    assert spec.stream(IN_APP_EVENTS).retention_window_days == 31  # V-06: pulled daily, gaps before day 31
    assert spec.stream(PLAN_ACCESS).replacement.mode is ReplacementMode.APPEND


def test_app_ids_are_validated() -> None:
    af = AppsFlyerConnector()
    assert af.app_ids({"api_token": "t", "app_ids": "id123, com.example.app id123"}) == (
        "id123",
        "com.example.app",
    )
    for bad in ("", "123456", "id12/../x", "com example"):
        with pytest.raises(AuthError):
            af.app_ids({"api_token": "t", "app_ids": bad})
    with pytest.raises(AuthError):
        af.api_token({"api_token": " ", "app_ids": DOCS_APP})


# --- plan detection ----------------------------------------------------------------------------------------


async def test_plan_detection_tests_each_stream_once_per_app() -> None:
    api = FakeAppsFlyerApi()
    af = connector(api)
    found = await af.detect_access(client(api))
    assert {app: {r["checked_stream"]: r["access"] for r in rows} for app, rows in found.items()} == {
        DOCS_APP: dict.fromkeys((*DATA_STREAMS, CV_SCHEMA), "available"),
        DOCS_ANDROID_APP: {
            AGG_GEO: "available",
            AGG_PARTNERS: "available",
            **dict.fromkeys(RAW_STREAMS, "plan_or_permission"),
        },
    }
    assert len(api.requests) == 2 * len(DATA_STREAMS)  # SKAN and the CV schema only for the iOS app
    # the smallest calls: one UTC day of an aggregate report, one hour of a raw report
    assert ("id1234567890", "geo_by_date_report", "2026-01-07", "2026-01-07") in api.requests
    assert ("id1234567890", "installs_report", "2026-01-07 00:00", "2026-01-07 01:00") in api.requests
    assert af.denied == {(DOCS_ANDROID_APP, s) for s in RAW_STREAMS}
    refused = [r for r in found[DOCS_ANDROID_APP] if r["access"] != "available"]
    assert {r["http_status"] for r in refused} == {403}


async def test_plan_detection_disables_the_streams_the_account_cannot_reach(tmp_path: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await af.pull_stream_to_lake(client(api), writer, PLAN_ACCESS, *WINDOW)
    assert [r.account_id for r in records] == [DOCS_APP, DOCS_ANDROID_APP]
    api.requests.clear()
    pulled = await af.pull_stream_to_lake(client(api), writer, INSTALLS, *WINDOW)
    assert {r.account_id for r in pulled} == {DOCS_APP}  # the Android app's raw stream is never asked
    assert {req[0] for req in api.requests} == {DOCS_APP}
    aggregate = await af.pull_stream_to_lake(client(api), writer, AGG_GEO, *WINDOW)
    assert {r.account_id for r in aggregate} == {DOCS_APP, DOCS_ANDROID_APP}


async def test_a_data_pull_refused_with_403_is_recorded_and_skipped(tmp_path: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api)  # no detection ran yet
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await af.pull_stream_to_lake(client(api), writer, INSTALLS, *WINDOW)
    assert [(r.stream, r.account_id) for r in records] == [
        (INSTALLS, DOCS_APP),
        (INSTALLS, DOCS_APP),
        (INSTALLS, DOCS_APP),
        (PLAN_ACCESS, DOCS_ANDROID_APP),
    ]  # the refusal stops the Android app's days at the first one and fails nothing
    assert sum(1 for req in api.requests if req[0] == DOCS_ANDROID_APP) == 1
    api.requests.clear()
    await af.pull_stream_to_lake(client(api), writer, INSTALLS, *WINDOW)
    assert all(req[0] == DOCS_APP for req in api.requests)  # not asked again


async def test_detection_enables_a_stream_again_after_an_upgrade() -> None:
    account = docs_sample()
    api = FakeAppsFlyerApi(account=account)
    af = connector(api)
    await af.detect_access(client(api))
    assert (DOCS_ANDROID_APP, INSTALLS) in af.denied
    account.denied.clear()
    await af.detect_access(client(api))
    assert af.denied == set()


async def test_connection_test_names_streams_and_fails_on_the_zero_plan() -> None:
    check = await connector(FakeAppsFlyerApi()).test_connection(BOTH)
    assert check.message.startswith("AppsFlyer token works for 2 app(s).")
    assert (
        f"{DOCS_ANDROID_APP}: reads agg_geo_by_date, agg_partners_by_date; not in the package"
        in check.message
    )
    zero = FakeAppsFlyerApi(account=zero_plan())
    with pytest.raises(PermissionMissing, match="Zero plan"):
        await connector(zero).test_connection(BOTH)
    with pytest.raises(AuthError):
        await connector(FakeAppsFlyerApi()).test_connection({**BOTH, "api_token": "wrong-token-000000000000"})
    parts = await connector().discover(BOTH)
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("mmp_app", DOCS_APP),
        ("mmp_app", DOCS_ANDROID_APP),
    ]


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (FakeAppsFlyerApi(status=401), AuthError),
        (FakeAppsFlyerApi(status=429), RateLimited),
    ],
)
async def test_errors_map_to_the_shared_kinds(api: FakeAppsFlyerApi, error: type[Exception]) -> None:
    with pytest.raises(error):
        await connector(api).pull(client(api), *WINDOW)


async def test_an_unknown_app_is_a_rejected_request(tmp_path: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api, {"api_token": DOCS_TOKEN, "app_ids": "id999"})
    with pytest.raises(RequestRejected):
        await af.detect_access(client(api))


# --- aggregate and raw pulls -------------------------------------------------------------------------------


def test_aggregate_rows_keep_counts_and_leave_ratios_in_raw() -> None:
    body = (
        "Date,Country,Agency/PMD (af_prt),Media Source (pid),Campaign (c),Impressions,Clicks,CTR,Installs,"
        "Sessions,Loyal Users,Total Revenue,Total Cost,ROI,af_purchase (Event counter)\n"
        "2026-01-05,TR,,googleadwords_int,Spring,1200,40,0.033,12,30,6,18.50,N/A,N/A,3\n"
    )
    [row] = aggregate_rows(body.encode(), DOCS_APP, AGG_GEO)
    assert (row["installs"], row["total_revenue"], row["total_cost"], row["agency"]) == (
        12,
        Decimal("18.500000000"),
        None,
        None,
    )
    assert json.loads(row["extra_columns"]) == {
        "CTR": "0.033",
        "ROI": "N/A",
        "af_purchase (Event counter)": "3",
    }
    with pytest.raises(BadResponse, match="schema drift"):
        aggregate_rows(b"Day,Installs\n2026-01-05,1\n", DOCS_APP, AGG_GEO)


async def test_raw_day_is_one_request_with_the_row_limit_and_utc_days() -> None:
    api = FakeAppsFlyerApi()
    af = connector(api)
    rows = await af.raw_day(client(api), DOCS_APP, INSTALLS, date(2026, 1, 5))
    assert [r["appsflyer_id"] for r in rows] == ["1736000000001-1111111", "1736000000002-2222222"]
    assert api.requests == [(DOCS_APP, "installs_report", "2026-01-05", "2026-01-05")]
    assert f"maximum_rows={MAX_ROWS}" in api.seen[0]
    assert "timezone=UTC" in api.seen[0]
    assert rows[1]["event_time"] == datetime(2026, 1, 5, 23, 59, 40, tzinfo=UTC)
    assert rows[1]["conversion_type"] == "reinstall"


async def test_a_day_at_the_row_limit_is_read_hour_by_hour() -> None:
    account = docs_sample()
    day = "2026-01-05"
    account.raw[(DOCS_APP, "installs_report")] = [
        raw_line(f"{day} {h:02d}:{m:02d}:00", f"17360000{h:02d}{m:02d}-x")
        for h in (9, 10, 23)
        for m in (0, 59)
    ] + [raw_line(f"{day} 10:00:00", "1736000010000-y"), raw_line("2026-01-06 00:00:00", "next-day")]
    api = FakeAppsFlyerApi(account=account)
    af = connector(api, row_limit=5)
    rows = await af.raw_day(client(api), DOCS_APP, INSTALLS, date(2026, 1, 5))
    assert len(api.requests) == 1 + 24
    assert api.requests[1][2:] == ("2026-01-05 00:00", "2026-01-05 01:00")
    assert api.requests[-1][2:] == ("2026-01-05 23:00", "2026-01-06 00:00")
    ids = [r["appsflyer_id"] for r in rows]
    assert len(ids) == len(set(ids)) == 7  # the 10:00 line answered for two hours is kept once
    assert "next-day" not in ids


async def test_an_hour_still_at_the_limit_writes_nothing(tmp_path: Path) -> None:
    account = docs_sample()
    account.raw[(DOCS_APP, "installs_report")] = [
        raw_line(f"2026-01-05 09:{m:02d}:00", f"id-{m}") for m in range(4)
    ]
    api = FakeAppsFlyerApi(account=account)
    af = connector(api, {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP}, row_limit=3)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(BadResponse, match="not written"):
        await af.pull_stream_to_lake(client(api), writer, INSTALLS, date(2026, 1, 5), date(2026, 1, 5))
    assert not [p for p in (tmp_path / "lake").rglob("*.parquet")]


async def test_one_pull_per_app_and_day_also_without_rows(tmp_path: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api, {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP})
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await af.pull_stream_to_lake(client(api), writer, AD_REVENUE, *WINDOW)
    assert [(r.window_start, r.window_end) for r in records] == [(d, d) for d in (
        date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7))]  # fmt: skip
    long = await af.pull_stream_to_lake(client(api), writer, AGG_GEO, date(2026, 1, 1), date(2026, 3, 1))
    assert [(r.window_start, r.window_end) for r in long] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 3, 1)),
    ]


# --- models ------------------------------------------------------------------------------------------------


async def test_models_fill_the_mmp_tables_of_the_project(data_dir: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    for stream in (PLAN_ACCESS, *DATA_STREAMS):
        await af.pull_stream_to_lake(client(api), writer, stream, *WINDOW)
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT report, count(*), min(project_id), sum(installs)::INT "  # test-side check only
            "FROM core.mmp_aggregate_daily GROUP BY report ORDER BY report"
        ).fetchall() == [
            ("geo_by_date_report", 8, "prj-weather", 105),
            ("partners_by_date_report", 3, "prj-weather", 33),
        ]
        assert conn.execute(
            "SELECT report, appsflyer_id, conversion_type, is_primary_attribution, campaign, "
            "meta_amm_fields IS NOT NULL, project_id FROM core.mmp_installs ORDER BY installed_at"
        ).fetchall() == [
            (
                "installs_report",
                "1736000000001-1111111",
                "install",
                True,
                "Spring Launch",
                False,
                "prj-weather",
            ),
            ("organic_installs_report", "1736000000004-4444444", "install", None, None, False, "prj-weather"),
            (
                "installs_report",
                "1736000000002-2222222",
                "reinstall",
                True,
                "Spring Launch",
                False,
                "prj-weather",
            ),
            ("installs_report", "1736000000003-3333333", "install", True, None, True, "prj-weather"),
        ]
        amm = conn.execute(
            "SELECT meta_amm_fields FROM core.mmp_installs WHERE media_source = 'Facebook Ads'"
        ).fetchone()
        assert amm is not None
        assert json.loads(amm[0])["campaign_id"] == "9001"
        assert conn.execute(
            "SELECT report, event_name, event_revenue, event_revenue_currency FROM core.mmp_events "
            "ORDER BY event_at"
        ).fetchall() == [
            ("in_app_events_report", "af_purchase", Decimal("9.990000000"), "USD"),
            ("in_app_events_report", "af_purchase", Decimal("49.990000000"), "TRY"),
            ("uninstall_events_report", "uninstall", None, None),
        ]
        capabilities = conn.execute(
            "SELECT DISTINCT question_type, status, basis, plan FROM meta.capabilities "
            "WHERE source = 'appsflyer' AND basis = 'plan_detection' ORDER BY plan"
        ).fetchall()
        assert capabilities == [
            ("mmp_campaign_attribution", "available", "plan_detection", AGG_GEO),
            ("skan_conversion_value_schema", "available", "plan_detection", CV_SCHEMA),
            ("user_level_attribution", "available", "plan_detection", INSTALLS),
            ("user_level_attribution", "unavailable", "plan_detection", f"{INSTALLS}:denied"),
            ("skan_attribution", "available", "plan_detection", SKAN_DAILY),
        ]  # the iOS app has raw data, SKAN and a CV schema, the Android app neither
        exposure = dict(
            conn.execute(
                "SELECT column_name, mcp_exposure FROM meta.columns WHERE dataset = 'core.mmp_installs'"
            ).fetchall()
        )
        assert exposure["meta_amm_fields"] == "hide"
        assert exposure["idfa"] == "hash"


async def test_a_newer_pull_replaces_its_app_day(data_dir: Path) -> None:
    api = FakeAppsFlyerApi()
    af = connector(api, {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP})
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await af.pull_stream_to_lake(client(api), writer, INSTALLS, *WINDOW)
    account = docs_sample()
    account.raw[(DOCS_APP, "installs_report")] = account.raw[(DOCS_APP, "installs_report")][:1]
    later = FakeAppsFlyerApi(account=account)
    await connector(later, {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP}).pull_stream_to_lake(
        client(later), writer, INSTALLS, date(2026, 1, 5), date(2026, 1, 5)
    )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT appsflyer_id FROM core.mmp_installs ORDER BY installed_at"
        ).fetchall() == [
            ("1736000000001-1111111",),
            ("1736000000003-3333333",),
        ]


async def test_newest_detection_decides_the_capability(data_dir: Path) -> None:
    account = zero_plan()
    api = FakeAppsFlyerApi(account=account)
    af = connector(api)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await af.pull_stream_to_lake(client(api), writer, PLAN_ACCESS, *WINDOW)
    account.denied = {d for d in account.denied if d[1] != "geo_by_date_report"}
    await af.pull_stream_to_lake(client(api), writer, PLAN_ACCESS, *WINDOW)
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT DISTINCT plan FROM meta.capabilities "
            "WHERE source = 'appsflyer' AND basis = 'plan_detection' ORDER BY plan"
        ).fetchall() == [
            (AGG_GEO,), (f"{CV_SCHEMA}:denied",), (f"{INSTALLS}:denied",), (f"{SKAN_DAILY}:denied",)
        ]  # fmt: skip


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        AppsFlyerConnector(), *WINDOW, tmp_path / "f.json", transport=FakeAppsFlyerApi(), salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        AF_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        AF_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(AF_FIXTURE)
    assert committed == document
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"].get("Authorization") == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(AF_FIXTURE))
    af = AppsFlyerConnector(now=lambda: NOW)
    replayed = make_client(af.egress_domains, replay)
    first = await af.pull(replayed, *WINDOW)
    assert await af.pull(replayed, *WINDOW) == first  # T-02
    rows = await af.aggregate(replayed, DOCS_APP, AGG_GEO, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        AF_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        AF_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(AF_GOLDEN.read_text(encoding="utf-8"))
    assert len(first) == len(rows) == 7
