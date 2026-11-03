# SPDX-License-Identifier: AGPL-3.0-only

"""C-07 Firebase / BigQuery bridge (P5.03): declaration, the read-only service-account token, the daily
export tables through the Storage Read API (Arrow over REST, several streams, offsets) into the raw layer as
is, the pinned export schema, D-1…D-3 restatement, the extract → Cloud Storage fallback, the sandbox and
1M-event warnings, the card, error kinds and egress.

The committed fixture (``tests/fixtures/connectors/bigquery_bridge``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (the probe columns of 2026-01-05..07); it is
regenerated with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the rows its replay must produce.
"""

import json
import os
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    HttpClient,
    NotPublished,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
    make_client,
)
from mia.connectors.base.http import Request, Response
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.bigquery_bridge import (
    API_VERSION,
    EVENTS_SCHEMA,
    EXTRACT_SCOPES,
    READ_SCOPES,
    BigQueryBridgeConnector,
    dataset_of,
)
from mia.connectors.bigquery_bridge.connector import TableInfo, bucket_of, export_warnings
from mia.connectors.bigquery_bridge.fake import (
    ACCEPTED_SCOPES,
    DOCS_BUCKET,
    DOCS_DATASET,
    DOCS_PROJECT,
    FakeBigQueryApi,
    docs_credential,
    docs_key,
    docs_sample,
    restate,
)
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
BQ_FIXTURE = FIXTURES / "connectors" / "bigquery_bridge" / "2026-01-05_2026-01-07.json"
BQ_GOLDEN = FIXTURES / "golden" / "bigquery_bridge" / "probe_rows.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
DATASET = f"{DOCS_PROJECT}.{DOCS_DATASET}"
FIXED_SALT = b"bigquery-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 30, tzinfo=UTC)


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


async def no_sleep(_: float) -> None:
    return None


def setup(
    settings: dict[str, str] | None = None, **fake: object
) -> tuple[BigQueryBridgeConnector, FakeBigQueryApi]:
    key = docs_key()
    api = FakeBigQueryApi(datasets=docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = BigQueryBridgeConnector(
        docs_credential(key, **(settings or {})), transport=api, now=lambda: NOW, sleep=no_sleep
    )
    return connector, api


def client_of(connector: BigQueryBridgeConnector, api: FakeBigQueryApi) -> HttpClient:
    return make_client(connector.egress_domains, api)


def parquet_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.parquet"))


def read(lake: Path, record_files: object) -> list[dict[str, Any]]:
    return [r for f in record_files for r in pq.read_table(lake / f.path).to_pylist()]  # type: ignore[attr-defined]


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_service_account_analytics_source() -> None:
    connector = connector_by_id("bigquery_bridge")
    assert isinstance(connector, BigQueryBridgeConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ANALYTICS,
        AuthType.SERVICE_ACCOUNT,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset(
        {
            "oauth2.googleapis.com",
            "bigquery.googleapis.com",
            "bigquerystorage.googleapis.com",
            "storage.googleapis.com",
            "analyticsadmin.googleapis.com",
        }
    )
    assert spec.auth.credential_schema["required"] == ["service_account_json"]
    assert sorted(spec.auth.credential_schema["properties"]) == [
        "extract_bucket",
        "property_time_zone",
        "service_account_json",
    ]
    [events] = spec.streams
    assert (events.name, events.cursor, events.max_window_days, events.restatement_days) == (
        "events",
        Cursor.DATE_WINDOW,
        1,
        3,
    )  # one pull per daily table; D-1…D-3 are read again
    assert (events.replacement.mode, events.replacement.scope) == (
        ReplacementMode.REPLACE_SCOPE,
        ("account", "source_date"),
    )
    for warning in ("sandbox", "60 days", "1M events"):
        assert warning in events.caveats
        assert warning in str(spec.auth.notice)
    # lake retention of deep mode events (P1.15) covers exactly this stream
    from mia.lake.compaction import DEEP_MODE_STREAMS

    assert ("bigquery_bridge", "events") in DEEP_MODE_STREAMS


def test_a_dataset_is_a_project_and_an_analytics_dataset() -> None:
    assert dataset_of("magicweather-prod.analytics_312345678").account == DATASET
    assert dataset_of("magicweather-prod:analytics_312345678").property_id == "312345678"
    for bad in ("analytics_312345678", "magicweather-prod.scratch", "Bad_Project.analytics_1", ""):
        with pytest.raises(AuthError):
            dataset_of(bad)
    assert bucket_of("gs://magicweather-mia-exports/") == "magicweather-mia-exports"
    assert bucket_of("") is None
    with pytest.raises(AuthError):
        bucket_of("gs://Bad Bucket")


async def test_the_read_path_asks_only_the_scopes_its_apis_accept() -> None:
    connector, api = setup()
    await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 6))
    assert {tuple(a["claims"]["scope"].split()) for a in api.assertions} == {READ_SCOPES}
    assert not any("//storage.googleapis.com" in u or "/jobs" in u for u in api.seen)
    assert connector.read_paths == [("events_20260106", "storage")]  # no fallback: the read session worked
    # every read-path API accepts one of the token's scopes (Google's service configurations)
    for api_name in ("storage_read", "bigquery_read", "admin_read"):
        assert ACCEPTED_SCOPES[api_name] & set(READ_SCOPES), api_name
    assert "https://www.googleapis.com/auth/cloud-platform" not in READ_SCOPES  # the narrowest that works


async def test_the_storage_read_api_refuses_a_bigquery_readonly_token() -> None:
    """P5 review RX-1: ``BigQueryRead.*`` accepts ``bigquery`` or ``cloud-platform`` only."""
    api = FakeBigQueryApi(datasets=docs_sample())
    api.issued["ya29.readonly"] = (
        "https://www.googleapis.com/auth/bigquery.readonly",
        "https://www.googleapis.com/auth/analytics.readonly",
    )
    table = f"projects/{DOCS_PROJECT}/datasets/{DOCS_DATASET}/tables/events_20260106"
    answer = await api(Request("POST", f"https://bigquerystorage.googleapis.com/v1/{table}",
                               {"Authorization": "Bearer ya29.readonly"}, b"{}"))  # fmt: skip
    assert answer.status == 403
    assert "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in json.dumps(answer.body)


# --- read path ---------------------------------------------------------------------------------------------


async def test_a_day_is_one_pull_of_its_table_in_the_export_schema(tmp_path: Path) -> None:
    connector, api = setup()
    # one stream per session: three rows per ReadRows answer in batches of two, then a read from offset 3
    connector.max_streams, api.rows_per_answer, api.batch_rows = 1, 3, 2
    writer = LakeWriter(tmp_path, clock=Clock())
    client = client_of(connector, api)
    records = await connector.pull_days_to_lake(client, writer, DATASET, *WINDOW)
    assert [(r.window_start, r.window_end, r.rows, r.status) for r in records] == [
        (date(2026, 1, 5), date(2026, 1, 5), 4, "written"),
        (date(2026, 1, 6), date(2026, 1, 6), 2, "written"),
        (date(2026, 1, 7), date(2026, 1, 7), 1, "written"),
    ]
    assert {(r.account_id, r.api_version, r.source_revision) for r in records} == {
        (DATASET, "v1", "00000001767650000000")
    }  # the table's lastModifiedTime, ordered as text
    # one read session per table, every stream read to its end
    assert [b["readSession"]["table"].rsplit("/", 1)[1] for b in api.session_requests] == [
        "events_20260105", "events_20260106", "events_20260107",
    ]  # fmt: skip
    assert all(b["readSession"]["dataFormat"] == "ARROW" for b in api.session_requests)
    reads = [u.rsplit("?", 1)[1] for u in api.seen if "/streams/" in u]
    assert reads == ["offset=0", "offset=3", "offset=0", "offset=0"]
    assert all(b["maxStreamCount"] == 1 for b in api.session_requests)
    rows = read(tmp_path, records[0].files)
    assert pq.read_table(tmp_path / records[0].files[0].path).schema.names[: len(EVENTS_SCHEMA)] == (
        EVENTS_SCHEMA.names
    )
    first = rows[0]
    assert (first["source_date"], first["source_tz"], first["event_date"], first["event_name"]) == (
        date(2026, 1, 5),
        "Europe/Istanbul",  # the property's reporting time zone from the Admin API
        "20260105",
        "first_open",
    )
    assert [r["event_name"] for r in rows] == [
        "first_open",
        "session_start",
        "in_app_purchase",
        "session_start",
    ]
    assert first["event_params"] == [
        {"key": "ga_session_id",
         "value": {"string_value": None, "int_value": 1767574800, "float_value": None, "double_value": None}}
    ]  # fmt: skip
    assert first["user_properties"][0]["value"]["set_timestamp_micros"] == 1767571200000000
    # the export's own nesting, without the fields MIA does not pin (device.web_info, last click)
    assert "web_info" not in first["device"]
    assert "session_traffic_source_last_click" not in first
    assert first["app_info"]["id"] == "com.magicweather.app"
    day6 = read(tmp_path, records[1].files)
    assert day6[1]["publisher"]["ad_revenue_in_usd"] == pytest.approx(0.0021)


async def test_an_older_export_without_newer_fields_has_them_null(tmp_path: Path) -> None:
    connector, api = setup()
    assert api.datasets is not None
    api.datasets[0].legacy = True
    writer = LakeWriter(tmp_path, clock=Clock())
    [record_] = await connector.pull_days_to_lake(
        client_of(connector, api),
        writer,
        DATASET,
        date(2026, 1, 6),
        date(2026, 1, 6),
    )
    rows = read(tmp_path, record_.files)
    assert [(r["publisher"], r["is_active_user"], r["collected_traffic_source"]) for r in rows] == [
        (None, None, None)
    ] * 2
    assert pq.read_table(tmp_path / record_.files[0].path).schema.field("publisher").type == (
        EVENTS_SCHEMA.field("publisher").type
    )


async def test_restatement_rereads_the_last_days_and_replaces_a_day_in_full(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    client = client_of(connector, api)
    first = await connector.pull_days_to_lake(client, writer, DATASET, *WINDOW)
    # an unchanged table writes no file (V-08)
    files = parquet_files(tmp_path)
    again = await connector.pull_days_to_lake(client, writer, DATASET, *WINDOW)
    assert [r.status for r in again] == ["unchanged"] * 3
    assert parquet_files(tmp_path) == files
    # BigQuery adds a late event to 01-06: a newer revision, a pull with every row of the day
    assert api.datasets is not None
    late = [*api.datasets[0].tables[date(2026, 1, 6)], dict(api.datasets[0].tables[date(2026, 1, 6)][0])]
    late[-1]["event_timestamp"] += 1
    restate(api.datasets[0], date(2026, 1, 6), late)
    [restated] = await connector.pull_days_to_lake(
        client,
        writer,
        DATASET,
        date(2026, 1, 6),
        date(2026, 1, 6),
    )
    assert (restated.rows, restated.status) == (3, "written")
    assert restated.source_revision is not None
    assert restated.source_revision > str(first[1].source_revision)


async def test_core_keeps_the_newest_table_revision_when_an_older_one_completes_later(tmp_path: Path) -> None:
    """P5 review RX-3: two pulls of one dataset day finish out of order; the table's ``lastModifiedTime``
    (the pull's ``source_revision``) decides, not the pull time (V-02)."""
    import duckdb

    from mia.state.projects import ProjectSnapshot
    from mia.warehouse import load_models
    from mia.warehouse.graph import models_dir
    from tests._versions_oracle import rebuild_checked as rebuild_warehouse

    connector, api = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    client = client_of(connector, api)
    assert api.datasets is not None
    found, day = api.datasets[0], date(2026, 1, 6)
    old_rows, old_revision = list(found.tables[day]), found.revisions.get(day, 0)
    late = [*old_rows, dict(old_rows[0])]
    late[-1]["event_timestamp"] += 1
    restate(found, day, late)
    newer = await connector.pull_day_to_lake(client, writer, DATASET, day)  # the newer table, done first
    found.tables[day], found.revisions[day] = old_rows, old_revision  # a slower read of the older table
    older = await connector.pull_day_to_lake(client, writer, DATASET, day)
    assert (newer.rows, older.rows) == (3, 2)
    assert str(older.source_revision) < str(newer.source_revision)
    assert older.pulled_at > newer.pulled_at

    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(tmp_path / "lake", target, load_models(models_dir()), None, ProjectSnapshot())
    with duckdb.connect(str(target), read_only=True) as conn:
        rows = conn.execute(
            "SELECT pull_id, count(*) FROM core.firebase_events WHERE source_date = ? GROUP BY pull_id", [day]
        ).fetchall()
    assert rows == [(newer.pull_id, 3)]  # the newer revision's three events, not the stale two


async def test_a_missing_table_is_not_published_yet_or_lost() -> None:
    connector, api = setup()
    client = client_of(connector, api)
    with pytest.raises(NotPublished):
        await connector.read_day(client, dataset_of(DATASET), date(2026, 1, 9))
    with pytest.raises(RequestRejected) as old:
        await connector.read_day(client, dataset_of(DATASET), date(2025, 10, 1))
    assert "sandbox" in str(old.value)


async def test_the_time_zone_setting_skips_the_admin_api() -> None:
    connector, api = setup({"property_time_zone": "America/New_York"}, forbidden=frozenset({"admin"}))
    _, batch = await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 7))
    assert set(batch.column("source_tz").to_pylist()) == {"America/New_York"}
    assert not any("analyticsadmin" in u for u in api.seen)
    connector, api = setup(forbidden=frozenset({"admin"}))
    with pytest.raises(PermissionMissing) as missing:
        await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 7))
    assert "GA4 property" in str(missing.value.permission)


# --- fallback: extract → Cloud Storage ---------------------------------------------------------------------


async def test_without_the_storage_read_api_the_extract_fallback_gives_the_same_rows(tmp_path: Path) -> None:
    connector, api = setup()
    _, storage = await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 5))

    connector, api = setup({"extract_bucket": f"gs://{DOCS_BUCKET}"}, storage_forbidden=True, running_polls=2)
    writer = LakeWriter(tmp_path, clock=Clock())
    [pulled] = await connector.pull_days_to_lake(
        client_of(connector, api),
        writer,
        DATASET,
        date(2026, 1, 5),
        date(2026, 1, 5),
    )
    assert connector.read_paths == [("events_20260105", "extract")]
    assert pulled.rows == 4
    own = [{k: v for k, v in r.items() if k in EVENTS_SCHEMA.names} for r in read(tmp_path, pulled.files)]
    assert own == storage.to_pylist()  # the same raw rows as the Storage Read path
    [job] = api.jobs.values()
    extract = job["configuration"]["extract"]
    assert (extract["destinationFormat"], extract["sourceTable"]["tableId"]) == ("PARQUET", "events_20260105")
    assert extract["destinationUris"][0].startswith(
        f"gs://{DOCS_BUCKET}/mia-bigquery-bridge/{DOCS_PROJECT}/{DOCS_DATASET}/events_20260105/"
    )
    assert len(api.bucket) == 2  # two files, both read
    assert job["_polls"] == 3  # polled until DONE
    # the extract path asks the extract scopes only when it runs
    assert {tuple(a["claims"]["scope"].split()) for a in api.assertions} == {READ_SCOPES, EXTRACT_SCOPES}


async def test_without_a_bucket_a_refused_storage_read_names_the_role() -> None:
    connector, api = setup(storage_forbidden=True)
    with pytest.raises(PermissionMissing) as missing:
        await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 5))
    assert "Read Session User" in str(missing.value.permission)
    assert not api.jobs


async def test_an_extract_job_still_running_is_given_back_as_not_published() -> None:
    connector, api = setup({"extract_bucket": DOCS_BUCKET}, storage_forbidden=True, running_polls=1000)
    connector.poll_timeout = 5.0
    with pytest.raises(NotPublished):
        await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 5))


# --- warnings, card ----------------------------------------------------------------------------------------


def test_warnings_name_the_sandbox_expiry_and_the_export_limit() -> None:
    small = TableInfo("events_20260105", 4, 0, None)
    big = TableInfo("events_20260105", 1_250_000, 0, None)
    assert export_warnings(None, small) == []
    [sandbox] = export_warnings(timedelta(days=60), small)
    assert "after 60 days (BigQuery sandbox)" in sandbox
    [limit] = export_warnings(None, big)
    assert "1250000 events" in limit
    assert "1M events a day" in limit


async def test_discover_offers_every_export_dataset_as_a_bq_dataset_binding() -> None:
    connector, _ = setup()
    parts = await connector.discover(connector._settings(None))
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("bq_dataset", "magicweather-prod.analytics_312345678"),
        ("bq_dataset", "magicweather-prod.analytics_398765432"),
    ]  # not the project's other dataset (scratch)
    assert parts[0].label == "magicweather-prod.analytics_312345678 (GA4 property 312345678)"


async def test_connection_test_reads_a_session_and_warns_about_the_sandbox() -> None:
    connector, api = setup()
    check = await connector.test_connection(connector._settings(None))
    assert check.message.startswith("2 GA4 export dataset(s) visible.")
    assert f"{DATASET}.events_20260107 is readable through the Storage Read API." in check.message
    assert "expire after 60 days (BigQuery sandbox)" in check.message
    assert api.session_requests[-1]["readSession"]["readOptions"]["selectedFields"] == [
        "event_date", "event_timestamp", "event_name",
    ]  # fmt: skip


async def test_connection_test_passes_through_the_extract_fallback_with_a_warning() -> None:
    """P5.08: a refused read session with an extract bucket tests the fallback instead of failing."""
    connector, api = setup({"extract_bucket": f"gs://{DOCS_BUCKET}"}, storage_forbidden=True)
    check = await connector.test_connection(connector._settings(None))
    assert check.message.startswith("2 GA4 export dataset(s) visible.")
    assert "Warning: the Storage Read API refused the read session" in check.message
    assert f"{DATASET}.events_20260107 is readable through the extract fallback (gs://{DOCS_BUCKET})" in (
        check.message
    )
    assert "expire after 60 days (BigQuery sandbox)" in check.message
    [job] = api.jobs.values()
    assert job["configuration"]["extract"]["sourceTable"]["tableId"] == "events_20260107"
    downloads = [u for u in api.seen if "alt=media" in u]
    assert len(downloads) == 1  # one file proves the read; the test does not download the whole table
    assert {tuple(a["claims"]["scope"].split()) for a in api.assertions} == {READ_SCOPES, EXTRACT_SCOPES}


async def test_connection_test_without_a_bucket_names_the_read_session_role() -> None:
    connector, api = setup(storage_forbidden=True)
    with pytest.raises(PermissionMissing) as missing:
        await connector.test_connection(connector._settings(None))
    assert "Read Session User" in str(missing.value.permission)
    assert not api.jobs


async def test_connection_test_fails_when_the_extract_fallback_is_refused_too() -> None:
    connector, _ = setup({"extract_bucket": DOCS_BUCKET}, storage_forbidden=True, extract_forbidden=True)
    with pytest.raises(PermissionMissing) as missing:
        await connector.test_connection(connector._settings(None))
    assert "Job User" in str(missing.value.permission)
    assert "Storage Read API" in str(missing.value)


async def test_a_key_that_sees_no_dataset_names_the_roles() -> None:
    key = docs_key()
    api = FakeBigQueryApi(datasets=[], public_key=key.public_key())
    connector = BigQueryBridgeConnector(docs_credential(key), transport=api, now=lambda: NOW)
    with pytest.raises(PermissionMissing):
        await connector.test_connection(docs_credential(key))


async def test_a_rejected_key_is_an_auth_error() -> None:
    connector, _ = setup(revoked=True)
    with pytest.raises(AuthError):
        await connector.discover(connector._settings(None))


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (403, PermissionMissing), (429, RateLimited), (503, TransientError)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector = BigQueryBridgeConnector(dataset=DATASET)
    api = FakeBigQueryApi(status=status)
    with pytest.raises(kind):
        await connector.pull(make_client(connector.egress_domains, api), *WINDOW)


async def test_a_session_stream_outside_its_project_is_a_bad_response() -> None:
    connector, api = setup()
    original = api._create_session

    def moved(project: str, dataset: str, table: str, body: Mapping[str, Any]) -> Response:
        answer = original(project, dataset, table, body)
        assert isinstance(answer.body, Mapping)
        session = {
            **answer.body,
            "streams": [{"name": "projects/elsewhere/locations/us/sessions/s1/streams/k0"}],
        }
        return Response(answer.status, session, answer.headers)

    api._create_session = moved  # type: ignore[method-assign]
    with pytest.raises(BadResponse):
        await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 5))


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.read_day(client_of(connector, api), dataset_of(DATASET), date(2026, 1, 5))
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeBigQueryApi(datasets=docs_sample())
    out = await record(
        BigQueryBridgeConnector(dataset=DATASET), *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        BQ_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        BQ_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(BQ_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])
    # the probe reads non-personal columns only, so no pseudonymous id travels in the Arrow payloads
    sessions = [
        e["request"]["body"]["json"] for e in committed["exchanges"] if e["request"]["method"] == "POST"
    ]
    assert {tuple(s["readSession"]["readOptions"]["selectedFields"]) for s in sessions} == {
        ("event_date", "event_timestamp", "event_name")
    }


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(BQ_FIXTURE))
    connector = BigQueryBridgeConnector(dataset=DATASET, now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert await connector.pull(client, *WINDOW) == first  # T-02
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        BQ_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        BQ_GOLDEN.write_text(json.dumps([list(r) for r in first], indent=1) + "\n", encoding="utf-8")
    assert [list(r) for r in first] == json.loads(BQ_GOLDEN.read_text(encoding="utf-8"))
    assert [d for d, _ in first] == ["2026-01-05"] * 4 + ["2026-01-06"] * 2 + ["2026-01-07"]
