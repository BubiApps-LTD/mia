# SPDX-License-Identifier: AGPL-3.0-only

"""C-02 Adapty (P6.02): declaration, the cloud export bucket, the Analytics Export API and the models.

- Declaration: a project-level revenue source, one connection per app, the export streams ``append`` by
  file listing, the analytics stream ``replace_scope`` by app day with a 30-day restatement.
- Export files: the kind comes from the header (events or paywall visits); columns are read by name, an
  unknown column is kept in ``extra_columns``, ``ip_address`` is never stored; times are UTC, amounts exact;
  the dedup key is ``profile_event_id`` or a stable hash without it.
- Bucket: one pull per new file (daily files and manual range exports alike), the read cursor, a re-run
  reads nothing, a wrong key names the missing permission and holds the connection (main path).
- Models: overlapping daily and manual exports give one ``core.revenue_events`` row per event and one
  ``core.paywall_events`` row per visit, with the event types mapped and the project of the ``adapty_app``
  binding; analytics land in ``core.vendor_charts`` as ``vendor_computed`` and a newer pull replaces its days.
- Analytics: request body and headers, one pull per window, an undocumented point shape stays in raw, a
  403 stops only the optional stream (plan detection, ADR-0030).
- The committed fixture (``fixture_origin: docs``) is the recorder's output of the docs sample and replays
  to the golden raw analytics rows twice; regenerate with ``MIA_REGENERATE_FIXTURES=1``.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.connectors.adapty import (
    ANALYTICS_STREAM,
    API_VERSION,
    CHARTS,
    EVENTS,
    PAYWALL_VISITS,
    AdaptyConnector,
)
from mia.connectors.adapty.analytics import ANALYTICS_SCHEMA, ANALYTICS_URL, parse_analytics
from mia.connectors.adapty.connector import PERMISSION_ANALYTICS, PERMISSION_EXPORT
from mia.connectors.adapty.export import (
    EVENTS_SCHEMA,
    PAYWALL_VISITS_SCHEMA,
    read_export_file,
)
from mia.connectors.adapty.fake import (
    DOCS_APP,
    EVENT_COLUMNS,
    VISIT_COLUMNS,
    FakeAdaptyApi,
    csv_bytes,
    docs_bucket,
    docs_credential,
    docs_daily_events,
    docs_daily_visits,
    docs_manual_events,
    event,
    world,
)
from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    PermissionMissing,
    make_client,
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter
from mia.state.projects import SELECTOR_TYPES, Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADAPTY_FIXTURE = FIXTURES / "connectors" / "adapty" / "2026-01-08_2026-01-10.json"
ADAPTY_GOLDEN = FIXTURES / "golden" / "adapty" / "raw_analytics.json"
WINDOW = (date(2026, 1, 8), date(2026, 1, 10))
FIXED_SALT = b"adapty-docs-fixture"
NOW = datetime(2026, 1, 11, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-adapty", "adapty", "project", "prj-weather", "Adapty", "active", None),),
    bindings=(Binding("prj-weather", "conn-adapty", "adapty", "adapty_app", DOCS_APP, "auto"),),
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 11, 6, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def connector(transport: Any = None, credential: dict[str, str] | None = None) -> AdaptyConnector:
    return AdaptyConnector(credential or docs_credential(), transport=transport or world(), now=lambda: NOW)


def client(transport: Any = None) -> Any:
    return make_client(AdaptyConnector().egress_domains, transport or world())


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_revenue_source_per_app() -> None:
    adapty = connector_by_id("adapty")
    assert isinstance(adapty, AdaptyConnector)
    spec = adapty.spec
    assert (spec.category, spec.connection_level, spec.auth.type) == (
        Category.REVENUE,
        ConnectionLevel.PROJECT,
        AuthType.API_KEY,
    )
    assert spec.auth.credential_schema["required"] == ["app_id"]
    assert adapty.egress_domains == {
        "api-admin.adapty.io", "api.adapty.io", "*.amazonaws.com", "storage.googleapis.com"
    }  # fmt: skip
    assert API_VERSION == "v1"
    assert f"/api/{API_VERSION}/" in ANALYTICS_URL
    assert {"secret_key", "export_secret"} <= adapty.secret_fields
    assert "adapty_app" in SELECTOR_TYPES
    assert set(adapty.RAW_SCHEMAS) == {EVENTS, PAYWALL_VISITS, ANALYTICS_STREAM, "paywall_configs"}


def test_streams_follow_the_declared_rules() -> None:
    spec = AdaptyConnector().spec
    for name in (EVENTS, PAYWALL_VISITS):
        stream = spec.stream(name)
        assert (stream.cursor, stream.replacement.mode) == (Cursor.FILE_LISTING, ReplacementMode.APPEND)
    analytics = spec.stream(ANALYTICS_STREAM)
    assert (analytics.cursor, analytics.replacement.mode) == (
        Cursor.DATE_WINDOW,
        ReplacementMode.REPLACE_SCOPE,
    )
    assert analytics.replacement.scope == ("account", "source_date")
    assert (analytics.max_window_days, analytics.restatement_days) == (31, 30)
    assert spec.rate_limit.requests_per_second <= 2  # 2 a second per app, shared by every key


# --- export files ------------------------------------------------------------------------------------------


def test_an_events_file_is_read_by_column_name() -> None:
    kind, rows = read_export_file("e.csv", csv_bytes(EVENT_COLUMNS, docs_daily_events()))
    assert kind == EVENTS
    by_key = {r["event_key"]: r for r in rows}
    assert sorted(by_key) == ["pe-0001", "pe-0002", "pe-0003"]
    renewal = by_key["pe-0002"]
    assert renewal["event_key_basis"] == "profile_event_id"
    assert renewal["event_datetime"] == datetime(2026, 1, 10, 11, 30, tzinfo=UTC)
    assert renewal["source_date"] == date(2026, 1, 10)
    assert (renewal["revenue_local"], renewal["currency"]) == (Decimal("299.990000000"), "TRY")
    assert renewal["revenue_usd"] == Decimal("9.990000000")
    assert renewal["profile_country"] == "TR"  # the export's profile_county (sic)
    assert "ip_address" not in renewal
    assert renewal["extra_columns"] is None
    assert by_key["pe-0003"]["event_datetime"] == datetime(2026, 1, 10, 15, tzinfo=UTC)
    assert by_key["pe-0003"]["revenue_usd"] == Decimal("-39.990000000")  # sign as exported
    pa.RecordBatch.from_pylist(rows, schema=EVENTS_SCHEMA)  # fits the raw schema


def test_an_unknown_column_is_kept_and_the_ip_address_is_not() -> None:
    columns = (*EVENT_COLUMNS, "new_vendor_field")
    _, rows = read_export_file("m.csv", csv_bytes(columns, docs_manual_events()))
    assert {r["extra_columns"] for r in rows} == {json.dumps({"new_vendor_field": "kept"})}
    assert all("203.0.113.7" not in json.dumps(r, default=str) for r in rows)


def test_without_profile_event_id_the_key_is_a_stable_hash() -> None:
    columns = [c for c in EVENT_COLUMNS if c != "profile_event_id"]
    rows = [event("prof-9", "subscription_renewed", "2026-01-10 10:00:00+00:00", transaction_id="t-9")]
    _, first = read_export_file("a.csv", csv_bytes(columns, rows))
    _, again = read_export_file("b.csv", csv_bytes(columns, rows))
    assert first[0]["event_key"] == again[0]["event_key"]
    assert first[0]["event_key"].startswith("h:")
    assert len(first[0]["event_key"]) == 34
    assert first[0]["event_key_basis"] == "profile_event_time_transaction"
    _, other = read_export_file("c.csv", csv_bytes(columns, [{**rows[0], "transaction_id": "t-10"}]))
    assert other[0]["event_key"] != first[0]["event_key"]


def test_a_paywall_visits_file_is_recognised_by_its_header() -> None:
    kind, rows = read_export_file("v.csv", csv_bytes(VISIT_COLUMNS, docs_daily_visits()))
    assert kind == PAYWALL_VISITS
    assert {r["developer_id"] for r in rows} == {"onboarding"}
    assert all(r["visit_key"].startswith("h:") for r in rows)
    pa.RecordBatch.from_pylist(rows, schema=PAYWALL_VISITS_SCHEMA)


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"a,b\n1,2\n", "neither an events nor a paywall visits file"),
        (csv_bytes(EVENT_COLUMNS, [event("p", "", "2026-01-10 10:00:00+00:00")]), "event_type is missing"),
        (csv_bytes(EVENT_COLUMNS, [event("p", "trial_started", "yesterday")]), "not a timestamp"),
        (csv_bytes(EVENT_COLUMNS, [event("p", "x", "2026-01-10", revenue_usd="lots")]), "not a number"),
        (b"\x1f\x8bbroken", "not a gzip file"),
    ],
)
def test_unreadable_files_are_bad_responses(data: bytes, problem: str) -> None:
    with pytest.raises(BadResponse, match=problem):
        read_export_file("x.csv", data)


def test_an_empty_file_has_no_kind_and_no_rows() -> None:
    assert read_export_file("x.csv", b"") == (None, [])


# --- the bucket --------------------------------------------------------------------------------------------


async def test_export_writes_one_pull_per_new_file_and_returns_the_cursor(tmp_path: Path) -> None:
    bucket = docs_bucket()
    adapty = connector(world(bucket), docs_credential(bucket))
    writer = LakeWriter(tmp_path / "lake")
    first = await adapty.pull_export_to_lake(client(world(bucket)), writer)
    assert [(r.stream, r.rows, r.account_id) for r in first.records] == [
        (EVENTS, 3, DOCS_APP),
        (PAYWALL_VISITS, 2, DOCS_APP),
        (EVENTS, 2, DOCS_APP),  # the manual range export is read like a daily file
        (PAYWALL_VISITS, 2, DOCS_APP),
    ]
    assert len(first.files_read) == 4  # README.txt is not an export file
    again = await adapty.pull_export_to_lake(client(world(bucket)), writer, first.files_read)
    assert (again.records, again.files_read) == ((), ())


async def test_a_wrong_bucket_key_names_the_permission_and_writes_nothing(tmp_path: Path) -> None:
    bucket = docs_bucket()
    adapty = connector(world(bucket), docs_credential(bucket, export_access_id="AKIAWRONG"))
    with pytest.raises(PermissionMissing) as caught:
        await adapty.pull_export_to_lake(client(world(bucket)), LakeWriter(tmp_path / "lake"))
    assert caught.value.permission == PERMISSION_EXPORT
    assert not caught.value.optional  # the export is the main path of the connection
    assert not list((tmp_path / "lake").rglob("*.parquet"))


def test_only_s3_and_gcs_buckets_and_an_app_id_are_accepted() -> None:
    with pytest.raises(AuthError, match="export_provider"):
        AdaptyConnector(docs_credential(export_provider="azure")).export_bucket()
    assert AdaptyConnector({"app_id": DOCS_APP, "secret_key": "secret_live_abcdefgh"}).export_bucket() is None
    with pytest.raises(AuthError, match="app_id"):
        _ = AdaptyConnector({"secret_key": "secret_live_abcdefgh"}).app_id


# --- analytics ---------------------------------------------------------------------------------------------


async def test_analytics_asks_each_chart_by_utc_day_with_the_api_key(tmp_path: Path) -> None:
    api = FakeAdaptyApi()
    records = await connector(world(api=api)).pull_analytics_to_lake(
        client(world(api=api)), LakeWriter(tmp_path / "lake"), *WINDOW
    )
    assert [(r.stream, r.rows, r.window_start, r.window_end) for r in records] == [
        (ANALYTICS_STREAM, 3 * 2 + 3 * 2, *WINDOW)  # revenue: 2 metrics x 3 days; installs: 2 stores x 3 days
    ]
    assert [b["chart_id"] for b in api.bodies] == list(CHARTS)
    assert api.bodies[0] == {
        "chart_id": "revenue",
        "filters": {"date": ["2026-01-08", "2026-01-10"]},
        "period_unit": "day",
        "date_type": "purchase_date",
        "format": "json",
    }
    headers = api.headers_seen[0]
    assert headers["Authorization"].startswith("Api-Key secret_")
    assert headers["Adapty-Tz"] == "UTC"


async def test_a_long_window_is_one_pull_per_31_days(tmp_path: Path) -> None:
    records = await connector().pull_analytics_to_lake(
        client(), LakeWriter(tmp_path / "lake"), date(2026, 1, 1), date(2026, 2, 15), charts=("revenue",)
    )
    assert [(r.window_start, r.window_end) for r in records] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 15)),
    ]


def test_points_of_an_undocumented_shape_stay_in_raw() -> None:
    body = {
        "data": {
            "mrr": {"metric_name": "MRR", "unit": "USD", "data": [["2026-01-09", "12.5"], {"x": 1}, "odd"]},
        }
    }
    rows = parse_analytics("mrr", body)
    assert [(r["source_date"], r["value"], r["item_json"]) for r in rows] == [
        (date(2026, 1, 9), Decimal("12.500000000"), '["2026-01-09", "12.5"]'),
        (None, None, '{"x": 1}'),
        (None, None, '"odd"'),
    ]
    pa.RecordBatch.from_pylist(rows, schema=ANALYTICS_SCHEMA)
    with pytest.raises(BadResponse, match="no data object"):
        parse_analytics("mrr", {"errors": []})


async def test_a_forbidden_analytics_key_stops_only_the_optional_stream(tmp_path: Path) -> None:
    api = FakeAdaptyApi(forbidden=True)
    with pytest.raises(PermissionMissing) as caught:
        await connector(world(api=api)).pull_analytics_to_lake(
            client(world(api=api)), LakeWriter(tmp_path / "lake"), *WINDOW
        )
    assert caught.value.permission == PERMISSION_ANALYTICS
    assert caught.value.optional
    assert not list((tmp_path / "lake").rglob("*.parquet"))
    check = await connector(world(api=api)).test_connection(docs_credential())
    assert f"not readable (optional; needs {PERMISSION_ANALYTICS})" in check.message
    assert "Export bucket mw-exports (s3) is readable and holds export files." in check.message


async def test_connection_test_and_discovery() -> None:
    check = await connector().test_connection(docs_credential())
    assert check.message.startswith(f"Adapty app {DOCS_APP}.")
    assert "The Analytics Export API is readable." in check.message
    wrong = docs_credential(secret_key="secret_live_wrongkey")  # noqa: S106 - a fake key
    with pytest.raises(AuthError, match="HTTP 401"):
        await connector().test_connection(wrong)
    with pytest.raises(AuthError, match="export bucket, the secret API key or both"):
        await connector().test_connection({"app_id": DOCS_APP})
    parts = await connector().discover(docs_credential())
    assert [(p.selector_type, p.selector_value) for p in parts] == [("adapty_app", DOCS_APP)]


# --- models ------------------------------------------------------------------------------------------------


async def test_overlapping_exports_give_one_event_and_one_visit_each_in_the_project(data_dir: Path) -> None:
    bucket = docs_bucket()
    adapty = connector(world(bucket), docs_credential(bucket))
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await adapty.pull_export_to_lake(client(world(bucket)), writer)
    await adapty.pull_analytics_to_lake(client(), writer, *WINDOW)
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT event_id, event_type, raw_event_type, CAST(price AS VARCHAR), currency, "
            "CAST(price_usd AS VARCHAR), amount_semantics, environment, country, project_id "
            "FROM core.revenue_events WHERE provider = 'adapty' ORDER BY occurred_at"
        ).fetchall() == [
            ("pe-0004", "initial_purchase", "subscription_started", "4.990000000", "USD", "4.990000000",
             "as_reported", "production", "US", "prj-weather"),
            ("pe-0001", "trial_start", "trial_started", None, "USD", None, "as_reported", "production", "US",
             "prj-weather"),
            ("pe-0002", "renewal", "subscription_renewed", "299.990000000", "TRY", "9.990000000",
             "as_reported", "production", "TR", "prj-weather"),
            ("pe-0003", "refund", "subscription_refunded", "-36.990000000", "EUR", "-39.990000000",
             "as_reported", "production", "DE", "prj-weather"),
        ]  # fmt: skip
        assert conn.execute(
            "SELECT count(*), count(DISTINCT event_id), min(placement_id), min(project_id) "
            "FROM core.paywall_events"
        ).fetchall() == [(3, 3, "onboarding", "prj-weather")]
        assert conn.execute(
            "SELECT chart_name, measure_name, count(*), bool_and(vendor_computed), min(currency), "
            "min(project_id) FROM core.vendor_charts WHERE provider = 'adapty' "
            "GROUP BY chart_name, measure_name ORDER BY chart_name, measure_name"
        ).fetchall() == [
            ("installs", "Installs", 6, True, None, "prj-weather"),
            ("revenue", "Proceeds", 3, True, "USD", "prj-weather"),
            ("revenue", "Revenue", 3, True, "USD", "prj-weather"),
        ]
        assert conn.execute(
            "SELECT dataset FROM meta.datasets WHERE dataset = 'core.paywall_events'"
        ).fetchall() == [("core.paywall_events",)]


async def test_a_newer_analytics_pull_replaces_the_days_of_its_window(data_dir: Path) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector().pull_analytics_to_lake(client(), writer, *WINDOW, charts=("revenue",))

    class Recomputed(FakeAdaptyApi):
        async def __call__(self, request: Any) -> Any:
            response = await super().__call__(request)
            body = json.loads(bytes(response.body))  # type: ignore[arg-type]
            for metric in body["data"].values():
                for point in metric["data"]:
                    point["value"] = 99
            return type(response)(response.status, json.dumps(body).encode(), response.headers)

    api = Recomputed()
    await connector(world(api=api)).pull_analytics_to_lake(
        client(world(api=api)), writer, date(2026, 1, 10), date(2026, 1, 10), charts=("revenue",)
    )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT CAST(source_date AS VARCHAR), CAST(value AS VARCHAR) FROM core.vendor_charts "
            "WHERE provider = 'adapty' AND measure_name = 'Revenue' ORDER BY source_date"
        ).fetchall() == [
            ("2026-01-08", "18.000000000"),
            ("2026-01-09", "19.000000000"),
            ("2026-01-10", "99.000000000"),
        ]


def test_declared_streams_without_a_pull_are_empty_stand_ins() -> None:
    declared = declared_raw_schemas()
    assert {f"adapty__{s}" for s in (EVENTS, PAYWALL_VISITS, ANALYTICS_STREAM)} <= set(declared)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        AdaptyConnector(), *WINDOW, tmp_path / "f.json", transport=FakeAdaptyApi(), salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADAPTY_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ADAPTY_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ADAPTY_FIXTURE)
    assert committed == document
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"].get("Authorization") == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(ADAPTY_FIXTURE))
    adapty = AdaptyConnector(now=lambda: NOW)
    replayed = make_client(adapty.egress_domains, replay)
    first = await adapty.pull(replayed, *WINDOW)
    assert await adapty.pull(replayed, *WINDOW) == first  # T-02
    ((_, rows),) = await adapty.analytics(replayed, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADAPTY_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        ADAPTY_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(ADAPTY_GOLDEN.read_text(encoding="utf-8"))
    assert len(first) == len(rows) == 12
