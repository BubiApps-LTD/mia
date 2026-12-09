# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat export, webhook and Charts paths (P4.04).

- Export bucket: AWS Signature Version 4 against the published AWS examples, the bucket location of each
  provider (S3, GCS, Azure), paged listings, refusal of XML with a DTD, the Transactions file parser
  (``.csv.gz`` and ``.parquet``), one pull per new file and the read cursor, a missing bucket right.
- Charts: values as reported in the window, a chart the project lacks is skipped, a 403 names the optional
  permission, nothing is written unless every chart was read.
- Webhooks: the authorization value is checked in constant time, events parse, duplicates stay in raw and
  the inbox writes one ``append`` pull.
- Raw stand-ins: a declared stream without a pull is an empty view, so union models build (P4.04).
"""

import gzip
import io
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mia.connectors.base import (
    AuthError,
    BadResponse,
    EgressRefused,
    HttpClient,
    PermissionMissing,
    make_client,
)
from mia.connectors.registry import raw_schemas
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat.charts import CHARTS, CHARTS_RATE_LIMIT, PERMISSION_CHARTS, parse_chart
from mia.connectors.revenuecat.connector import PERMISSION_EXPORT, RAW_SCHEMAS
from mia.connectors.revenuecat.export import (
    TRANSACTIONS_SCHEMA,
    BucketLocation,
    ExportBucket,
    read_export_file,
    sigv4_headers,
)
from mia.connectors.revenuecat.fake import (
    FakeExportBucket,
    FakeHosts,
    FakeRevenueCatApi,
    csv_gz,
    docs_credential,
    docs_export_rows,
    docs_webhook_bodies,
    webhook_body,
)
from mia.connectors.revenuecat.webhook import authorized, parse_event
from mia.lake.writer import LakeWriter
from mia.warehouse.raw import attach_lake, declared_raw_schemas

PROJECT = "proj1ab2c3d4"
NOW = datetime(2026, 1, 12, 6, tzinfo=UTC)
ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # noqa: S105 - AWS's published example key


def world(bucket: FakeExportBucket | None = None, api: FakeRevenueCatApi | None = None) -> FakeHosts:
    bucket = bucket or FakeExportBucket()
    api = api or FakeRevenueCatApi()
    return FakeHosts({bucket.host: bucket, api.host: api})


def rc(transport: Any, credential: dict[str, str] | None = None) -> RevenueCatConnector:
    return RevenueCatConnector(credential or docs_credential(), transport=transport, now=lambda: NOW)


def client(transport: Any) -> HttpClient:
    return make_client(RevenueCatConnector().egress_domains, transport)


# --- AWS Signature Version 4 ---------------------------------------------------------------------------


def test_sigv4_matches_the_published_aws_get_object_example() -> None:
    headers = sigv4_headers(
        "GET",
        "https://examplebucket.s3.amazonaws.com/test.txt",
        region="us-east-1",
        now=datetime(2013, 5, 24, tzinfo=UTC),
        headers={"Range": "bytes=0-9"},
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
    )
    assert headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    assert headers["x-amz-date"] == "20130524T000000Z"


def test_sigv4_matches_the_published_aws_list_objects_example() -> None:
    headers = sigv4_headers(
        "GET",
        "https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J",
        region="us-east-1",
        now=datetime(2013, 5, 24, tzinfo=UTC),
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
    )
    assert headers["Authorization"].endswith(
        "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
    )


# --- the bucket ----------------------------------------------------------------------------------------


def test_no_export_provider_means_no_export_path() -> None:
    assert BucketLocation.from_credential({"secret_key": "sk_x"}) is None
    assert RevenueCatConnector({"secret_key": "sk_test_abcdefgh"}).export_bucket() is None


@pytest.mark.parametrize(
    ("provider", "bucket", "host"),
    [
        ("s3", "mw-exports", "mw-exports.s3.eu-west-1.amazonaws.com"),
        ("s3", "mw.exports", "s3.eu-west-1.amazonaws.com"),  # dotted name: path style
        ("gcs", "mw-exports", "storage.googleapis.com"),
        ("azure", "mw-exports", "mwexports.blob.core.windows.net"),
    ],
)
def test_bucket_hosts_are_inside_the_allowlist(provider: str, bucket: str, host: str) -> None:
    credential = {
        "export_provider": provider,
        "export_bucket": bucket,
        "export_region": "eu-west-1",
        "export_access_id": "mwexports" if provider == "azure" else "AKIAEXAMPLE",
        "export_secret": "s",
    }
    location = BucketLocation.from_credential(credential)
    assert location is not None
    assert location.host == host
    client(world()).check_egress(f"https://{host}/")  # no EgressRefused


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"export_provider": "ftp"}, "export_provider"),
        ({"export_region": "mars"}, "export_region"),
        ({"export_bucket": "x"}, "export_bucket"),
        ({"export_secret": ""}, "export_secret"),
    ],
)
def test_a_bad_bucket_credential_is_an_auth_error(change: dict[str, str], problem: str) -> None:
    with pytest.raises(AuthError, match=problem):
        BucketLocation.from_credential({**docs_credential(), **change})


@pytest.mark.parametrize("provider", ["s3", "gcs", "azure"])
async def test_listing_follows_every_page_and_keeps_export_files(provider: str) -> None:
    fake = FakeExportBucket(provider=provider, access_id="mwexports" if provider == "azure" else "AKIAX")
    bucket = rc(world(fake), docs_credential(fake)).export_bucket()
    assert bucket is not None
    found = await bucket.list_exports(client(world(fake)))
    assert [o.key for o in found] == [
        "revenuecat/proj1ab2c3d4_transactions_2026-01-10.csv.gz",
        "revenuecat/proj1ab2c3d4_transactions_2026-01-11.csv.gz",
    ]  # README.txt is not an export file; three keys came in two pages
    assert len([u for u in fake.seen if "list" in u]) == 2
    assert all(o.etag for o in found)


async def test_a_wrong_bucket_key_is_a_missing_export_permission(tmp_path: Path) -> None:
    fake = FakeExportBucket()
    connector = rc(world(fake), docs_credential(fake, export_access_id="AKIAWRONG"))
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_export_to_lake(client(world(fake)), LakeWriter(tmp_path / "lake"), PROJECT)
    assert caught.value.permission == PERMISSION_EXPORT
    assert caught.value.optional  # the REST scan of the connection goes on (P4 review r1)
    assert not list((tmp_path / "lake").rglob("*.parquet"))


async def test_listing_xml_with_a_dtd_is_refused() -> None:
    async def evil(request: Any) -> Any:
        from mia.connectors.base import Response

        return Response(200, b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><ListBucketResult/>')

    bucket = rc(evil).export_bucket()
    assert bucket is not None
    with pytest.raises(BadResponse, match="DTD"):
        await bucket.list_exports(client(evil))


async def test_a_bucket_outside_the_allowlist_is_refused() -> None:
    location = BucketLocation("s3", "mw-exports", "", "eu-west-1", "AKIA", "s")
    bucket = ExportBucket(location, now=lambda: NOW)
    narrow = make_client(frozenset({"api.revenuecat.com"}), FakeExportBucket())
    with pytest.raises(EgressRefused):
        await bucket.list_exports(narrow)


# --- the Transactions file -----------------------------------------------------------------------------


def test_csv_rows_parse_to_utc_times_exact_amounts_and_flags() -> None:
    first, _ = docs_export_rows()
    rows = read_export_file("a.csv.gz", csv_gz(first))
    by_id = {r["store_transaction_id"]: r for r in rows}
    trial = by_id["2000000845123456"]
    assert trial["start_time"] == datetime(2026, 1, 2, 8, tzinfo=UTC)
    assert trial["source_date"] == date(2026, 1, 2)
    assert (trial["is_trial_period"], trial["is_auto_renewable"], trial["renewal_number"]) == (True, True, 1)
    assert trial["refunded_at"] is None
    assert trial["source_revision"] == "2026-01-02T08:00:05.000000Z"
    play = by_id["GPA.3345-1234-5678-90123"]
    assert play["price_in_purchased_currency"] == Decimal("899.990000000")
    assert play["purchased_currency"] == "TRY"
    assert by_id["2000000845999999"]["updated_at"] == datetime(2026, 1, 10, 10, 0, 3, tzinfo=UTC)
    assert all(r["export_file"] == "a.csv.gz" for r in rows)
    pa.RecordBatch.from_pylist(rows, schema=TRANSACTIONS_SCHEMA)  # fits the raw schema


def test_parquet_files_parse_like_csv() -> None:
    first, _ = docs_export_rows()
    table = pa.Table.from_pylist(first)
    sink = io.BytesIO()
    pq.write_table(table, sink)
    from_parquet = read_export_file("a.parquet", sink.getvalue())
    from_csv = read_export_file("a.csv.gz", csv_gz(first))
    assert from_parquet == [{**r, "export_file": "a.parquet"} for r in from_csv]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"store_transaction_id": ""}, "store_transaction_id is missing"),
        ({"start_time": ""}, "start_time is missing"),
        ({"start_time": "yesterday"}, "not a timestamp"),
        ({"price_in_usd": "lots"}, "not a number"),
        ({"is_sandbox": "maybe"}, "not a boolean"),
        ({"renewal_number": "1.5"}, "not an integer"),
    ],
)
def test_unreadable_rows_are_bad_responses(change: dict[str, str], problem: str) -> None:
    first, _ = docs_export_rows()
    with pytest.raises(BadResponse, match=problem):
        read_export_file("a.csv.gz", csv_gz([{**first[0], **change}]))


def test_a_file_that_is_not_gzip_is_a_bad_response() -> None:
    with pytest.raises(BadResponse, match="gzip"):
        read_export_file("a.csv.gz", b"plain text")
    assert gzip.decompress(csv_gz([])).startswith(b"rc_original_app_user_id,")


async def test_export_writes_one_pull_per_new_file_and_returns_the_cursor(tmp_path: Path) -> None:
    fake = FakeExportBucket()
    connector = rc(world(fake))
    writer = LakeWriter(tmp_path / "lake")
    first = await connector.pull_export_to_lake(client(world(fake)), writer, PROJECT)
    assert [(r.stream, r.status, r.account_id) for r in first.records] == [
        ("transactions", "written", PROJECT),
        ("transactions", "written", PROJECT),
    ]
    assert [r.rows for r in first.records] == [4, 1]
    assert len(first.files_read) == 2
    again = await connector.pull_export_to_lake(client(world(fake)), writer, PROJECT, first.files_read)
    assert again.records == ()
    assert again.files_read == ()
    downloads = [u for u in fake.seen if "list-type" not in u]
    assert len(downloads) == 2  # each file was downloaded once


async def test_a_rewritten_file_is_read_again(tmp_path: Path) -> None:
    files = dict(FakeExportBucket().files)
    fake = FakeExportBucket(files=files)
    connector = rc(world(fake))
    writer = LakeWriter(tmp_path / "lake")
    first = await connector.pull_export_to_lake(client(world(fake)), writer, PROJECT)
    key = "revenuecat/proj1ab2c3d4_transactions_2026-01-11.csv.gz"
    _, second = docs_export_rows()
    files[key] = csv_gz([{**second[0], "updated_at": "2026-01-11 13:00:00"}])
    later = await connector.pull_export_to_lake(client(world(fake)), writer, PROJECT, first.files_read)
    assert [f.split("@")[0] for f in later.files_read] == [key]


async def test_export_needs_a_bucket(tmp_path: Path) -> None:
    connector = RevenueCatConnector({"secret_key": "sk_test_abcdefgh"}, transport=world())
    with pytest.raises(AuthError, match="no export bucket"):
        await connector.pull_export_to_lake(client(world()), LakeWriter(tmp_path / "lake"), PROJECT)


async def test_connection_test_reads_the_bucket_and_charts() -> None:
    fake = FakeExportBucket()
    check = await rc(world(fake)).test_connection(docs_credential(fake))
    assert "Export bucket mw-exports (s3) is readable and holds export files." in check.message
    assert "Charts are readable." in check.message
    api = FakeRevenueCatApi(forbidden=frozenset({PERMISSION_CHARTS}))
    check = await rc(world(fake, api)).test_connection(docs_credential(fake))
    assert f"needs {PERMISSION_CHARTS}" in check.message
    with pytest.raises(PermissionMissing):  # a configured bucket that cannot be read fails the test
        await rc(world(fake)).test_connection(docs_credential(fake, export_access_id="AKIAWRONG"))


# --- Charts --------------------------------------------------------------------------------------------


async def test_charts_are_written_as_reported_and_missing_charts_are_skipped(tmp_path: Path) -> None:
    connector = rc(world())
    writer = LakeWriter(tmp_path / "lake")
    result = await connector.pull_charts_to_lake(
        client(world()), writer, PROJECT, date(2026, 1, 8), date(2026, 1, 10)
    )
    assert result.record.stream == "charts"
    # revenue: 3 days x 2 measures; actives: 2 days total + 2 days x 2 platform segments (asked, P14.13)
    assert result.record.rows == 6 + 2 + 4
    assert set(result.skipped) == set(CHARTS) - {"revenue", "actives"}
    assert (result.record.window_start, result.record.window_end) == (date(2026, 1, 8), date(2026, 1, 10))


def test_chart_values_keep_measure_segment_and_incomplete() -> None:
    from mia.connectors.revenuecat.fake import docs_chart_segments, docs_charts

    by_platform = docs_chart_segments()["actives"]["platform"]
    rows = parse_chart("actives", by_platform, date(2026, 1, 9), date(2026, 1, 9), "platform")
    assert [(r["segment_dimension"], r["segment_name"], r["value"], r["measure_name"]) for r in rows] == [
        ("platform", "iOS", Decimal("1.000000000"), "Actives"),
        ("platform", "Android", Decimal("0E-9"), "Actives"),
    ]
    total = parse_chart("actives", docs_charts()["actives"], date(2026, 1, 9), date(2026, 1, 9))
    assert [(r["segment_dimension"], r["segment_index"], r["value"]) for r in total] == [
        (None, None, Decimal("1.000000000"))
    ]
    revenue = parse_chart("revenue", docs_charts()["revenue"], date(2026, 1, 10), date(2026, 1, 10))
    assert {(r["measure_name"], r["incomplete"], r["currency"]) for r in revenue} == {
        ("Revenue", True, "USD"),
        ("Transactions", True, "USD"),
    }
    with pytest.raises(BadResponse, match="unknown measure"):
        parse_chart(
            "x", {"measures": [], "values": [{"cohort": 1767225600, "measure": 3}]}, date.min, date.max
        )


async def test_charts_without_permission_name_it_and_write_nothing(tmp_path: Path) -> None:
    api = FakeRevenueCatApi(forbidden=frozenset({PERMISSION_CHARTS}))
    with pytest.raises(PermissionMissing) as caught:
        await rc(world(api=api)).pull_charts_to_lake(
            client(world(api=api)), LakeWriter(tmp_path / "lake"), PROJECT, date(2026, 1, 8), date(2026, 1, 9)
        )
    assert caught.value.permission == PERMISSION_CHARTS
    assert caught.value.optional  # the REST scan of the connection goes on (P4 review r1)
    assert not list((tmp_path / "lake").rglob("*.parquet"))


async def test_a_denied_optional_stream_does_not_hold_the_connection(tmp_path: Path) -> None:
    """P4 review r1: a key without the Charts permission or an unreadable export bucket stops only that
    stream's job; the connection keeps its status, so customers and subscriptions are still pulled."""
    from mia.connectors.base.jobs import credential_guard, credential_hold
    from mia.scheduler import Job, JobKind, JobStatus
    from mia.scheduler.runner import StopJob

    class Statuses:
        def __init__(self) -> None:
            self.status = {"conn-rc": "active"}

        def connection_status(self, connection_id: str) -> str | None:
            return self.status.get(connection_id)

        def set_connection_status(self, connection_id: str, status: str) -> None:
            self.status[connection_id] = status

    fake = FakeExportBucket()
    api = FakeRevenueCatApi(forbidden=frozenset({PERMISSION_CHARTS}))
    writer = LakeWriter(tmp_path / "lake")

    async def charts(_: Job) -> None:
        await rc(world(api=api)).pull_charts_to_lake(
            client(world(api=api)), writer, PROJECT, date(2026, 1, 8), date(2026, 1, 9)
        )

    async def export(_: Job) -> None:
        connector = rc(world(fake), docs_credential(fake, export_access_id="AKIAWRONG"))
        await connector.pull_export_to_lake(client(world(fake)), writer, PROJECT)

    statuses = Statuses()
    for stream, handler in (("charts", charts), ("transactions", export)):
        job = Job(1, JobKind.PULL, "conn-rc", stream, None, None, 10, 1, JobStatus.RUNNING)
        with pytest.raises(StopJob, match="PermissionMissing"):
            await credential_guard(handler, statuses)(job)
        assert statuses.status["conn-rc"] == "active"
        assert not credential_hold(statuses)("conn-rc")


def test_charts_have_their_own_slower_client() -> None:
    assert CHARTS_RATE_LIMIT.requests_per_second * 60 == pytest.approx(24)  # under 25 a minute
    network = RevenueCatConnector().charts_client()
    assert network.bucket is not RevenueCatConnector().client().bucket


# --- webhooks ------------------------------------------------------------------------------------------


def test_webhook_authorization_is_the_value_set_in_revenuecat() -> None:
    assert authorized("s3cret-value", "s3cret-value")
    assert authorized("Bearer s3cret-value", "s3cret-value")
    assert not authorized("s3cret-valuf", "s3cret-value")
    assert not authorized(None, "s3cret-value")
    assert not authorized("anything", "")


def test_webhook_events_parse_as_reported() -> None:
    row = parse_event(docs_webhook_bodies()[1])
    assert (row["event_id"], row["event_type"], row["cancel_reason"]) == (
        "whevt-0002",
        "CANCELLATION",
        "CUSTOMER_SUPPORT",
    )
    assert row["price_in_purchased_currency"] == Decimal("-899.990000000")
    assert row["occurred_at"] == datetime(2026, 1, 11, 12, tzinfo=UTC)
    for body, problem in (
        (b"{", "not JSON"),
        (b"{}", "no event"),
        (webhook_body("e", "RENEWAL", "2026-01-01", 1, renewal_number="2"), "renewal_number"),
        (b'{"event": {"id": "x"}}', "lacks id"),
    ):
        with pytest.raises(BadResponse, match=problem):
            parse_event(body)


def test_the_inbox_checks_the_value_and_writes_one_append_pull(tmp_path: Path) -> None:
    inbox = RevenueCatConnector(docs_credential(webhook_authorization="wh-secret")).webhook_inbox(PROJECT)
    with pytest.raises(AuthError):
        inbox.accept(docs_webhook_bodies()[0], "wrong")
    assert len(inbox) == 0
    for body in docs_webhook_bodies():
        inbox.accept(body, "wh-secret")
    record = inbox.flush(LakeWriter(tmp_path / "lake"))
    assert record is not None
    assert (record.stream, record.rows, record.account_id) == ("webhook_events", 5, PROJECT)  # duplicate kept
    assert inbox.flush(LakeWriter(tmp_path / "lake")) is None
    with pytest.raises(AuthError):
        RevenueCatConnector(docs_credential()).webhook_inbox(PROJECT)  # no value configured


# --- raw stand-ins -------------------------------------------------------------------------------------


def test_declared_streams_without_a_pull_are_empty_views(tmp_path: Path) -> None:
    declared = declared_raw_schemas()
    assert {f"revenuecat__{s}" for s in RAW_SCHEMAS} | {"revenuecat__events"} <= set(declared)
    assert raw_schemas()["revenuecat__transactions"] == TRANSACTIONS_SCHEMA
    with duckdb.connect() as conn:
        assert attach_lake(conn, tmp_path / "lake") == ()  # stand-ins are not lake views
        columns = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'raw' AND table_name = 'revenuecat__transactions'"
        ).fetchall()
        assert ("updated_at", "TIMESTAMP WITH TIME ZONE") in columns
        assert ("price_in_usd", "DECIMAL(38,9)") in columns
        assert ("pull_id", "VARCHAR") in columns
        assert conn.execute("SELECT count(*) FROM raw.revenuecat__transactions").fetchall() == [(0,)]
    with duckdb.connect() as conn:
        attach_lake(conn, tmp_path / "lake", {})
        assert conn.execute("SELECT count(*) FROM duckdb_views() WHERE schema_name = 'raw'").fetchall() == [
            (0,)
        ]
