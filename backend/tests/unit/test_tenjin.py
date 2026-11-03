# SPDX-License-Identifier: AGPL-3.0-only

"""C-16 Tenjin (P6.07): declaration, plan detection, Reporting Metrics API pulls, history, models.

- Declaration: a project-level MMP source; one connection names an access token and the project's Tenjin
  app ids; ``spend_daily`` and ``ad_revenue_daily`` re-read 7 days, ``cohort_daily`` 37 days, in windows of
  at most 31 days with ``replace_scope`` by app day.
- Reports: ``/v2/reports/spend`` by campaign and country with counts and spend only (no ratios, U-01) and
  ``cohort_strategy`` set explicitly; ``/v2/reports/ad_revenue`` by channel, app and country; Tenjin's cohort
  metrics one raw row per metric, ``vendor_computed``; every ``links.next`` page is read; a row without
  ``date`` or ``app_id`` is schema drift; 498 (expired token) is an ``AuthError``.
- Plan detection (ADR-0030): one one-day test call per app and data stream; 403 marks the pair
  ``plan_or_permission`` and disables it (a data pull refused with 403 is recorded and skipped, never failed,
  and not asked again); the connection test fails only when every stream of every app is refused.
- History: the earliest day with tracked installs is recorded and no older day is asked.
- Models: ``core.mmp_aggregate_daily`` (``mmp`` tenjin, report spend, tracked counts),
  ``core.ad_revenue_daily`` (report tenjin) and ``core.vendor_charts`` (provider tenjin, ``vendor_computed``)
  with the ``mmp_app`` project; ``meta.capabilities`` per detected plan; a newer pull replaces its app day.
- The committed fixture (``fixture_origin: docs``) is the recorder's output of the docs sample and replays
  to the golden raw rows twice; regenerate with ``MIA_REGENERATE_FIXTURES=1``.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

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
from mia.connectors.tenjin import (
    AD_REVENUE_DAILY,
    API_VERSION,
    COHORT_DAILY,
    COHORT_METRICS,
    HISTORY_START,
    PLAN_ACCESS,
    SPEND_DAILY,
    TenjinConnector,
)
from mia.connectors.tenjin.connector import DOCS_APP, DOCS_OTHER_APP, DOCS_TOKEN
from mia.connectors.tenjin.fake import SKAN_PATHS, FakeTenjinApi, docs_sample
from mia.connectors.tenjin.reports import AD_REVENUE_PATH, SKAN_STREAMS, SPEND_PATH, page, spend_rows
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TJ_FIXTURE = FIXTURES / "connectors" / "tenjin" / "2026-01-05_2026-01-07.json"
TJ_GOLDEN = FIXTURES / "golden" / "tenjin" / "raw_spend_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"tenjin-docs-fixture"
NOW = datetime(2026, 1, 8, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
BOTH = {"api_token": DOCS_TOKEN, "app_ids": f"{DOCS_APP}, {DOCS_OTHER_APP}"}
ONLY = {"api_token": DOCS_TOKEN, "app_ids": DOCS_APP}
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-tj", "tenjin", "project", "prj-weather", "Tenjin", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-tj", "tenjin", "mmp_app", DOCS_APP, "auto"),
        Binding("prj-weather", "conn-tj", "tenjin", "mmp_app", DOCS_OTHER_APP, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def refused_everything() -> Any:
    """The docs account with every report refused for the second app."""
    account = docs_sample()
    account.denied |= {(DOCS_OTHER_APP, p) for p in SKAN_PATHS}
    return account


def connector(transport: Any = None, credential: dict[str, str] | None = None) -> TenjinConnector:
    return TenjinConnector(credential or BOTH, transport=transport or FakeTenjinApi(), now=Clock())


def client(transport: Any) -> Any:
    return make_client(TenjinConnector().egress_domains, transport)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_mmp_of_named_apps() -> None:
    tj = connector_by_id("tenjin")
    assert isinstance(tj, TenjinConnector)
    spec = tj.spec
    assert (spec.category, spec.connection_level, spec.auth.type) == (
        Category.MMP,
        ConnectionLevel.PROJECT,
        AuthType.API_KEY,
    )
    assert spec.auth.credential_schema["required"] == ["api_token", "app_ids"]
    assert tj.egress_domains == {"api.tenjin.com"}
    assert API_VERSION == "v2"
    assert "api_token" in tj.secret_fields
    assert set(tj.RAW_SCHEMAS) == {
        SPEND_DAILY, AD_REVENUE_DAILY, COHORT_DAILY, *SKAN_STREAMS, PLAN_ACCESS, HISTORY_START,
    }  # fmt: skip
    assert {f"tenjin__{s}" for s in tj.RAW_SCHEMAS} <= set(declared_raw_schemas())
    assert "X-Retry-After" in tj.rate_limit.retry_after_headers


def test_streams_follow_restatement_and_replacement() -> None:
    spec = TenjinConnector().spec
    for name, restatement in ((SPEND_DAILY, 7), (AD_REVENUE_DAILY, 7), (COHORT_DAILY, 37)):
        stream = spec.stream(name)
        assert (stream.max_window_days, stream.restatement_days) == (31, restatement)
        assert stream.replacement.mode is ReplacementMode.REPLACE_SCOPE
        assert stream.replacement.scope == ("account", "source_date")
    for name in (PLAN_ACCESS, HISTORY_START):
        assert spec.stream(name).replacement.mode is ReplacementMode.APPEND


def test_app_ids_are_validated() -> None:
    tj = TenjinConnector()
    assert tj.app_ids({"api_token": "t", "app_ids": f"{DOCS_APP.upper()}, {DOCS_APP} {DOCS_OTHER_APP}"}) == (
        DOCS_APP,
        DOCS_OTHER_APP,
    )
    for bad in ("", "abc", f"{DOCS_APP}/../x", "5ca0d40e-a595-430d-bb99"):
        with pytest.raises(AuthError):
            tj.app_ids({"api_token": "t", "app_ids": bad})
    with pytest.raises(AuthError):
        tj.api_token({"api_token": " ", "app_ids": DOCS_APP})


# --- reports -----------------------------------------------------------------------------------------------


async def test_spend_report_asks_counts_with_every_parameter_explicit() -> None:
    api = FakeTenjinApi()
    tj = connector(api, ONLY)
    rows = await tj.report(client(api), SPEND_DAILY, DOCS_APP, *WINDOW)
    assert urlsplit(api.seen[0]).path == "/v2/reports/spend"
    assert query(api.seen[0]) == {
        "app_ids": DOCS_APP,
        "start_date": "2026-01-05",
        "end_date": "2026-01-07",
        "granularity": "daily",
        "group_by": "campaign,country",
        "metrics": "spend,impressions,clicks,installs,tracked_impressions,tracked_clicks,tracked_installs",
        "per_page": "1000",
        "page": "1",
        "cohort_strategy": "RELATIVE",
    }
    assert api.headers_seen[0]["Authorization"] == f"Bearer {DOCS_TOKEN}"
    assert len(rows) == 7
    first = rows[0]
    assert (first["source_date"], first["ad_network_name"], first["campaign_name"], first["country"]) == (
        date(2026, 1, 5),
        "Organic",
        "Organic",
        "TR",
    )
    spring = next(r for r in rows if r["campaign_name"] == "Spring Launch" and r["country"] == "TR")
    assert (spring["spend"], spring["installs"], spring["tracked_installs"], spring["currency"]) == (
        Decimal("15.000000000"),
        12,
        11,
        "USD",
    )
    assert (spring["ad_network_id"], spring["cohort_strategy"]) == (900011, "RELATIVE")
    assert spring["extra_columns"] is None  # icons and app store ids are display attributes, not data


async def test_every_page_is_read() -> None:
    api = FakeTenjinApi(page_size=2)
    tj = connector(api, ONLY)
    rows = await tj.report(client(api), SPEND_DAILY, DOCS_APP, *WINDOW)
    assert len(rows) == 7
    assert [query(u)["page"] for u in api.seen] == ["1", "2", "3", "4"]


async def test_ad_revenue_report_keeps_revenue_without_ratios() -> None:
    api = FakeTenjinApi()
    tj = connector(api, ONLY)
    rows = await tj.report(client(api), AD_REVENUE_DAILY, DOCS_APP, *WINDOW)
    q = query(api.seen[0])
    assert urlsplit(api.seen[0]).path == "/v2/reports/ad_revenue"
    assert (q["group_by"], q["metrics"], "cohort_strategy" in q) == (
        "channel,app,country",
        "ad_revenue,impressions,clicks",
        False,
    )
    assert [(r["source_date"], r["ad_network_name"], r["country"], r["ad_revenue"]) for r in rows] == [
        (date(2026, 1, 5), "Network One", "TR", Decimal("3.250000000")),
        (date(2026, 1, 5), "Network Two", "US", Decimal("1.100000000")),
        (date(2026, 1, 6), "Network One", "TR", Decimal("2.800000000")),
    ]
    assert rows[0]["platform"] == "ios"


async def test_cohort_metrics_are_one_vendor_computed_row_per_metric() -> None:
    api = FakeTenjinApi()
    tj = connector(api, ONLY)
    rows = await tj.report(client(api), COHORT_DAILY, DOCS_APP, *WINDOW)
    assert query(api.seen[0])["metrics"] == ",".join(COHORT_METRICS)
    assert {"users_7d", "total_rev_30d", "retention_1d", "roas_7d"} <= set(COHORT_METRICS)
    assert len(rows) == 7 * len(COHORT_METRICS)
    assert all(r["vendor_computed"] for r in rows)
    spring = {
        r["metric"]: r
        for r in rows
        if r["campaign_name"] == "Spring Launch" and r["country"] == "TR" and r["source_date"] == WINDOW[0]
    }
    assert spring["users_0d"]["value"] == Decimal("11.000000000")
    assert (spring["total_rev_30d"]["value"], spring["total_rev_30d"]["unit"]) == (Decimal("18.5"), "USD")
    assert spring["roas_7d"]["unit"] is None
    assert [spring[m]["metric_index"] for m in COHORT_METRICS] == list(range(len(COHORT_METRICS)))


async def test_drift_and_unasked_columns() -> None:
    with pytest.raises(BadResponse, match="schema drift"):
        spend_rows([{"app_id": DOCS_APP, "spend": 1}], DOCS_APP, "t")
    extra = spend_rows([{"date": "2026-01-05", "app_id": DOCS_APP, "cpi": 1.5}], DOCS_APP, "t")
    assert json.loads(extra[0]["extra_columns"]) == {"cpi": "1.5"}  # never computed, kept as sent
    other = spend_rows([{"date": "2026-01-05", "app_id": DOCS_OTHER_APP}], DOCS_APP, "t")
    assert other == []  # another app's row is never this pull's (U-09)
    with pytest.raises(BadResponse):
        page(b'{"data": {"x": 1}}', "t")


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (FakeTenjinApi(status=401), AuthError),
        (FakeTenjinApi(expired=True), AuthError),
        (FakeTenjinApi(status=429), RateLimited),
    ],
)
async def test_errors_map_to_the_shared_kinds(api: FakeTenjinApi, error: type[Exception]) -> None:
    with pytest.raises(error):
        await connector(api).pull(client(api), *WINDOW)


async def test_an_unknown_app_is_a_rejected_request() -> None:
    api = FakeTenjinApi()
    tj = connector(api, {"api_token": DOCS_TOKEN, "app_ids": "11111111-2222-4333-8444-555555555555"})
    with pytest.raises(RequestRejected):
        await tj.detect_access(client(api))


async def test_windows_split_and_one_pull_per_window_also_without_rows(tmp_path: Path) -> None:
    api = FakeTenjinApi()
    tj = connector(api, ONLY)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await tj.pull_stream_to_lake(
        client(api), writer, SPEND_DAILY, date(2026, 1, 1), date(2026, 3, 1)
    )
    assert [(r.window_start, r.window_end) for r in records] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 3, 1)),
    ]


# --- plan detection ----------------------------------------------------------------------------------------


async def test_plan_detection_tests_each_app_and_stream_once() -> None:
    api = FakeTenjinApi()
    tj = connector(api)
    found = await tj.detect_access(client(api))
    assert {app: [(r["checked_stream"], r["access"]) for r in rows] for app, rows in found.items()} == {
        DOCS_APP: [
            (SPEND_DAILY, "available"),
            (AD_REVENUE_DAILY, "available"),
            (COHORT_DAILY, "available"),
            ("skan_ad_network_daily", "available"),
            ("sk_ad_network_daily", "plan_or_permission"),
            ("skan_apple_daily", "available"),
        ],
        DOCS_OTHER_APP: [
            (SPEND_DAILY, "plan_or_permission"),
            (AD_REVENUE_DAILY, "plan_or_permission"),
            (COHORT_DAILY, "plan_or_permission"),
            ("skan_ad_network_daily", "available"),
            ("sk_ad_network_daily", "available"),
            ("skan_apple_daily", "available"),
        ],
    }
    per_app = [SPEND_PATH, AD_REVENUE_PATH, SPEND_PATH, *SKAN_PATHS]
    assert [(p, a, s) for p, a, s, _ in api.requests] == [
        (path, app, "2026-01-07") for app in (DOCS_APP, DOCS_OTHER_APP) for path in per_app
    ]
    assert tj.denied == {(DOCS_OTHER_APP, s) for s in (SPEND_DAILY, AD_REVENUE_DAILY, COHORT_DAILY)} | {
        (DOCS_APP, "sk_ad_network_daily")
    }
    assert found[DOCS_OTHER_APP][0]["http_status"] == 403


async def test_plan_detection_disables_only_the_refused_stream(tmp_path: Path) -> None:
    account = docs_sample()
    account.denied = {(DOCS_APP, AD_REVENUE_PATH)}
    api = FakeTenjinApi(account=account)
    tj = connector(api, ONLY)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [access] = await tj.pull_stream_to_lake(client(api), writer, PLAN_ACCESS, *WINDOW)
    assert access.account_id == DOCS_APP
    api.requests.clear()
    pulled = [
        r
        for stream in (SPEND_DAILY, AD_REVENUE_DAILY, COHORT_DAILY)
        for r in await tj.pull_stream_to_lake(client(api), writer, stream, *WINDOW)
    ]
    assert [r.stream for r in pulled] == [SPEND_DAILY, COHORT_DAILY]
    assert {req[0] for req in api.requests} == {SPEND_PATH}  # the refused report is never asked


async def test_a_data_pull_refused_with_403_is_recorded_and_skipped(tmp_path: Path) -> None:
    api = FakeTenjinApi()
    tj = connector(api)  # no detection ran yet
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await tj.pull_stream_to_lake(client(api), writer, SPEND_DAILY, *WINDOW)
    assert [(r.stream, r.account_id) for r in records] == [
        (SPEND_DAILY, DOCS_APP),
        (PLAN_ACCESS, DOCS_OTHER_APP),
    ]
    api.requests.clear()
    await tj.pull_stream_to_lake(client(api), writer, SPEND_DAILY, *WINDOW)
    assert all(req[1] == DOCS_APP for req in api.requests)  # not asked again


async def test_detection_enables_a_stream_again_after_an_upgrade() -> None:
    account = docs_sample()
    api = FakeTenjinApi(account=account)
    tj = connector(api)
    await tj.detect_access(client(api))
    assert (DOCS_OTHER_APP, SPEND_DAILY) in tj.denied
    account.denied.clear()
    await tj.detect_access(client(api))
    assert tj.denied == set()


async def test_connection_test_names_streams_and_fails_when_nothing_is_readable() -> None:
    check = await connector().test_connection(BOTH)
    assert check.message.startswith("Tenjin token works for 2 app(s).")
    assert (
        f"{DOCS_APP}: readable spend_daily, ad_revenue_daily, cohort_daily, skan_ad_network_daily, "
        "skan_apple_daily." in check.message
    )
    assert f"{DOCS_APP}: refused sk_ad_network_daily" in check.message
    assert f"{DOCS_OTHER_APP}: refused spend_daily, ad_revenue_daily, cohort_daily" in check.message
    with pytest.raises(PermissionMissing, match="every app"):
        await connector(FakeTenjinApi(account=refused_everything())).test_connection(
            {"api_token": DOCS_TOKEN, "app_ids": DOCS_OTHER_APP}
        )
    with pytest.raises(AuthError):
        await connector().test_connection({**BOTH, "api_token": "wrong-token-000000000000"})
    parts = await connector().discover(BOTH)
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("mmp_app", DOCS_APP),
        ("mmp_app", DOCS_OTHER_APP),
    ]


# --- history -----------------------------------------------------------------------------------------------


async def test_history_start_is_measured_and_bounds_the_backfill(tmp_path: Path) -> None:
    api = FakeTenjinApi()
    tj = connector(api, ONLY)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [rec] = await tj.pull_stream_to_lake(client(api), writer, HISTORY_START, *WINDOW)
    assert rec.stream == HISTORY_START
    asked = [(query(u)["granularity"], query(u)["start_date"], query(u)["end_date"]) for u in api.seen]
    assert asked == [("monthly", "2014-01-01", "2026-01-07"), ("daily", "2026-01-01", "2026-01-07")]
    assert all(query(u)["omit_blank_rows"] == "true" for u in api.seen)
    row = await tj.history_start(client(api), DOCS_APP)
    assert row["earliest_day"] == date(2026, 1, 5)
    api.requests.clear()
    floor = {DOCS_APP: row["earliest_day"]}
    records = await tj.pull_stream_to_lake(
        client(api), writer, SPEND_DAILY, date(2025, 12, 1), date(2026, 1, 7), history_floor=floor
    )
    assert [(r.window_start, r.window_end) for r in records] == [WINDOW]
    assert api.requests == [(SPEND_PATH, DOCS_APP, "2026-01-05", "2026-01-07")]


# --- models ------------------------------------------------------------------------------------------------


async def test_models_fill_the_core_tables_of_the_project(data_dir: Path) -> None:
    api = FakeTenjinApi()
    tj = connector(api)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    for stream in (PLAN_ACCESS, SPEND_DAILY, AD_REVENUE_DAILY, COHORT_DAILY):
        await tj.pull_stream_to_lake(client(api), writer, stream, *WINDOW)
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT mmp, report, count(*), min(project_id), sum(installs)::INT, "  # test-side check only
            "count(total_revenue) FROM core.mmp_aggregate_daily GROUP BY ALL"
        ).fetchall() == [("tenjin", "spend", 7, "prj-weather", 97, 0)]
        assert conn.execute(
            "SELECT media_source, campaign, country, installs, total_cost FROM core.mmp_aggregate_daily "
            "WHERE source_date = DATE '2026-01-05' AND campaign = 'Spring Launch' ORDER BY country"
        ).fetchall() == [
            ("Network One", "Spring Launch", "TR", 11, Decimal("15.000000000")),
            ("Network One", "Spring Launch", "US", 4, Decimal("8.400000000")),
        ]
        assert conn.execute(
            "SELECT report, account_id, network_id, network, country, revenue, currency, project_id "
            "FROM core.ad_revenue_daily WHERE source = 'tenjin' ORDER BY source_date, network_id"
        ).fetchall() == [
            ("tenjin", DOCS_APP, "900011", "Network One", "TR", Decimal("3.250000000"), "USD", "prj-weather"),
            ("tenjin", DOCS_APP, "900012", "Network Two", "US", Decimal("1.100000000"), "USD", "prj-weather"),
            ("tenjin", DOCS_APP, "900011", "Network One", "TR", Decimal("2.800000000"), "USD", "prj-weather"),
        ]
        charts = conn.execute(
            "SELECT count(*), count(DISTINCT measure_name), bool_and(vendor_computed), min(project_id), "
            "min(chart_name) FROM core.vendor_charts WHERE provider = 'tenjin'"
        ).fetchone()
        assert charts == (7 * len(COHORT_METRICS), len(COHORT_METRICS), True, "prj-weather", "spend_cohort")
        segment = conn.execute(
            "SELECT segment_name, value, currency FROM core.vendor_charts WHERE provider = 'tenjin' "
            "AND source_date = DATE '2026-01-05' AND measure_name = 'total_rev_30d' AND segment_name LIKE "
            "'%Spring Launch%\"TR\"%'"
        ).fetchone()
        assert segment is not None
        assert json.loads(segment[0])["campaign_name"] == "Spring Launch"
        assert (segment[1], segment[2]) == (Decimal("18.500000000"), "USD")
        keys = conn.execute(
            "SELECT count(*) = count(DISTINCT (account_id, chart_name, source_date, measure_index, "
            "segment_index)) FROM core.vendor_charts WHERE provider = 'tenjin'"
        ).fetchone()
        assert keys == (True,)
        capabilities = conn.execute(
            "SELECT DISTINCT question_type, status, plan FROM meta.capabilities "
            "WHERE source = 'tenjin' AND basis = 'plan_detection' ORDER BY plan"
        ).fetchall()
        assert sorted(capabilities) == sorted(
            [
                ("campaign_cohort_ad_revenue", "vendor_modeled", COHORT_DAILY),
                ("campaign_cohort_ad_revenue", "unavailable", f"{COHORT_DAILY}:denied"),
                ("mmp_campaign_attribution", "available", SPEND_DAILY),
                ("mmp_campaign_attribution", "unavailable", f"{SPEND_DAILY}:denied"),
                ("skan_attribution", "available", "sk_ad_network_daily"),  # the second app
                ("skan_attribution", "unavailable", "sk_ad_network_daily:denied"),  # MagicWeather
                ("skan_attribution", "available", "skan_ad_network_daily"),
                ("skan_attribution", "available", "skan_apple_daily"),
            ]
        )


async def test_a_newer_pull_replaces_its_app_day(data_dir: Path) -> None:
    api = FakeTenjinApi()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector(api, ONLY).pull_stream_to_lake(client(api), writer, SPEND_DAILY, *WINDOW)
    await connector(api, ONLY).pull_stream_to_lake(client(api), writer, COHORT_DAILY, *WINDOW)
    account = docs_sample()
    account.spend[DOCS_APP] = [r for r in account.spend[DOCS_APP] if r["spend"] > 0]
    later = FakeTenjinApi(account=account)
    for stream in (SPEND_DAILY, COHORT_DAILY):
        await connector(later, ONLY).pull_stream_to_lake(
            client(later), writer, stream, date(2026, 1, 5), date(2026, 1, 5)
        )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT source_date, count(*) FROM core.mmp_aggregate_daily GROUP BY ALL ORDER BY 1"
        ).fetchall() == [(date(2026, 1, 5), 3), (date(2026, 1, 6), 2), (date(2026, 1, 7), 1)]
        assert conn.execute(
            "SELECT source_date, count(DISTINCT segment_index) FROM core.vendor_charts "
            "WHERE provider = 'tenjin' GROUP BY ALL ORDER BY 1"
        ).fetchall() == [(date(2026, 1, 5), 3), (date(2026, 1, 6), 2), (date(2026, 1, 7), 1)]


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        TenjinConnector(), *WINDOW, tmp_path / "f.json", transport=FakeTenjinApi(), salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        TJ_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        TJ_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(TJ_FIXTURE)
    assert committed == document
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"].get("Authorization") == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(TJ_FIXTURE))
    tj = TenjinConnector(now=lambda: NOW)
    replayed = make_client(tj.egress_domains, replay)
    first = await tj.pull(replayed, *WINDOW)
    assert await tj.pull(replayed, *WINDOW) == first  # T-02
    rows = await tj.report(replayed, SPEND_DAILY, DOCS_APP, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        TJ_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        TJ_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(TJ_GOLDEN.read_text(encoding="utf-8"))
    assert len(first) == len(rows) == 7
