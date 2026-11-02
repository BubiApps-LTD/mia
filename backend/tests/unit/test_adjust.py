# SPDX-License-Identifier: AGPL-3.0-only

"""C-15 Adjust (P6.06): declaration, plan detection, Report Service pulls, history, upload bucket, models.

- Declaration: a project-level MMP source; one connection names an API token and the project's app tokens,
  optionally the user's own upload bucket (S3/GCS); ``report_daily`` re-reads 14 days in windows of at most
  31 days; ``raw_activities`` reads one file per pull (append).
- Report Service: ``parquet_report`` (brotli Parquet) with ``cohort_maturity``, ``attribution_source``,
  ``attribution_types``, ``utc_offset`` and ``currency`` set explicitly, one app per request; the JSON
  variant with the same parameters gives the same rows (it serves the recorder); 204 is no row; a missing
  ``day`` or ``app_token`` is schema drift.
- Plan detection (ADR-0030): one one-day test call per app; 403 marks the app ``plan_or_permission`` and
  disables it (a data pull refused with 403 is recorded and skipped, never failed, and not asked again);
  the connection test fails only when every app is refused and no bucket is configured.
- History: the earliest day that answers is recorded and no older day is asked.
- Upload bucket: one pull per uploaded file of a named app (other apps' files are never read, U-09), the
  user's CSV definition read by placeholder name, ``ip_address`` never stored, a file without
  ``{activity_kind}``/``{created_at}`` writes nothing.
- Models: ``core.mmp_aggregate_daily`` (``mmp`` adjust, the asked attribution parameters per row),
  ``core.mmp_installs`` and ``core.mmp_events`` from the upload with the ``mmp_app`` project and Meta
  fields only in the hidden ``meta_amm_fields``; a newer report pull replaces its app day.
- The committed fixture (``fixture_origin: docs``) is the recorder's output of the docs sample and replays
  to the golden raw rows twice; regenerate with ``MIA_REGENERATE_FIXTURES=1``.
"""

import gzip
import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from mia.connectors.adjust import (
    API_VERSION,
    HISTORY_START,
    PLAN_ACCESS,
    RAW_ACTIVITIES,
    REPORT_DAILY,
    SKAD_DAILY,
    AdjustConnector,
)
from mia.connectors.adjust.activities import placeholder, read_upload
from mia.connectors.adjust.connector import DOCS_APP, DOCS_OTHER_APP, DOCS_TOKEN
from mia.connectors.adjust.fake import (
    DOCS_PREFIX,
    UPLOAD_COLUMNS,
    FakeAdjustApi,
    docs_bucket,
    docs_credential,
    docs_sample,
    upload_file,
    upload_line,
    world,
)
from mia.connectors.adjust.reports import json_records, report_rows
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
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADJ_FIXTURE = FIXTURES / "connectors" / "adjust" / "2026-01-05_2026-01-07.json"
ADJ_GOLDEN = FIXTURES / "golden" / "adjust" / "raw_report_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"adjust-docs-fixture"
NOW = datetime(2026, 1, 8, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
BOTH = docs_credential()
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-adj", "adjust", "project", "prj-weather", "Adjust", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-adj", "adjust", "mmp_app", DOCS_APP, "auto"),
        Binding("prj-weather", "conn-adj", "adjust", "mmp_app", DOCS_OTHER_APP, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def connector(transport: Any = None, credential: dict[str, str] | None = None) -> AdjustConnector:
    return AdjustConnector(credential or BOTH, transport=transport or FakeAdjustApi(), now=Clock())


def client(transport: Any) -> Any:
    return make_client(AdjustConnector().egress_domains, transport)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_mmp_of_named_apps() -> None:
    adj = connector_by_id("adjust")
    assert isinstance(adj, AdjustConnector)
    spec = adj.spec
    assert (spec.category, spec.connection_level, spec.auth.type) == (
        Category.MMP,
        ConnectionLevel.PROJECT,
        AuthType.API_KEY,
    )
    assert spec.auth.credential_schema["required"] == ["api_token", "app_tokens"]
    assert "no raw data pull API" in (spec.auth.notice or "")
    assert adj.egress_domains == {"automate.adjust.com", "*.amazonaws.com", "storage.googleapis.com"}
    assert API_VERSION == "reports-service"
    assert {"api_token", "export_secret"} <= adj.secret_fields
    assert set(adj.RAW_SCHEMAS) == {REPORT_DAILY, SKAD_DAILY, RAW_ACTIVITIES, PLAN_ACCESS, HISTORY_START}
    assert {f"adjust__{s}" for s in adj.RAW_SCHEMAS} <= set(declared_raw_schemas())


def test_streams_follow_restatement_and_replacement() -> None:
    spec = AdjustConnector().spec
    report = spec.stream(REPORT_DAILY)
    assert (report.max_window_days, report.restatement_days) == (31, 14)
    assert report.replacement.mode is ReplacementMode.REPLACE_SCOPE
    assert report.replacement.scope == ("account", "source_date")
    for name in (RAW_ACTIVITIES, PLAN_ACCESS, HISTORY_START):
        assert spec.stream(name).replacement.mode is ReplacementMode.APPEND


def test_app_tokens_and_bucket_are_validated() -> None:
    adj = AdjustConnector()
    assert adj.app_tokens({"api_token": "t", "app_tokens": "DOCSAPP00001, docsapp00001 xyz987uvw654"}) == (
        "docsapp00001",
        "xyz987uvw654",
    )
    for bad in ("", "abc", "docsapp00001/../x", "abc-123-def"):
        with pytest.raises(AuthError):
            adj.app_tokens({"api_token": "t", "app_tokens": bad})
    with pytest.raises(AuthError):
        adj.api_token({"api_token": " ", "app_tokens": DOCS_APP})
    with pytest.raises(AuthError):
        AdjustConnector({**BOTH, "export_provider": "azure"}).export_bucket()
    assert AdjustConnector(BOTH).export_bucket() is None


# --- report service ----------------------------------------------------------------------------------------


async def test_report_asks_parquet_with_every_parameter_explicit() -> None:
    api = FakeAdjustApi()
    adj = connector(api)
    rows = await adj.report(client(api), DOCS_APP, *WINDOW)
    q = {k: v[0] for k, v in parse_qs(urlsplit(api.seen[0]).query).items()}
    assert urlsplit(api.seen[0]).path == "/reports-service/parquet_report"
    assert q == {
        "app_token__in": DOCS_APP,
        "date_period": "2026-01-05:2026-01-07",
        "dimensions": "day,app_token,network,campaign,country_code",
        "metrics": "installs,clicks,impressions,sessions,cost,all_revenue",
        "utc_offset": "+00:00",
        "currency": "USD",
        "attribution_source": "dynamic",
        "attribution_types": "click,impression,engaged_ad",
        "cohort_maturity": "immature",
    }
    assert api.headers_seen[0]["Authorization"] == f"Bearer {DOCS_TOKEN}"
    assert len(rows) == 7
    first = rows[0]
    assert (first["source_date"], first["network"], first["campaign"], first["country_code"]) == (
        date(2026, 1, 5),
        "Facebook Installs",
        "Meta Broad",
        "TR",
    )
    assert (first["installs"], first["cost"], first["all_revenue"], first["currency"]) == (
        7,
        Decimal("6.300000000"),
        Decimal("4.990000000"),
        "USD",
    )
    assert (first["attribution_source"], first["cohort_maturity"]) == ("dynamic", "immature")
    # the JSON variant with the same parameters gives the same rows
    assert await adj.report(client(api), DOCS_APP, *WINDOW, parquet=False) == rows


async def test_an_empty_answer_is_no_row_and_drift_stops() -> None:
    api = FakeAdjustApi()
    adj = connector(api)
    assert await adj.report(client(api), DOCS_APP, date(2025, 1, 1), date(2025, 1, 2)) == []  # HTTP 204
    with pytest.raises(BadResponse, match="schema drift"):
        report_rows(json_records(b'{"rows": [{"date": "2026-01-05", "installs": "1"}]}', "t"), DOCS_APP, "t")
    extra = report_rows([{"day": "2026-01-05", "app_token": DOCS_APP, "network_ecpi": 1.5}], DOCS_APP, "t")
    assert json.loads(extra[0]["extra_columns"]) == {"network_ecpi": "1.5"}  # never computed, kept as sent


@pytest.mark.parametrize(
    ("api", "error"),
    [(FakeAdjustApi(status=401), AuthError), (FakeAdjustApi(status=429), RateLimited)],
)
async def test_errors_map_to_the_shared_kinds(api: FakeAdjustApi, error: type[Exception]) -> None:
    with pytest.raises(error):
        await connector(api).pull(client(api), *WINDOW)


async def test_an_unknown_app_is_a_rejected_request() -> None:
    api = FakeAdjustApi()
    adj = connector(api, {"api_token": DOCS_TOKEN, "app_tokens": "unknown00000"})
    with pytest.raises(RequestRejected):
        await adj.detect_access(client(api))


async def test_windows_split_and_one_pull_per_window_also_without_rows(tmp_path: Path) -> None:
    api = FakeAdjustApi()
    adj = connector(api, {"api_token": DOCS_TOKEN, "app_tokens": DOCS_APP})
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await adj.pull_stream_to_lake(
        client(api), writer, REPORT_DAILY, date(2026, 1, 1), date(2026, 3, 1)
    )
    assert [(r.window_start, r.window_end) for r in records] == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 3, 1)),
    ]


# --- plan detection ----------------------------------------------------------------------------------------


async def test_plan_detection_tests_each_app_once() -> None:
    api = FakeAdjustApi()
    adj = connector(api)
    found = await adj.detect_access(client(api))
    assert {app: [(r["checked_stream"], r["access"]) for r in rows] for app, rows in found.items()} == {
        DOCS_APP: [(REPORT_DAILY, "available"), (SKAD_DAILY, "available")],
        DOCS_OTHER_APP: [(REPORT_DAILY, "plan_or_permission"), (SKAD_DAILY, "plan_or_permission")],
    }
    assert api.requests == [
        ("parquet", DOCS_APP, "2026-01-07:2026-01-07"),
        ("parquet", DOCS_APP, "2026-01-07:2026-01-07"),  # skad_daily: one discovered metric
        ("parquet", DOCS_OTHER_APP, "2026-01-07:2026-01-07"),
        ("parquet", DOCS_OTHER_APP, "2026-01-07:2026-01-07"),
    ]
    assert adj.denied == {DOCS_OTHER_APP}
    assert adj.skad_denied == {DOCS_OTHER_APP}
    assert found[DOCS_OTHER_APP][0]["http_status"] == 403


async def test_plan_detection_disables_the_apps_the_account_cannot_reach(tmp_path: Path) -> None:
    api = FakeAdjustApi()
    adj = connector(api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await adj.pull_stream_to_lake(client(api), writer, PLAN_ACCESS, *WINDOW)
    assert [r.account_id for r in records] == [DOCS_APP, DOCS_OTHER_APP]
    api.requests.clear()
    pulled = await adj.pull_stream_to_lake(client(api), writer, REPORT_DAILY, *WINDOW)
    assert {r.account_id for r in pulled} == {DOCS_APP}
    assert {req[1] for req in api.requests} == {DOCS_APP}  # the refused app is never asked


async def test_a_data_pull_refused_with_403_is_recorded_and_skipped(tmp_path: Path) -> None:
    api = FakeAdjustApi()
    adj = connector(api)  # no detection ran yet
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await adj.pull_stream_to_lake(client(api), writer, REPORT_DAILY, *WINDOW)
    assert [(r.stream, r.account_id) for r in records] == [
        (REPORT_DAILY, DOCS_APP),
        (PLAN_ACCESS, DOCS_OTHER_APP),
    ]
    api.requests.clear()
    await adj.pull_stream_to_lake(client(api), writer, REPORT_DAILY, *WINDOW)
    assert all(req[1] == DOCS_APP for req in api.requests)  # not asked again


async def test_detection_enables_an_app_again_after_an_upgrade() -> None:
    account = docs_sample()
    api = FakeAdjustApi(account=account)
    adj = connector(api)
    await adj.detect_access(client(api))
    assert adj.denied == {DOCS_OTHER_APP}
    account.denied.clear()
    await adj.detect_access(client(api))
    assert adj.denied == set()


async def test_connection_test_names_apps_and_fails_when_nothing_is_readable() -> None:
    check = await connector().test_connection(BOTH)
    assert check.message.startswith("Adjust token works for 2 app(s).")
    assert f"Report Service readable for {DOCS_APP}." in check.message
    assert f"refused for {DOCS_OTHER_APP}" in check.message
    assert "No upload bucket is configured" in check.message
    only_refused = {"api_token": DOCS_TOKEN, "app_tokens": DOCS_OTHER_APP}
    with pytest.raises(PermissionMissing, match="every app"):
        await connector().test_connection(only_refused)
    bucket = docs_bucket()
    with_bucket = docs_credential(bucket, app_tokens=DOCS_OTHER_APP)
    check = await connector(world(bucket)).test_connection(with_bucket)  # the bucket still gives raw data
    assert "holds uploads" not in check.message
    assert "no upload of these apps" in check.message
    check = await connector(world(bucket)).test_connection(docs_credential(bucket))
    assert "Upload bucket mw-exports (s3) is readable; it holds uploads of these apps." in check.message
    with pytest.raises(AuthError):
        await connector().test_connection({**BOTH, "api_token": "wrong-token-000000000000"})
    skan_only = docs_sample()  # report_daily refused, Filters Data and skad_daily readable
    skan_only.report_denied = {DOCS_APP}
    check = await connector(FakeAdjustApi(account=skan_only)).test_connection(
        {"api_token": DOCS_TOKEN, "app_tokens": DOCS_APP}
    )
    assert f"refused for {DOCS_APP}" in check.message
    assert f"readable for {DOCS_APP}" in check.message  # the SKAN counts are still ingested
    assert "No upload bucket is configured" in check.message
    parts = await connector().discover(BOTH)
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("mmp_app", DOCS_APP),
        ("mmp_app", DOCS_OTHER_APP),
    ]


# --- history -----------------------------------------------------------------------------------------------


async def test_history_start_is_measured_and_bounds_the_backfill(tmp_path: Path) -> None:
    api = FakeAdjustApi()
    adj = connector(api, {"api_token": DOCS_TOKEN, "app_tokens": DOCS_APP})
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [rec] = await adj.pull_stream_to_lake(client(api), writer, HISTORY_START, *WINDOW)
    assert rec.stream == HISTORY_START
    assert api.requests[-1] == ("parquet", DOCS_APP, "2012-01-01:2026-01-07")
    row = await adj.history_start(client(api), DOCS_APP)
    assert row["earliest_day"] == date(2026, 1, 5)
    api.requests.clear()
    floor = {DOCS_APP: row["earliest_day"]}
    records = await adj.pull_stream_to_lake(
        client(api), writer, REPORT_DAILY, date(2025, 12, 1), date(2026, 1, 7), history_floor=floor
    )
    assert [(r.window_start, r.window_end) for r in records] == [WINDOW]
    assert api.requests == [("parquet", DOCS_APP, "2026-01-05:2026-01-07")]


# --- upload bucket -----------------------------------------------------------------------------------------


async def test_uploads_are_read_once_per_file_of_a_named_app(tmp_path: Path) -> None:
    bucket = docs_bucket()
    adj = connector(world(bucket), docs_credential(bucket))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = await adj.pull_uploads_to_lake(client(world(bucket)), writer)
    assert [(r.stream, r.account_id) for r in first.records] == [(RAW_ACTIVITIES, DOCS_APP)] * 2
    assert len(first.files_read) == 2
    assert not any("zzz000other99" in url for url in bucket.seen if "list-type" not in url)  # U-09
    again = await adj.pull_uploads_to_lake(client(world(bucket)), writer, first.files_read)
    assert again.records == ()
    assert again.files_read == ()


def test_upload_lines_are_read_by_placeholder_name() -> None:
    key = f"{DOCS_PREFIX}{DOCS_APP}_2026-01-05T090000_a1b2c3_p1.csv.gz"
    rows = read_upload(key, docs_bucket().files[key])
    assert [r["activity_kind"] for r in rows] == ["install", "install", "event", "session"]
    first = rows[0]
    assert first["created_at"] == datetime(2026, 1, 5, 9, 15, 2, tzinfo=UTC)
    assert (first["source_date"], first["app_token"], first["line_number"]) == (date(2026, 1, 5), DOCS_APP, 1)
    assert "ip_address" not in first
    assert "203.0.113.7" not in json.dumps(first, default=str)
    assert json.loads(first["extra_columns"]) == {"{city}": "Istanbul"}
    assert rows[2]["revenue_float"] == Decimal("9.990000000")
    assert placeholder(" {Activity_Kind} ") == "activity_kind"
    text = read_upload(f"{DOCS_APP}_x_y_z.csv", b"activity_kind,created_at\ninstall,2016-04-04T23:16UTC\n")
    assert text[0]["created_at"] == datetime(2016, 4, 4, 23, 16, tzinfo=UTC)


async def test_a_file_without_the_required_placeholders_writes_nothing(tmp_path: Path) -> None:
    key = f"{DOCS_PREFIX}{DOCS_APP}_2026-01-06T000000_ffff_p1.csv.gz"
    bad = upload_file(("{adid}", "{network_name}"), [{"{adid}": "a", "{network_name}": "Organic"}])
    bucket = docs_bucket(files={key: bad})
    adj = connector(world(bucket), docs_credential(bucket))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(BadResponse, match=r"\{activity_kind\}, \{created_at\}"):
        await adj.pull_uploads_to_lake(client(world(bucket)), writer)
    assert not [p for p in (tmp_path / "lake").rglob("*.parquet")]
    assert gzip.decompress(bad).startswith(b"{adid}")


# --- models ------------------------------------------------------------------------------------------------


async def test_models_fill_the_mmp_tables_of_the_project(data_dir: Path) -> None:
    bucket = docs_bucket()
    transport = world(bucket)
    adj = connector(transport, docs_credential(bucket))
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    for stream in (PLAN_ACCESS, REPORT_DAILY, RAW_ACTIVITIES):
        await adj.pull_stream_to_lake(client(transport), writer, stream, *WINDOW)
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT mmp, report, count(*), min(project_id), sum(installs)::INT, "  # test-side check only
            "min(attribution_source), min(cohort_maturity) "
            "FROM core.mmp_aggregate_daily GROUP BY ALL"
        ).fetchall() == [("adjust", "parquet_report", 7, "prj-weather", 100, "dynamic", "immature")]
        assert conn.execute(
            "SELECT media_source, campaign, country, total_cost, total_revenue FROM core.mmp_aggregate_daily "
            "WHERE source_date = DATE '2026-01-05' AND media_source = 'Google Ads' ORDER BY country"
        ).fetchall() == [
            ("Google Ads", "Spring Launch", "TR", Decimal("15.000000000"), Decimal("18.500000000")),
            ("Google Ads", "Spring Launch", "US", Decimal("8.400000000"), Decimal("9.990000000")),
        ]
        installs = conn.execute(
            "SELECT conversion_type, adid, campaign, meta_amm_fields IS NOT NULL, touch_type, project_id, "
            "is_retargeting FROM core.mmp_installs WHERE mmp = 'adjust' ORDER BY installed_at"
        ).fetchall()
        assert installs == [
            ("reattribution", "adid-0002", "Spring Launch", False, None, "prj-weather", True),
            ("install", "adid-0001", "Spring Launch", False, "click", "prj-weather", False),
            ("install", "adid-0003", None, True, None, "prj-weather", False),
        ]
        amm = conn.execute(
            "SELECT meta_amm_fields FROM core.mmp_installs WHERE adid = 'adid-0003'"
        ).fetchone()
        assert amm is not None
        assert json.loads(amm[0])["fb_campaign_id"] == "9001"
        assert conn.execute(
            "SELECT event_name, event_revenue, event_revenue_currency, adid FROM core.mmp_events "
            "WHERE mmp = 'adjust' ORDER BY event_at"
        ).fetchall() == [
            ("purchase", Decimal("9.990000000"), "USD", "adid-0001"),
            ("uninstall", None, None, "adid-0002"),
            ("ad_revenue", Decimal("0.012500000"), "USD", "adid-0001"),
        ]  # sessions stay in raw
        capabilities = conn.execute(
            "SELECT DISTINCT question_type, status, plan FROM meta.capabilities "
            "WHERE source = 'adjust' AND basis = 'plan_detection' ORDER BY plan"
        ).fetchall()
        assert capabilities == [
            ("mmp_campaign_attribution", "available", REPORT_DAILY),
            ("mmp_campaign_attribution", "unavailable", f"{REPORT_DAILY}:denied"),
            ("skan_attribution", "available", SKAD_DAILY),
            ("skan_attribution", "unavailable", f"{SKAD_DAILY}:denied"),
        ]
        exposure = dict(
            conn.execute(
                "SELECT column_name, mcp_exposure FROM meta.columns WHERE dataset = 'core.mmp_installs'"
            ).fetchall()
        )
        assert exposure["meta_amm_fields"] == "hide"
        assert exposure["idfa"] == "hash"


async def test_a_newer_report_pull_replaces_its_app_day(data_dir: Path) -> None:
    only = {"api_token": DOCS_TOKEN, "app_tokens": DOCS_APP}
    api = FakeAdjustApi()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector(api, only).pull_stream_to_lake(client(api), writer, REPORT_DAILY, *WINDOW)
    account = docs_sample()
    account.rows[DOCS_APP] = [r for r in account.rows[DOCS_APP] if r["network"] != "Organic"]
    later = FakeAdjustApi(account=account)
    await connector(later, only).pull_stream_to_lake(
        client(later), writer, REPORT_DAILY, date(2026, 1, 5), date(2026, 1, 5)
    )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT source_date, count(*) FROM core.mmp_aggregate_daily GROUP BY ALL ORDER BY 1"
        ).fetchall() == [(date(2026, 1, 5), 3), (date(2026, 1, 6), 2), (date(2026, 1, 7), 1)]


async def test_a_rewritten_upload_replaces_its_older_copy(data_dir: Path) -> None:
    bucket = docs_bucket()
    adj = connector(world(bucket), docs_credential(bucket))
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    first = await adj.pull_uploads_to_lake(client(world(bucket)), writer)
    key = next(k for k in bucket.files if "T230000" in k)
    lines = [upload_line("uninstall", 1767657590, "adid-0002", network_name="Google Ads")]
    rewritten = docs_bucket(files={**bucket.files, key: upload_file(UPLOAD_COLUMNS, lines)})
    again = await adj.pull_uploads_to_lake(client(world(rewritten)), writer, first.files_read)
    assert len(again.records) == 1
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT event_name FROM core.mmp_events WHERE mmp = 'adjust' ORDER BY event_at"
        ).fetchall() == [("purchase",), ("uninstall",)]  # the old copy's ad revenue line is gone


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        AdjustConnector(), *WINDOW, tmp_path / "f.json", transport=FakeAdjustApi(), salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADJ_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ADJ_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ADJ_FIXTURE)
    assert committed == document
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"].get("Authorization") == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(ADJ_FIXTURE))
    adj = AdjustConnector(now=lambda: NOW)
    replayed = make_client(adj.egress_domains, replay)
    first = await adj.pull(replayed, *WINDOW)
    assert await adj.pull(replayed, *WINDOW) == first  # T-02
    rows = await adj.report(replayed, DOCS_APP, *WINDOW, parquet=False)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ADJ_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        ADJ_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(ADJ_GOLDEN.read_text(encoding="utf-8"))
    assert len(first) == len(rows) == 7
