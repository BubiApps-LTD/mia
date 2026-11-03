# SPDX-License-Identifier: AGPL-3.0-only

"""C-03 Superwall (P6.03): declaration, the Query API statements, the schema check, the lake and the models.

- Declaration: a project-level revenue source; one connection names its organization, key and the
  project's application ids; hourly date-window streams with a 48-hour re-read (``restatement_days: 2``) and
  one-day statements (``max_window_days: 1``, far under the 20 GB per-query ceiling), ``replace_scope`` by
  application day; ``history_start`` per application.
- Statements: read-only SELECT/DESCRIBE only, ``FINAL`` on the deduplicated revenue and aggregating hourly
  tables and not on the raw events, UTC day bounds, times rendered in UTC, aggregate states finalized by
  ClickHouse, numeric application ids unquoted, pages until a short page.
- Schema check (ADR-0030): ``DESCRIBE`` before each pull; a missing or retyped pinned column stops the
  stream (``SchemaDrift``), a new column is kept in raw.
- History start: the earliest row of each table is recorded with its caveat and backfill never asks for an
  older day.
- Errors: 401 → ``AuthError``, 403 → ``PermissionMissing`` naming ``data:read``, 429 → ``RateLimited``.
- Models: paywall open/close/decline events in ``core.paywall_events`` (deduplicated, sandbox left in raw,
  placement, ``superwall_app`` project); the hourly summary in ``core.vendor_charts`` as ``vendor_computed``,
  a newer pull replacing its days.
- The committed fixture (``fixture_origin: docs``) is the recorder's output of the docs sample and replays
  to the golden raw event rows twice; regenerate with ``MIA_REGENERATE_FIXTURES=1``.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.connectors.base import (
    AuthError,
    Category,
    ConnectionLevel,
    PermissionMissing,
    RateLimited,
    make_client,
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.connectors.superwall import (
    API_VERSION,
    EVENTS,
    HISTORY_START,
    HOURLY_SUMMARY,
    TABLES,
    TRANSACTIONS,
    SchemaDrift,
    SuperwallConnector,
)
from mia.connectors.superwall.connector import DOCS_APP, PERMISSION
from mia.connectors.superwall.fake import (
    EVENT_COLUMNS,
    OTHER_APP,
    FakeSuperwallApi,
    docs_credential,
    statements_of,
)
from mia.connectors.superwall.query import check_schema, query_url, type_family
from mia.lake.writer import LakeWriter
from mia.state.projects import SELECTOR_TYPES, Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SW_FIXTURE = FIXTURES / "connectors" / "superwall" / "2026-01-08_2026-01-10.json"
SW_GOLDEN = FIXTURES / "golden" / "superwall" / "raw_events.json"
WINDOW = (date(2026, 1, 8), date(2026, 1, 10))
FIXED_SALT = b"superwall-docs-fixture"
NOW = datetime(2026, 1, 11, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-sw", "superwall", "project", "prj-weather", "Superwall", "active", None),),
    bindings=(Binding("prj-weather", "conn-sw", "superwall", "superwall_app", DOCS_APP, "auto"),),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def connector(
    api: FakeSuperwallApi | None = None, credential: dict[str, str] | None = None, **kw: Any
) -> SuperwallConnector:
    return SuperwallConnector(
        credential or docs_credential(), transport=api or FakeSuperwallApi(), now=lambda: NOW, **kw
    )


def client(api: FakeSuperwallApi) -> Any:
    return make_client(SuperwallConnector().egress_domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_revenue_source_of_named_applications() -> None:
    sw = connector_by_id("superwall")
    assert isinstance(sw, SuperwallConnector)
    spec = sw.spec
    assert (spec.category, spec.connection_level, spec.auth.type) == (
        Category.REVENUE,
        ConnectionLevel.PROJECT,
        AuthType.API_KEY,
    )
    assert spec.auth.credential_schema["required"] == ["organization_id", "api_key", "application_ids"]
    assert sw.egress_domains == {"api.superwall.com"}
    assert API_VERSION == "v2"
    assert f"/{API_VERSION}/organizations/" in query_url("x")
    assert "api_key" in sw.secret_fields
    assert "appUserId" in sw.personal_fields
    assert "superwall_app" in SELECTOR_TYPES
    assert set(sw.RAW_SCHEMAS) == {EVENTS, TRANSACTIONS, HOURLY_SUMMARY, HISTORY_START, "paywall_configs"}


def test_streams_are_hourly_with_a_48_hour_reread_and_one_day_statements() -> None:
    spec = SuperwallConnector().spec
    for name in (EVENTS, TRANSACTIONS, HOURLY_SUMMARY):
        stream = spec.stream(name)
        assert stream.cursor is Cursor.DATE_WINDOW
        assert stream.max_window_days == 1
        assert stream.restatement_days == 2  # 48 hours
        assert stream.schedule.every == timedelta(hours=1)
        assert stream.replacement.mode is ReplacementMode.REPLACE_SCOPE
        assert stream.replacement.scope == ("account", "source_date")
    history = spec.stream(HISTORY_START)
    assert history.cursor is Cursor.FULL_SNAPSHOT
    assert history.replacement.scope == ("account",)


def test_application_ids_are_validated() -> None:
    assert SuperwallConnector(docs_credential(application_ids="4021, 4022")).application_ids() == (
        "4021",
        "4022",
    )
    with pytest.raises(AuthError):
        SuperwallConnector(docs_credential(application_ids="4021'; DROP")).application_ids()
    with pytest.raises(AuthError):
        SuperwallConnector(docs_credential(application_ids="")).application_ids()
    with pytest.raises(AuthError):
        SuperwallConnector(docs_credential(organization_id="")).organization_id()


# --- statements and schema ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ch_type", "family"),
    [
        ("LowCardinality(String)", "string"),
        ("Nullable(String)", "string"),
        ("DateTime64(3, 'UTC')", "time"),
        ("UInt64", "int"),
        ("Bool", "bool"),
        ("Float64", "number"),
        ("AggregateFunction(uniq, String)", "aggregate"),
        ("Map(String, String)", "structured"),
    ],
)
def test_type_families(ch_type: str, family: str) -> None:
    assert type_family(ch_type) == family


async def test_each_utc_day_is_one_statement_with_final_only_where_needed(tmp_path: Path) -> None:
    api = FakeSuperwallApi()
    sw = connector(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    for stream in (EVENTS, TRANSACTIONS, HOURLY_SUMMARY):
        await sw.pull_stream_to_lake(client(api), writer, stream, *WINDOW)
    describes = statements_of(api, "describe")
    selects = statements_of(api, "select")
    assert describes == [
        f"DESCRIBE TABLE {TABLES[s].table} FORMAT JSON" for s in (EVENTS, TRANSACTIONS, HOURLY_SUMMARY)
    ]
    assert len(selects) == 9  # three streams x three UTC days
    assert all(s.startswith(("SELECT ", "DESCRIBE ")) for s in api.statements)
    events = [s for s in selects if "FROM sw.events_rep " in s]
    assert len(events) == 3
    assert not any("FINAL" in s for s in events)
    assert all(
        "FROM open_revenue.attributed_events_by_ts_rep FINAL " in s for s in selects if "open_revenue" in s
    )
    assert all("FROM sw.events_hr_agg FINAL " in s for s in selects if "events_hr_agg" in s)
    first = events[0]
    assert "`applicationId` = 4021 " in first  # UInt64 column: unquoted literal
    assert (
        "`ts` >= toDateTime('2026-01-08 00:00:00', 'UTC') AND `ts` < toDateTime('2026-01-09 00:00:00', 'UTC')"
        in first
    )
    assert "toString(toDateTime64(`ts`, 6), 'UTC') AS `utc__ts`" in first
    assert first.endswith("FORMAT JSON")
    hourly = next(s for s in selects if "events_hr_agg" in s)
    assert "finalizeAggregation(`users`) AS `fin__users`" in hourly
    assert all(h.get("Authorization") == "Bearer sw_fixture_notarealkey" for h in api.headers_seen)


async def test_pages_are_read_until_a_short_page() -> None:
    api = FakeSuperwallApi()
    sw = connector(api, page_rows=2)
    described = await sw.describe(client(api), TABLES[EVENTS])
    rows = await sw.stream_rows(client(api), EVENTS, described, DOCS_APP, date(2026, 1, 9), date(2026, 1, 9))
    assert [r["name"] for r in rows] == [
        "paywall_open",
        "paywall_close",
        "transaction_complete",
        "user_attributes",
    ]
    pages = [s for s in statements_of(api, "select")]
    assert [s.rsplit("LIMIT ", 1)[1] for s in pages] == [
        "2 OFFSET 0 FORMAT JSON",
        "2 OFFSET 2 FORMAT JSON",
        "2 OFFSET 4 FORMAT JSON",
    ]


async def test_a_missing_or_retyped_pinned_column_stops_the_stream(tmp_path: Path) -> None:
    for columns, problem in [
        ([c for c in EVENT_COLUMNS if c[0] != "appUserId"], "appUserId is missing"),
        ([(n, "String" if n == "ts" else t) for n, t in EVENT_COLUMNS], "ts is String"),
    ]:
        api = FakeSuperwallApi()
        api.tables["sw.events_rep"] = (columns, api.tables["sw.events_rep"][1])
        writer = LakeWriter(tmp_path / problem.split()[0], clock=Clock())
        with pytest.raises(SchemaDrift, match=problem):
            await connector(api).pull_stream_to_lake(client(api), writer, EVENTS, *WINDOW)
        assert statements_of(api, "select") == []  # nothing read, nothing written


def test_a_new_column_is_not_drift() -> None:
    described = (*EVENT_COLUMNS, ("brandNew", "String"))
    assert check_schema(TABLES[EVENTS], tuple(described)) == ("sdkVersion", "brandNew")


async def test_event_rows_are_utc_keyed_and_keep_unknown_columns() -> None:
    api = FakeSuperwallApi()
    sw = connector(api)
    described = await sw.describe(client(api), TABLES[EVENTS])
    rows = await sw.stream_rows(
        client(api), EVENTS, described, DOCS_APP, date(2026, 1, 10), date(2026, 1, 10)
    )
    assert [(r["name"], r["ts"], r["is_sandbox"]) for r in rows] == [
        ("paywall_open", datetime(2026, 1, 10, 8, tzinfo=UTC), True),
        ("paywall_decline", datetime(2026, 1, 10, 9, 30, tzinfo=UTC), False),
        ("paywall_decline", datetime(2026, 1, 10, 9, 30, tzinfo=UTC), False),
    ]
    assert rows[1]["event_key"] == rows[2]["event_key"] != rows[0]["event_key"]
    assert rows[0]["source_date"] == date(2026, 1, 10)
    assert rows[0]["source_tz"] == "UTC"
    assert json.loads(rows[0]["extra_columns"]) == {"sdkVersion": "4.0.0"}
    assert all(r["application_id"] == DOCS_APP for r in rows)  # the other application is not read


async def test_transactions_keep_exact_prices_and_hourly_values_are_long() -> None:
    api = FakeSuperwallApi()
    sw = connector(api)
    tx = await sw.stream_rows(
        client(api), TRANSACTIONS, await sw.describe(client(api), TABLES[TRANSACTIONS]), DOCS_APP, *WINDOW
    )
    assert [(r["price"], r["store"], r["integration"], json.loads(r["extra_columns"])) for r in tx] == [
        (Decimal("9.990000000"), "APP_STORE", None, {"currency": "USD"}),
        (Decimal("4.990000000"), "PLAY_STORE", "revenue_cat", {"currency": "EUR"}),
    ]
    hourly = await sw.stream_rows(
        client(api), HOURLY_SUMMARY, await sw.describe(client(api), TABLES[HOURLY_SUMMARY]), DOCS_APP, *WINDOW
    )
    assert [
        (r["hour_at"].hour, json.loads(r["dimensions"]), r["measure_index"], r["measure_name"], r["value"])
        for r in hourly
    ] == [
        (10, {"name": "paywall_open"}, 0, "events", Decimal("1.000000000")),
        (10, {"name": "paywall_open"}, 1, "users", Decimal("1.000000000")),
        (10, {"name": "paywall_close"}, 0, "events", Decimal("1.000000000")),
        (10, {"name": "paywall_close"}, 1, "users", Decimal("1.000000000")),
        (8, {"name": "paywall_open"}, 0, "events", Decimal("1.000000000")),
        (8, {"name": "paywall_open"}, 1, "users", Decimal("1.000000000")),
    ]


# --- lake, history start, backfill -------------------------------------------------------------------------


async def test_one_pull_per_application_and_day_also_without_rows(tmp_path: Path) -> None:
    api = FakeSuperwallApi()
    sw = connector(api, docs_credential(application_ids=f"{DOCS_APP},{OTHER_APP}"))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await sw.pull_stream_to_lake(client(api), writer, EVENTS, *WINDOW)
    assert len(records) == 6  # 2 applications x 3 days; 2026-01-08 has no row but is still a pull (V-02)


async def test_history_start_is_measured_and_backfill_never_asks_older_days(tmp_path: Path) -> None:
    api = FakeSuperwallApi()
    sw = connector(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    starts = await sw.history_starts(client(api))
    assert starts == {
        DOCS_APP: {
            EVENTS: datetime(2026, 1, 9, 10, tzinfo=UTC),
            TRANSACTIONS: datetime(2026, 1, 9, 10, 1, 30, tzinfo=UTC),
            HOURLY_SUMMARY: datetime(2026, 1, 9, 10, tzinfo=UTC),
        }
    }
    api.statements.clear()
    records = await sw.backfill_to_lake(client(api), writer, EVENTS, date(2026, 1, 10))
    assert len(records) == 1 + 2  # the history_start pull, then 2026-01-10 and 2026-01-09 (newest first)
    windows = [s.split("`ts` >= toDateTime('", 1)[1][:10] for s in statements_of(api, "select")]
    assert windows == ["2026-01-10", "2026-01-09"]
    floor = await sw.pull_stream_to_lake(
        client(api), writer, EVENTS, date(2025, 1, 1), date(2026, 1, 9), history_floor=date(2026, 1, 9)
    )
    assert len(floor) == 1


async def test_history_start_rows_carry_the_caveat(data_dir: Path) -> None:
    api = FakeSuperwallApi()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector(api).pull_history_to_lake(client(api), writer)
    with build(data_dir) as conn:
        rows = conn.execute(
            "SELECT table_stream, table_name, CAST(earliest_at AS VARCHAR), caveat "
            "FROM raw.superwall__history_start ORDER BY table_stream"
        ).fetchall()
    assert [r[:2] for r in rows] == [
        (EVENTS, "sw.events_rep"),
        (HOURLY_SUMMARY, "sw.events_hr_agg"),
        (TRANSACTIONS, "open_revenue.attributed_events_by_ts_rep"),
    ]
    assert all("publishes no retention period" in r[3] for r in rows)


# --- errors and source card --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (FakeSuperwallApi(key="another-key"), AuthError),
        (FakeSuperwallApi(forbidden=True), PermissionMissing),
        (FakeSuperwallApi(status=429), RateLimited),
    ],
)
async def test_errors_map_to_the_shared_kinds(api: FakeSuperwallApi, error: type[Exception]) -> None:
    with pytest.raises(error) as caught:
        await connector(api).pull(client(api), *WINDOW)
    if isinstance(caught.value, PermissionMissing):
        assert caught.value.permission == PERMISSION
        assert "data:read" in str(caught.value)


async def test_connection_test_and_discovery() -> None:
    api = FakeSuperwallApi()
    sw = SuperwallConnector(transport=api)
    check = await sw.test_connection(docs_credential(application_ids=f"{DOCS_APP},{OTHER_APP}"))
    assert "docs-org is readable with data:read" in check.message
    assert "2 application(s)" in check.message
    assert len(statements_of(api, "describe")) == 3
    parts = await sw.discover(docs_credential(application_ids=f"{DOCS_APP},{OTHER_APP}"))
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("superwall_app", DOCS_APP),
        ("superwall_app", OTHER_APP),
    ]


# --- models ------------------------------------------------------------------------------------------------


async def test_paywall_events_and_hourly_summaries_in_the_project(data_dir: Path) -> None:
    api = FakeSuperwallApi()
    sw = connector(api, docs_credential(application_ids=f"{DOCS_APP},{OTHER_APP}"))
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    for stream in (EVENTS, TRANSACTIONS, HOURLY_SUMMARY):
        await sw.pull_stream_to_lake(client(api), writer, stream, *WINDOW)
    # the hourly re-read of the last 48 hours writes the same days again: the newest pull replaces them
    for stream in (EVENTS, HOURLY_SUMMARY):
        await sw.pull_stream_to_lake(client(api), writer, stream, date(2026, 1, 9), date(2026, 1, 10))
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT account_id, event_type, strftime(timezone('UTC', occurred_at), '%H:%M'), user_key, "
            "placement_id, project_id "
            "FROM core.paywall_events WHERE provider = 'superwall' ORDER BY occurred_at"
        ).fetchall() == [
            (DOCS_APP, "paywall_view", "10:00", "u-0001", "onboarding_done", "prj-weather"),
            (DOCS_APP, "paywall_close", "10:01", "u-0001", "onboarding_done", "prj-weather"),
            (OTHER_APP, "paywall_view", "08:30", "u-0009", "launch", None),
            (DOCS_APP, "paywall_decline", "09:30", "u-0002", "settings_opened", "prj-weather"),
        ]  # the sandbox open and the replica copy of the decline are not in core
        assert conn.execute(
            "SELECT account_id, resolution, measure_name, count(*), bool_and(vendor_computed), "
            "min(project_id) "
            "FROM core.vendor_charts WHERE provider = 'superwall' "
            "GROUP BY ALL ORDER BY account_id, measure_name"
        ).fetchall() == [
            (DOCS_APP, "hour", "events", 3, True, "prj-weather"),
            (DOCS_APP, "hour", "users", 3, True, "prj-weather"),
            (OTHER_APP, "hour", "events", 1, True, None),
            (OTHER_APP, "hour", "users", 1, True, None),
        ]
        assert conn.execute("SELECT count(*) FROM raw.superwall__transactions").fetchone() == (
            2,
        )  # kept in raw until P6.10 pins its columns; no core model reads it


async def test_a_newer_pull_replaces_its_day_in_full(data_dir: Path) -> None:
    api = FakeSuperwallApi()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector(api).pull_stream_to_lake(client(api), writer, EVENTS, *WINDOW)
    later = FakeSuperwallApi()
    cols, rows = later.tables["sw.events_rep"]
    later.tables["sw.events_rep"] = (cols, [r for r in rows if r["name"] != "paywall_close"])
    await connector(later).pull_stream_to_lake(
        client(later), writer, EVENTS, date(2026, 1, 9), date(2026, 1, 9)
    )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT event_type FROM core.paywall_events WHERE provider = 'superwall' ORDER BY occurred_at"
        ).fetchall() == [("paywall_view",), ("paywall_decline",)]


def test_declared_streams_without_a_pull_are_empty_stand_ins() -> None:
    assert {f"superwall__{s}" for s in (EVENTS, TRANSACTIONS, HOURLY_SUMMARY, HISTORY_START)} <= set(
        declared_raw_schemas()
    )


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        SuperwallConnector(), *WINDOW, tmp_path / "f.json", transport=FakeSuperwallApi(), salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        SW_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        SW_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(SW_FIXTURE)
    assert committed == document
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"].get("Authorization") == "[REDACTED]" for e in committed["exchanges"])
    users = [
        row.get("appUserId")
        for e in committed["exchanges"]
        for row in e["response"].get("json", {}).get("data", [])
        if "appUserId" in row
    ]
    assert users
    assert all(str(u).startswith("pii:") for u in users)


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(SW_FIXTURE))
    sw = SuperwallConnector(now=lambda: NOW)
    replayed = make_client(sw.egress_domains, replay)
    first = await sw.pull(replayed, *WINDOW)
    assert await sw.pull(replayed, *WINDOW) == first  # T-02
    described = await sw.describe(replayed, TABLES[EVENTS])
    rows = [
        r
        for first_day, last_day in [(d, d) for d in (date(2026, 1, 8), date(2026, 1, 9), date(2026, 1, 10))]
        for r in await sw.stream_rows(replayed, EVENTS, described, DOCS_APP, first_day, last_day)
    ]
    shown = [
        {k: (v.isoformat() if isinstance(v, date | datetime) else v) for k, v in r.items()} for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        SW_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        SW_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(SW_GOLDEN.read_text(encoding="utf-8"))
    assert len(first) == len(rows) == 7
