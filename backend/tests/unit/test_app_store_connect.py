# SPDX-License-Identifier: AGPL-3.0-only

"""C-04 App Store Connect (P4.05, P4.06): declaration, ES256 tokens, report files, finance, Analytics
Reports (request lifecycle, instances, segments), reviews, card.

The committed fixture (``tests/fixtures/connectors/app_store_connect``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (SALES files of 2026-01-05..07, served as plain TSV the
way a recorded fixture keeps them); it is regenerated with ``MIA_REGENERATE_FIXTURES=1``. The golden file
holds the ``core.store_sales`` rows it must produce (``scn_connect_source_fixture``).
"""

import base64
import gzip
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from mia.connectors.app_store_connect import (
    API_VERSION,
    FINANCE,
    SALES_REPORTS,
    SALES_SUMMARY,
    AppStoreConnectConnector,
)
from mia.connectors.app_store_connect.analytics import (
    ANALYTICS_REPORTS,
    DOWNLOADS,
    ENGAGEMENT,
    ONE_TIME_SNAPSHOT,
    ONGOING,
    PRIVACY_NOTE,
    Instance,
    instance_rows,
)
from mia.connectors.app_store_connect.fake import (
    DOCS_VENDOR,
    DOWNLOAD_COLUMNS,
    S3_SEGMENT_HOST,
    SEGMENT_HOST,
    FakeAppStoreConnectApi,
    FakeTeam,
    docs_credential,
    docs_key,
    docs_sample,
    download_line,
    tsv,
)
from mia.connectors.app_store_connect.fake import _error as fake_error
from mia.connectors.app_store_connect.reports import decode_body, parse_tsv, report_rows
from mia.connectors.app_store_connect.token import IAT_LEEWAY, TOKEN_LIFETIME, TokenSource, load_key
from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    NotPublished,
    PermissionMissing,
    RateLimited,
    make_client,
)
from mia.connectors.base.http import Request, Response
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ASC_FIXTURE = FIXTURES / "connectors" / "app_store_connect" / "2026-01-05_2026-01-07.json"
ASC_WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"app-store-connect-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)  # 10:00 PT on 01-10: every January day up to 01-08 is out


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(
    team: FakeTeam | None = None, now: datetime = NOW, **fake: object
) -> tuple[AppStoreConnectConnector, FakeAppStoreConnectApi]:
    key = docs_key()
    api = FakeAppStoreConnectApi(team=team or docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: now)
    return connector, api


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_declaration_is_an_account_level_es256_store_source() -> None:
    connector = connector_by_id("app_store_connect")
    assert isinstance(connector, AppStoreConnectConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.STORE,
        AuthType.JWT_ES256,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    # analytics segments are pre-signed downloads; the S3 host is the one observed on the pilot (P11.43)
    assert spec.egress_domains == frozenset({"api.appstoreconnect.apple.com", "*.apple.com", S3_SEGMENT_HOST})
    assert spec.auth.credential_schema["required"] == ["issuer_id", "key_id", "private_key", "vendor_number"]
    assert spec.auth.credential_schema["properties"]["private_key"]["format"] == "textarea"
    assert spec.auth.notice
    assert spec.auth.steps
    assert spec.rate_limit.requests_per_hour == 3500
    names = [s.name for s in spec.streams]
    assert names == [k.stream for k in (*SALES_REPORTS, FINANCE, *ANALYTICS_REPORTS)] + [
        "customer_reviews",
        "apps",
        "price_schedules",
        "builds",
        "custom_product_pages",
        "product_page_experiments",
    ]
    for report in ANALYTICS_REPORTS:
        stream = spec.stream(report.stream)
        assert stream.cursor is Cursor.REPORT_INSTANCE
        assert (stream.replacement.mode, stream.replacement.scope, stream.replacement.source_revision) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "app_id", "source_date"),
            "processing_date",
        )
        assert "5-user privacy threshold" in stream.caveats  # V-05 is visible on the card and in the catalog
    for kind in SALES_REPORTS:
        stream = spec.stream(kind.stream)
        assert (stream.cursor, stream.max_window_days, stream.backfill_depth_days) == (
            Cursor.DATE_WINDOW,
            1,
            365,
        )
        assert stream.replacement.mode is ReplacementMode.REPLACE_SCOPE
        assert stream.replacement.scope == ("account", "source_date")
        assert stream.retention_window_days == 365
    reviews = spec.stream("customer_reviews").replacement
    assert (reviews.mode, reviews.scope) == (ReplacementMode.KEYED_UPSERT, ("account", "review_id"))


# --- ES256 tokens -------------------------------------------------------------------------------------------


def _verify(token: str, key: ec.EllipticCurvePrivateKey) -> tuple[dict[str, object], dict[str, object]]:
    head, claims, sig = token.split(".")
    raw = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
    assert len(raw) == 64  # JWS r || s, not DER
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    return _decode(head), _decode(claims)


def _decode(part: str) -> dict[str, object]:
    decoded: dict[str, object] = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    return decoded


def test_token_is_es256_short_lived_and_renewed_before_expiry() -> None:
    key = docs_key()
    clock = [NOW]
    tokens = TokenSource.from_credential(docs_credential(key), lambda: clock[0])
    first = tokens.bearer()
    header, claims = _verify(first.removeprefix("Bearer "), key)
    assert header == {"alg": "ES256", "kid": "2X9R4HXF34", "typ": "JWT"}
    assert claims["aud"] == "appstoreconnect-v1"
    assert claims["iss"] == "57246542-96fe-1a63-e053-0824d011072a"
    lifetime = int(str(claims["exp"])) - int(str(claims["iat"]))
    # P15.01 (ADR-0047): iat is signed IAT_LEEWAY back, exp TOKEN_LIFETIME ahead; the span stays below 20 min
    assert int(str(claims["iat"])) == int((NOW - IAT_LEEWAY).timestamp())
    assert int(str(claims["exp"])) == int((NOW + TOKEN_LIFETIME).timestamp())
    assert lifetime == (TOKEN_LIFETIME + IAT_LEEWAY).total_seconds() < 20 * 60
    clock[0] = NOW + timedelta(minutes=10)
    assert tokens.bearer() == first  # cached while comfortably valid
    clock[0] = NOW + TOKEN_LIFETIME - timedelta(seconds=30)
    renewed = tokens.bearer()
    assert renewed != first
    assert _verify(renewed.removeprefix("Bearer "), key)[1]["iat"] == int((clock[0] - IAT_LEEWAY).timestamp())
    assert tokens.renew() != renewed  # a rejected token is replaced at once, however fresh


@pytest.mark.parametrize(
    "pem",
    [
        "not a key",
        "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----",
    ],
)
def test_unreadable_private_key_is_an_auth_error_without_the_key(pem: str) -> None:
    with pytest.raises(AuthError) as caught:
        load_key(pem)
    assert pem not in str(caught.value)


def test_a_non_p256_key_is_refused() -> None:
    from cryptography.hazmat.primitives import serialization

    other = ec.generate_private_key(ec.SECP384R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    with pytest.raises(AuthError, match="P-256"):
        load_key(other.decode())


def test_pasted_key_with_escaped_newlines_loads() -> None:
    pem = docs_credential(docs_key())["private_key"]
    assert load_key(pem.replace("\n", "\\n")).curve.name == "secp256r1"


# --- report files -------------------------------------------------------------------------------------------


async def test_report_requests_carry_the_filters_the_version_and_a_token() -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    rows = await connector.fetch_report(client, SALES_SUMMARY, date(2026, 1, 5), tokens, DOCS_VENDOR)
    assert len(rows) == 3
    q = query(api.seen[-1])
    assert urlsplit(api.seen[-1]).path == f"/{API_VERSION}/salesReports"
    assert q == {
        "filter[frequency]": "DAILY",
        "filter[reportDate]": "2026-01-05",
        "filter[reportType]": "SALES",
        "filter[reportSubType]": "SUMMARY",
        "filter[vendorNumber]": DOCS_VENDOR,
        "filter[version]": "1_1",
    }
    first = json.loads(str(rows[0]["fields_json"]))
    assert (first["Units"], first["Apple Identifier"], rows[0]["line_number"]) == ("14", "1584931234", 2)
    assert (rows[0]["source_tz"], rows[0]["report_version"]) == ("America/Los_Angeles", "1_1")
    for kind in SALES_REPORTS[1:]:
        await connector.fetch_report(client, kind, date(2026, 1, 5), tokens, DOCS_VENDOR)
        q = query(api.seen[-1])
        assert (q["filter[reportType]"], q["filter[reportSubType]"], q["filter[version]"]) == (
            kind.report_type,
            kind.sub_type,
            "1_3",
        )
    await connector.fetch_report(client, FINANCE, date(2025, 12, 1), tokens, DOCS_VENDOR)
    assert urlsplit(api.seen[-1]).path == f"/{API_VERSION}/financeReports"
    assert query(api.seen[-1]) == {
        "filter[reportDate]": "2025-12",
        "filter[reportType]": "FINANCIAL",
        "filter[regionCode]": "ZZ",
        "filter[vendorNumber]": DOCS_VENDOR,
    }
    assert all(h["Authorization"].startswith("Bearer ") for h in api.headers_seen)


async def test_a_missing_file_is_empty_after_publication_and_not_published_before() -> None:
    late, api = setup()  # 01-10 10:00 PT: 01-06 (no sales) is long published
    client = make_client(late.egress_domains, api)
    assert (
        await late.fetch_report(client, SALES_SUMMARY, date(2026, 1, 6), late._tokens_for(None), DOCS_VENDOR)
        == []
    )
    early = datetime(2026, 1, 7, 15, 0, tzinfo=UTC)  # 07:00 PT on 01-07: the 01-06 file may still come
    connector, api = setup(now=early)
    with pytest.raises(NotPublished) as caught:
        await connector.fetch_report(
            make_client(connector.egress_domains, api), SALES_SUMMARY, date(2026, 1, 6),
            connector._tokens_for(None), DOCS_VENDOR,
        )  # fmt: skip
    # published at 12:00 PT (5 h away), but asked again within the hour so a late file is seen soon (P11.34)
    assert caught.value.retry_after == timedelta(hours=1)
    connector, api = setup(now=datetime(2026, 1, 20, tzinfo=UTC))
    with pytest.raises(NotPublished):  # the January fiscal month is not out before March
        await connector.fetch_report(
            make_client(connector.egress_domains, api), FINANCE, date(2026, 1, 1),
            connector._tokens_for(None), DOCS_VENDOR,
        )  # fmt: skip


async def test_each_file_is_one_pull_and_a_reread_writes_nothing(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    client = make_client(connector.egress_domains, api)
    records = await connector.pull_reports_to_lake(client, writer, *ASC_WINDOW)
    got = [(r.stream, r.window_start, r.status, r.rows, r.account_id) for r in records]
    d5, d6, d7 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)
    assert got == [
        ("sales_summary_daily", d5, "written", 3, DOCS_VENDOR),
        ("sales_summary_daily", d6, "empty", 0, DOCS_VENDOR),
        ("sales_summary_daily", d7, "written", 3, DOCS_VENDOR),
        *[
            (kind.stream, day, "written" if day == d5 else "empty", 1 if day == d5 else 0, DOCS_VENDOR)
            for kind in SALES_REPORTS[1:]
            for day in (d5, d6, d7)
        ],
    ]
    assert all(r.window_start == r.window_end and r.api_version == API_VERSION for r in records)
    files = sorted((tmp_path / "lake").rglob("*.parquet"))
    again = await connector.pull_reports_to_lake(client, writer, d5, d5, [SALES_SUMMARY])
    assert [r.status for r in again] == ["unchanged"]
    assert sorted((tmp_path / "lake").rglob("*.parquet")) == files
    with pytest.raises(ValueError, match="pull_finance_to_lake"):
        await connector.pull_reports_to_lake(client, writer, d5, d5, [FINANCE])


async def test_finance_keeps_the_data_lines_and_drops_apples_totals(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await connector.pull_finance_to_lake(
        make_client(connector.egress_domains, api), writer, date(2025, 11, 15), date(2025, 12, 31)
    )
    assert [(r.window_start, r.status, r.rows) for r in records] == [
        (date(2025, 11, 1), "empty", 0),
        (date(2025, 12, 1), "written", 1),
    ]
    assert [query(u)["filter[reportDate]"] for u in api.seen] == ["2025-11", "2025-12"]


def test_tsv_parsing_rules() -> None:
    header, rows = parse_tsv("A\tB\t\nx\ty\t\nz\n\nTotal_Rows\t2\n", "f")
    assert header == ("A", "B")
    assert rows == [("x", "y"), ("z", "")]
    assert decode_body(gzip.compress(b"\xef\xbb\xbfA\n"), "f") == "A\n"
    for body, problem in [
        ("", "no header"),
        ("A\tA\n", "malformed"),
        ("A\nx\ty\n", "more cells"),
    ]:
        with pytest.raises(BadResponse, match=problem):
            parse_tsv(body, "f")
    with pytest.raises(BadResponse, match="gzip"):
        decode_body(b"\x1f\x8bbroken", "f")
    with pytest.raises(BadResponse, match="not a file"):
        decode_body({"data": []}, "f")


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"Units": "1.5"}, "Units"),
        ({"Developer Proceeds": "abc"}, "not a number"),
        ({"Customer Price": "0.0000000001"}, "exact amount"),
        ({"Customer Currency": "usd"}, "ISO 4217"),
        ({"Currency of Proceeds": "", "Developer Proceeds": "1.99"}, "ISO 4217"),
        ({"Customer Currency": "", "Customer Price": "2.99"}, "ISO 4217"),
        ({"Country Code": "USA"}, "ISO 3166"),
        ({"Begin Date": "2026-01-05"}, "MM/DD/YYYY"),
        ({"Begin Date": "01/08/2026"}, "after End Date"),
        ({"SKU": ""}, "empty"),
    ],
)
def test_a_sales_line_the_model_cannot_cast_is_a_bad_response(change: dict[str, str], problem: str) -> None:
    from mia.connectors.app_store_connect.fake import sales_line, tsv
    from mia.connectors.app_store_connect.reports import SALES_COLUMNS

    cells = {
        "Product Type Identifier": "1F", "Units": "1", "Developer Proceeds": "0", "Customer Currency": "USD",
        "Country Code": "US", "Currency of Proceeds": "USD", "Apple Identifier": "1", "Customer Price": "0",
    }  # fmt: skip
    line = sales_line(date(2026, 1, 5), SKU="S", **cells)
    assert len(report_rows(SALES_SUMMARY, tsv(SALES_COLUMNS, [line]), date(2026, 1, 5), "f")) == 1
    # Apple leaves Currency of Proceeds blank (a single space in the TSV) on 0.00 free-download lines (P4.25).
    free_blank = {**line, "Developer Proceeds": "0.00", "Currency of Proceeds": " "}
    assert len(report_rows(SALES_SUMMARY, tsv(SALES_COLUMNS, [free_blank]), date(2026, 1, 5), "f")) == 1
    with pytest.raises(BadResponse, match=problem):
        report_rows(SALES_SUMMARY, tsv(SALES_COLUMNS, [{**line, **change}]), date(2026, 1, 5), "f")
    with pytest.raises(BadResponse, match="lacks the columns"):
        report_rows(SALES_SUMMARY, "SKU\tUnits\nS\t1\n", date(2026, 1, 5), "f")


@pytest.mark.parametrize(("status", "kind"), [(401, AuthError), (429, RateLimited), (403, PermissionMissing)])
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector, api = setup(status=status)
    with pytest.raises(kind):
        await connector.pull(make_client(connector.egress_domains, api), *ASC_WINDOW)


async def test_a_wrong_signature_is_rejected_by_the_api() -> None:
    other = docs_key()
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=other.public_key())
    connector = AppStoreConnectConnector(docs_credential(docs_key()), transport=api, now=lambda: NOW)
    with pytest.raises(AuthError):
        await connector.pull(make_client(connector.egress_domains, api), *ASC_WINDOW)


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.pull(make_client(connector.egress_domains, api), *ASC_WINDOW)
    assert not any("attacker" in u for u in api.seen)


# --- Analytics Reports -------------------------------------------------------------------------------------

MW, PS = "1584931234", "1601234567"


async def test_existing_requests_are_kept_and_missing_ones_created() -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    kept = await connector.ensure_requests(client, tokens, MW)
    assert (kept.created, kept.recreated, api.posts) == ((), False, [])
    assert [(r.access_type, r.stopped) for r in kept.requests] == [
        (ONGOING, False),
        (ONE_TIME_SNAPSHOT, False),
    ]
    fresh = await connector.ensure_requests(client, tokens, PS)
    assert fresh.created == (ONGOING, ONE_TIME_SNAPSHOT)
    assert api.posts == [{"app": PS, "accessType": ONGOING}, {"app": PS, "accessType": ONE_TIME_SNAPSHOT}]
    assert {r.access_type for r in fresh.requests} == {ONGOING, ONE_TIME_SNAPSHOT}
    again = await connector.ensure_requests(client, tokens, PS)
    assert again.created == ()  # the snapshot is taken once, the ONGOING request is not duplicated


async def test_a_request_stopped_for_inactivity_is_created_anew() -> None:
    team = docs_sample()
    team.analytics_requests[MW][0]["stoppedDueToInactivity"] = True
    connector, api = setup(team)
    state = await connector.ensure_requests(
        make_client(connector.egress_domains, api), connector._tokens_for(None), MW
    )
    assert (state.created, state.recreated) == ((ONGOING,), True)
    assert api.posts == [{"app": MW, "accessType": ONGOING}]
    active = [r for r in state.requests if r.access_type == ONGOING and not r.stopped]
    assert len(active) == 1
    assert active[0].request_id != "req-ongoing"


async def test_creating_a_request_without_admin_names_the_role() -> None:
    connector, api = setup(admin=False)
    with pytest.raises(PermissionMissing, match="Admin role") as caught:
        await connector.ensure_requests(
            make_client(connector.egress_domains, api), connector._tokens_for(None), PS
        )
    assert "Admin" in str(caught.value.permission)


async def test_a_conflict_on_create_reads_the_existing_request() -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    # another MIA (or the console) created the ONGOING request between the listing and the POST
    await connector._create_request(client, connector._tokens_for(None), MW, ONGOING)
    assert api.posts == [{"app": MW, "accessType": ONGOING}]
    assert len(docs_sample().analytics_requests[MW]) == len(api.team.analytics_requests[MW])  # type: ignore[union-attr]


async def test_segments_on_the_observed_s3_host_download_without_a_token(tmp_path: Path) -> None:
    # P11.43: the pilot's segment URLs point to Apple's pre-signed S3 host
    connector, api = setup(segment_host=S3_SEGMENT_HOST)
    assert S3_SEGMENT_HOST in connector.egress_domains
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    client = make_client(connector.egress_domains, api)
    result = await connector.pull_analytics_to_lake(client, writer, MW)
    assert [r.status for r in result.records] == ["written"] * 4
    downloads = [i for i, u in enumerate(api.seen) if urlsplit(u).hostname == S3_SEGMENT_HOST]
    assert len(downloads) == 5  # two engagement instances, two downloads instances (one in two segments)
    assert api.segment_tokens == []
    assert all(k.lower() != "authorization" for i in downloads for k in api.headers_seen[i])


async def test_a_segment_on_the_s3_host_with_a_wrong_checksum_is_refused(tmp_path: Path) -> None:
    connector, api = setup(segment_host=S3_SEGMENT_HOST)
    items = api._segment_items

    def wrong_checksum(instance_id: str) -> list[dict[str, Any]]:
        return [{**i, "attributes": {**i["attributes"], "checksum": "0" * 32}} for i in items(instance_id)]

    api._segment_items = wrong_checksum  # type: ignore[method-assign]
    client = make_client(connector.egress_domains, api)
    with pytest.raises(BadResponse, match="does not match its checksum"):
        await connector.pull_analytics_to_lake(client, LakeWriter(tmp_path / "lake", clock=Clock()), MW)


async def test_each_daily_instance_is_one_pull_revised_by_its_processing_date(tmp_path: Path) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    client = make_client(connector.egress_domains, api)
    result = await connector.pull_analytics_to_lake(client, writer, MW)
    got = [
        (r.stream, r.window_start, r.window_end, r.source_revision, r.status, r.rows) for r in result.records
    ]
    d5, d6 = date(2026, 1, 5), date(2026, 1, 6)
    assert got == [
        (ENGAGEMENT.stream, d5, d5, "2026-01-06", "written", 2),
        (ENGAGEMENT.stream, d6, d6, "2026-01-07", "written", 1),
        (DOWNLOADS.stream, d5, d5, "2026-01-06", "written", 3),
        (DOWNLOADS.stream, d6, d6, "2026-01-07", "written", 3),  # two segments, one pull
    ]
    assert all(r.account_id == DOCS_VENDOR and r.api_version == API_VERSION for r in result.records)
    # the WEEKLY instance and the Detailed report are not read
    assert result.instance_ids == {"inst-eng-0106", "inst-eng-0107", "inst-dl-0106", "inst-dl-0107"}
    assert not any("inst-eng-detail" in u or "inst-dl-weekly" in u for u in api.seen)
    assert all(
        query(u).get("filter[granularity]") == "DAILY"
        for u in api.seen
        if u.endswith("instances") or "/instances?" in u
    )
    # segments are pre-signed downloads: the API token never goes to their host
    assert [u for u in api.seen if SEGMENT_HOST in u]
    assert api.segment_tokens == []
    # seen instances are not downloaded again; a re-read without the cursor writes nothing (V-08)
    before = len([u for u in api.seen if SEGMENT_HOST in u])
    skipped = await connector.pull_analytics_to_lake(client, writer, MW, seen=result.instance_ids)
    assert skipped.records == []
    assert len([u for u in api.seen if SEGMENT_HOST in u]) == before
    files = sorted((tmp_path / "lake").rglob("*.parquet"))
    again = await connector.pull_analytics_to_lake(client, writer, MW)
    assert [r.status for r in again.records] == ["unchanged"] * 4
    assert sorted((tmp_path / "lake").rglob("*.parquet")) == files


async def test_a_segment_that_does_not_match_its_checksum_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector, api = setup()
    original = api._segment_items

    def tampered(instance_id: str) -> list[dict[str, Any]]:
        items = original(instance_id)
        for item in items:
            item["attributes"]["checksum"] = "0" * 32
        return items

    monkeypatch.setattr(api, "_segment_items", tampered)
    with pytest.raises(BadResponse, match="checksum"):
        await connector.pull_analytics_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(tmp_path / "lake", clock=Clock()), MW
        )


def test_instance_lines_carry_the_privacy_note_and_are_checked() -> None:
    instance = Instance("inst-1", date(2026, 1, 7))
    text = tsv(DOWNLOAD_COLUMNS, [download_line("2026-01-06", "US", "Redownload", "4")])
    [row] = instance_rows(DOWNLOADS, MW, "rep-1", instance, [text], "w")
    assert (row["source_date"], row["processing_date"], row["line_number"]) == (
        date(2026, 1, 6),
        date(2026, 1, 7),
        1,
    )
    assert row["privacy_note"] == PRIVACY_NOTE
    assert "5-user" in PRIVACY_NOTE
    assert json.loads(row["fields_json"])["Download Type"] == "Redownload"
    for change, problem in [
        ({"Date": "01/06/2026"}, "YYYY-MM-DD"),
        ({"Counts": "4.5"}, "not an integer"),
        ({"App Apple Identifier": PS}, "belongs to app"),
    ]:
        bad = tsv(DOWNLOAD_COLUMNS, [download_line("2026-01-06", "US", "Redownload", "4", **change)])
        with pytest.raises(BadResponse, match=problem):
            instance_rows(DOWNLOADS, MW, "rep-1", instance, [bad], "w")
    with pytest.raises(BadResponse, match="lacks the columns Counts"):
        instance_rows(DOWNLOADS, MW, "rep-1", instance, ["Date\tTerritory\n2026-01-06\tUS\n"], "w")


# --- reviews and apps ---------------------------------------------------------------------------------------


async def test_reviews_are_read_newest_first_down_to_the_last_seen_one(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    every = await connector.reviews(client, tokens, "1584931234", limit=2)  # two pages
    assert [r["review_id"][-1] for r in every] == ["3", "2", "1"]
    assert sum("/customerReviews" in u for u in api.seen) == 2
    q = query(api.seen[-2])
    assert (q["sort"], q["include"]) == ("-createdDate", "response")
    answered = every[1]
    assert (answered["response_body"], answered["response_state"]) == ("Thank you!", "PUBLISHED")
    assert answered["response_last_modified_at"] == datetime(2026, 1, 7, 18, tzinfo=UTC)
    assert every[0]["created_at"] == datetime(2026, 1, 8, 17, 12, 44, tzinfo=UTC)
    assert every[0]["response_body"] is None
    newer = await connector.reviews(client, tokens, "1584931234", every[1]["review_id"])
    assert [r["review_id"] for r in newer] == [every[0]["review_id"]]

    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = await connector.pull_reviews_to_lake(client, writer, "1584931234")
    assert (first.record.rows, first.newest_id) == (3, every[0]["review_id"])
    nothing = await connector.pull_reviews_to_lake(client, writer, "1584931234", first.newest_id)
    assert (nothing.record.status, nothing.newest_id) == ("empty", first.newest_id)


class _Rejecting:
    """Answers the first ``times`` ``/customerReviews`` requests with ``status`` (the fake's own error body
    for a 401) and passes every other request to the fake API; records each review request's Authorization."""

    def __init__(self, api: FakeAppStoreConnectApi, status: int = 401, times: int = 1) -> None:
        self.api, self.status, self.left = api, status, times
        self.authorizations: list[str] = []

    async def __call__(self, request: Request) -> Response:
        if urlsplit(request.url).path.endswith("/customerReviews"):
            self.authorizations.append(request.headers.get("Authorization", ""))
            if self.left > 0:
                self.left -= 1
                if self.status == 401:
                    return fake_error(401, "NOT_AUTHORIZED", "Provide a properly configured bearer token.")
                return fake_error(self.status, "FORBIDDEN_ERROR", "This request is forbidden.")
        return await self.api(request)


async def _reviews_through(wrapper: _Rejecting, key: ec.EllipticCurvePrivateKey) -> list[dict[str, Any]]:
    connector = AppStoreConnectConnector(docs_credential(key), transport=wrapper, now=lambda: NOW)
    client = make_client(connector.egress_domains, wrapper)
    return await connector.reviews(client, connector._tokens_for(None), "1584931234")


async def test_a_stray_401_is_retried_once_with_a_newly_signed_token() -> None:
    """P15.01 (ADR-0047): one 401 is answered by a new token and one resend; a second 401 still raises
    ``AuthError`` after exactly two requests, and a 403 is never resent."""
    key = docs_key()
    expected = await _reviews_through(_Rejecting(FakeAppStoreConnectApi(team=docs_sample()), times=0), key)
    assert expected  # the docs sample has reviews

    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key())
    wrapper = _Rejecting(api)
    assert await _reviews_through(wrapper, key) == expected
    assert len(wrapper.authorizations) == 2
    assert wrapper.authorizations[0] != wrapper.authorizations[1]
    assert len(api.tokens_seen) == 1  # the wrapper answered the first request
    claims = api.tokens_seen[0]["claims"]
    assert claims["exp"] - claims["iat"] <= 1200
    assert claims["iat"] == int(NOW.timestamp()) - 60
    _verify(wrapper.authorizations[1].removeprefix("Bearer "), key)

    twice = _Rejecting(FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key()), times=2)
    with pytest.raises(AuthError):
        await _reviews_through(twice, key)
    assert len(twice.authorizations) == 2  # no loop

    forbidden = _Rejecting(FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key()), 403)
    with pytest.raises(PermissionMissing):
        await _reviews_through(forbidden, key)
    assert len(forbidden.authorizations) == 1


async def test_discover_offers_every_app_as_a_store_app_binding() -> None:
    connector, api = setup()
    key = docs_key()
    api.public_key = key.public_key()
    parts = await connector.discover(docs_credential(key))
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("store_app", "1584931234", "MagicWeather (com.example.magicweather)"),
        ("store_app", "1601234567", "PocketSky (com.example.pocketsky)"),
    ]


async def test_connection_test_checks_sales_and_reports_optional_roles() -> None:
    key = docs_key()
    credential = docs_credential(key)
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key())
    connector = AppStoreConnectConnector(transport=api, now=lambda: NOW)
    message = (await connector.test_connection(credential)).message
    assert message == (
        "2 app(s) on the team; sales reports of vendor 85012345 are readable. "
        "The financial report is readable. Customer reviews are readable. "
        "Price schedules and builds are readable."
    )
    assert query(api.seen[1])["filter[reportDate]"] == "2026-01-07"  # three PT days back
    assert query(api.seen[2])["filter[reportDate]"] == "2025-11"
    assert query(api.seen[3])["limit"] == "1"

    narrow = FakeAppStoreConnectApi(
        team=docs_sample(),
        public_key=key.public_key(),
        forbidden=frozenset({"financeReports", "customerReviews"}),
    )
    message = (
        await AppStoreConnectConnector(transport=narrow, now=lambda: NOW).test_connection(credential)
    ).message
    assert "not readable (optional; needs the Finance role)" in message
    assert "Customer reviews are not readable (optional; needs the Customer Support role)" in message

    no_sales = FakeAppStoreConnectApi(
        team=docs_sample(), public_key=key.public_key(), forbidden=frozenset({"salesReports"})
    )
    with pytest.raises(PermissionMissing) as caught:
        await AppStoreConnectConnector(transport=no_sales, now=lambda: NOW).test_connection(credential)
    assert caught.value.permission == "Sales and Reports role"
    wrong_vendor = docs_credential(key, vendor="99999999")
    with pytest.raises(PermissionMissing):
        await connector.test_connection(wrong_vendor)
    with pytest.raises(AuthError, match="issuer id"):
        await connector.test_connection({"vendor_number": "85012345"})


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    key = docs_key()
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key(), compress=False)
    out = await record(
        AppStoreConnectConnector(docs_credential(key), now=lambda: NOW),
        *ASC_WINDOW,
        tmp_path / "f.json",
        transport=api,
        salt=FIXED_SALT,
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ASC_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ASC_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ASC_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])


async def test_fixture_replays_the_same_lines_twice() -> None:
    replay = ReplayTransport(load_fixture(ASC_FIXTURE))
    connector = AppStoreConnectConnector(docs_credential(docs_key()), now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *ASC_WINDOW)
    assert [d for d, _ in first] == ["2026-01-05"] * 3 + ["2026-01-07"] * 3
    assert await connector.pull(client, *ASC_WINDOW) == first  # T-02


def test_demo_free_streams_follow_the_declared_rules() -> None:
    from mia.cli import version_rules
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in AppStoreConnectConnector().spec.streams:
        assert rules[("app_store_connect", stream.name)] == rule_from_spec(stream.replacement)
