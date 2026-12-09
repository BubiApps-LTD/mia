# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat REST path (P4.03): declaration, permission test, full scan, error kinds, fixture, golden.

The committed fixture (``tests/fixtures/connectors/revenuecat``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample; it is regenerated with ``MIA_REGENERATE_FIXTURES=1``.
The golden file holds the raw rows the fixture must scan to (``scn_connect_source_fixture`` checks the
``core``/``link`` tables built from them).
"""

import json
import os
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    EgressRefused,
    HttpClient,
    PermissionMissing,
    RateLimited,
    Request,
    Response,
    TransientError,
    make_client,
)
from mia.connectors.base.card import CardConnector, DiscoveredPart, readable_error
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, ConnectionLevel, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.connectors.revenuecat import API_VERSION, STREAMS, RevenueCatConnector
from mia.connectors.revenuecat import connector as rc
from mia.connectors.revenuecat.fake import DOCS_SAMPLE, FakeRevenueCatApi, docs_sample

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RC_FIXTURE = FIXTURES / "connectors" / "revenuecat" / "proj1ab2c3d4.json"
GOLDEN = FIXTURES / "golden" / "revenuecat" / "raw_scan.json"
PROJECT = "proj1ab2c3d4"
FIXED_SALT = b"revenuecat-docs-fixture"  # synthetic sample: nothing personal to protect
CREDENTIAL = {"secret_key": "sk_fixture_not_a_real_key"}


def client(api: Any) -> HttpClient:
    return make_client(RevenueCatConnector().egress_domains, api)


def connector(api: FakeRevenueCatApi) -> RevenueCatConnector:
    return RevenueCatConnector(transport=api)


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def plain(snapshot: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    return {s: [{k: _plain(v) for k, v in row.items()} for row in rows] for s, rows in snapshot.items()}


# --- declaration ---------------------------------------------------------------------------------------


def test_declaration_is_a_project_level_api_key_revenue_source() -> None:
    found = connector_by_id("revenuecat")
    assert isinstance(found, RevenueCatConnector)
    assert isinstance(found, CardConnector)
    spec = found.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.REVENUE,
        AuthType.API_KEY,
        ConnectionLevel.PROJECT,
        API_VERSION,
    )
    # the REST API and the user's own export bucket (S3, GCS, Azure), read only (P4.04)
    assert spec.egress_domains == frozenset(
        {"api.revenuecat.com", "*.amazonaws.com", "storage.googleapis.com", "*.blob.core.windows.net"}
    )
    assert spec.auth.credential_schema["required"] == ["secret_key"]
    assert spec.auth.steps
    assert all(g.url.startswith("https://") for g in spec.auth.guides)
    # 480 requests a minute on the customer information endpoints (T-03)
    assert spec.rate_limit.requests_per_second * 60 == 480
    assert spec.rate_limit.requests_per_hour == 480 * 60
    assert "Retry-After" in spec.rate_limit.retry_after_headers
    assert tuple(s.name for s in spec.streams) == (
        *STREAMS,
        "transactions",
        "webhook_events",
        "charts",
        "offerings",
    )
    for stream in spec.streams[: len(STREAMS)]:
        assert stream.cursor is Cursor.FULL_SNAPSHOT
        assert stream.replacement.mode is ReplacementMode.REPLACE_SCOPE
        per_customer = stream.name in rc.PER_CUSTOMER_STREAMS  # P4.21: newest complete read per customer
        assert stream.replacement.scope == (("account", "customer_id") if per_customer else ("account",))
        assert stream.schedule.every.total_seconds() == 86400  # nightly
        assert stream.caveats


def test_demo_scan_follows_the_declared_rules_and_raw_format() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES, build_world
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in RevenueCatConnector().spec.streams[: len(STREAMS)]:
        declared = rule_from_spec(stream.replacement)
        assert VERSION_RULES[("revenuecat", stream.name)] == declared == rules[("revenuecat", stream.name)]
    scans = [
        p for p in build_world(months=2).pulls if p.meta.source == "revenuecat" and p.meta.stream in STREAMS
    ]
    assert {p.meta.stream for p in scans} == set(STREAMS)
    assert all(p.schema.equals(rc.SCHEMAS[p.meta.stream]) for p in scans)
    assert any(p.rows for p in scans if p.meta.stream == "customers")


# --- source card: permission test and discovery -------------------------------------------------------------


async def test_connection_test_checks_every_read_permission() -> None:
    api = FakeRevenueCatApi()
    check = await connector(api).test_connection(CREDENTIAL)
    assert "MagicWeather" in check.message
    assert "subscriptions, purchases" in check.message
    paths = [u.split("?")[0].removeprefix("https://api.revenuecat.com") for u in api.seen]
    assert paths == [
        "/v2/projects",
        f"/v2/projects/{PROJECT}/apps",
        f"/v2/projects/{PROJECT}/products",
        f"/v2/projects/{PROJECT}/customers",  # the size probe reads the list (P4.21)
        f"/v2/projects/{PROJECT}/customers",
        f"/v2/projects/{PROJECT}/customers/rc-user-001/subscriptions",
        f"/v2/projects/{PROJECT}/customers/rc-user-001/purchases",
        f"/v2/projects/{PROJECT}/customers/rc-user-001/attributes",
        f"/v2/projects/{PROJECT}/charts/revenue",  # optional Charts (P4.04)
        f"/v2/projects/{PROJECT}/offerings",  # optional offerings (P7.13)
        f"/v2/projects/{PROJECT}/offerings/ofrnge1a2b3c4d5/packages",
    ]
    small = [u for u in api.seen[1:] if "/charts/" not in u and not u.split("?")[0].endswith("customers")]
    assert all("limit=1" in u for u in small)  # the customer list is the size probe (P4.21)
    assert "3 customers: a full nightly scan takes under a minute" in check.message
    assert {h["Authorization"] for h in api.headers_seen} == {f"Bearer {CREDENTIAL['secret_key']}"}


@pytest.mark.parametrize(
    "permission",
    [
        rc.PERMISSION_PROJECTS,
        rc.PERMISSION_APPS,
        rc.PERMISSION_PRODUCTS,
        rc.PERMISSION_CUSTOMERS,
        rc.PERMISSION_SUBSCRIPTIONS,
        rc.PERMISSION_PURCHASES,
    ],
)
async def test_a_missing_permission_is_named(permission: str) -> None:
    api = FakeRevenueCatApi(forbidden=frozenset({permission}))
    with pytest.raises(PermissionMissing) as caught:
        await connector(api).test_connection(CREDENTIAL)
    assert caught.value.permission == permission
    readable = readable_error(caught.value, RevenueCatConnector().spec)
    assert permission in readable.reason
    assert readable.fix_url == "https://www.revenuecat.com/docs/projects/authentication"


async def test_a_project_without_customers_still_passes() -> None:
    empty = docs_sample()
    empty[0].customers = []
    check = await connector(FakeRevenueCatApi(projects=empty)).test_connection(CREDENTIAL)
    assert "checked once a customer exists" in check.message


async def test_a_key_without_projects_is_a_missing_permission() -> None:
    with pytest.raises(PermissionMissing) as caught:
        await connector(FakeRevenueCatApi(projects=[])).test_connection(CREDENTIAL)
    assert caught.value.permission == rc.PERMISSION_PROJECTS


@pytest.mark.parametrize(("status", "kind"), [(401, AuthError), (429, RateLimited), (500, TransientError)])
async def test_connection_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    with pytest.raises(kind):
        await connector(FakeRevenueCatApi(status=status)).test_connection(CREDENTIAL)


async def test_an_empty_key_is_an_auth_error() -> None:
    with pytest.raises(AuthError):
        await connector(FakeRevenueCatApi()).test_connection({"secret_key": " "})


async def test_discovery_lists_the_projects_as_rc_project_bindings() -> None:
    parts = await connector(FakeRevenueCatApi()).discover(CREDENTIAL)
    assert list(parts) == [DiscoveredPart("rc_project", PROJECT, "MagicWeather")]


def test_a_network_client_is_paced_by_the_declared_rate_limit() -> None:
    real = RevenueCatConnector().client()
    assert real.bucket.policy == RevenueCatConnector().spec.rate_limit


# --- full scan -------------------------------------------------------------------------------------------


async def test_full_scan_follows_every_page_and_reads_every_stream() -> None:
    api = FakeRevenueCatApi(page_size=2)
    snapshot = await RevenueCatConnector(CREDENTIAL).scan(client(api), PROJECT)
    assert {s: len(r) for s, r in snapshot.items()} == {
        "customers": 3,
        "subscriptions": 2,
        "purchases": 1,
        "customer_attributes": 21,
        "products": 3,
        "subscription_transactions": 3,  # P14.11: two App Store renewals and one Play purchase
        "customer_events": 3,
    }
    # three customers at two a page: the second page comes from next_page
    customer_pages = [u for u in api.seen if u.split("?")[0].endswith("/customers")]
    assert len(customer_pages) == 2
    assert "starting_after=rc-user-002" in customer_pages[1]
    assert all(u.startswith(f"https://api.revenuecat.com/{API_VERSION}/") for u in api.seen)  # T-08
    first = snapshot["customers"][0]
    assert first["customer_id"] == "rc-user-001"
    assert first["first_seen_at"] == datetime(2026, 1, 2, 8, tzinfo=UTC)  # milliseconds → UTC (V-03)
    sub = snapshot["subscriptions"][0]
    assert (sub["status"], sub["auto_renewal_status"], sub["gives_access"]) == ("active", "will_renew", True)
    assert sub["total_revenue_usd_gross"] == Decimal("9.990000000")  # exact, never a float (V-04)
    assert sub["total_revenue_currency"] == "USD"
    products = {p["product_id"]: p for p in snapshot["products"]}
    assert products["prod6f7g8h9i0j"]["app_type"] == "play_store"
    assert products["prod1a2b3c4d5e"]["subscription_duration"] == "P1M"
    assert products["prodk1l2m3n4o5"]["subscription_duration"] is None


async def test_scan_is_idempotent() -> None:
    first = await RevenueCatConnector(CREDENTIAL).scan(client(FakeRevenueCatApi()), PROJECT)
    second = await RevenueCatConnector(CREDENTIAL).scan(client(FakeRevenueCatApi(page_size=1)), PROJECT)
    assert first == second  # T-02: page size does not change the rows


async def test_a_next_page_outside_the_allowlist_is_refused() -> None:
    api = FakeRevenueCatApi(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await RevenueCatConnector(CREDENTIAL).scan(client(api), PROJECT)
    assert not any("attacker" in u for u in api.seen)


async def test_a_scan_error_names_the_permission() -> None:
    api = FakeRevenueCatApi(forbidden=frozenset({rc.PERMISSION_PURCHASES}))
    with pytest.raises(PermissionMissing) as caught:
        await RevenueCatConnector(CREDENTIAL).scan(client(api), PROJECT)
    assert caught.value.permission == rc.PERMISSION_PURCHASES


def _answer(body: object) -> Any:
    async def transport(request: Request) -> Response:
        return Response(200, json.dumps(body).encode(), {"Content-Type": "application/json"})

    return transport


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ({"object": "customer", "id": "x"}, "is not a list object"),
        ({"object": "list", "items": [{"object": "customer"}]}, "id is missing"),
        (
            {"object": "list", "items": [{"object": "customer", "id": "x", "first_seen_at": "2026"}]},
            "millisecond",
        ),
        ({"object": "list", "items": [{"object": "product", "id": "x"}]}, "expected customer items"),
        ({"object": "list", "items": [], "next_page": 5}, "malformed next_page"),
    ],
)
async def test_unreadable_answers_are_bad_responses(body: object, problem: str) -> None:
    with pytest.raises(BadResponse, match=problem):
        await RevenueCatConnector(CREDENTIAL).scan(client(_answer(body)), PROJECT)


def test_usd_amounts_must_be_numbers() -> None:
    item = {"object": "purchase", "id": "p", "revenue_in_usd": {"gross": "abc"}}
    with pytest.raises(BadResponse, match="not a number"):
        rc.parse_purchase(item, "c")


# --- lake ------------------------------------------------------------------------------------------------


async def test_pull_to_lake_writes_one_full_snapshot_pull_per_stream(tmp_path: Path) -> None:
    from mia.lake.writer import LakeWriter

    writer = LakeWriter(tmp_path / "lake")
    records = await RevenueCatConnector(CREDENTIAL).pull_to_lake(client(FakeRevenueCatApi()), writer, PROJECT)
    assert [(r.stream, r.status, r.rows, r.account_id) for r in records] == [
        ("customers", "written", 3, PROJECT),
        ("subscriptions", "written", 3, PROJECT),  # 2 subscriptions + 1 marker of a customer without one
        ("purchases", "written", 3, PROJECT),  # 1 purchase + 2 markers (P4.21)
        ("customer_attributes", "written", 21, PROJECT),
        ("products", "written", 3, PROJECT),
        ("subscription_transactions", "written", 4, PROJECT),  # 3 transactions + 1 marker (P14.11)
        ("customer_events", "written", 4, PROJECT),  # 3 events + 1 marker
    ]
    assert all((r.window_start, r.window_end, r.api_version) == (None, None, API_VERSION) for r in records)


async def test_a_failed_scan_writes_nothing(tmp_path: Path) -> None:
    from mia.lake.writer import LakeWriter

    writer = LakeWriter(tmp_path / "lake")
    api = FakeRevenueCatApi(forbidden=frozenset({rc.PERMISSION_PRODUCTS}))  # fails after every customer
    with pytest.raises(PermissionMissing):
        await RevenueCatConnector(CREDENTIAL).pull_to_lake(client(api), writer, PROJECT)
    assert not list((tmp_path / "lake").rglob("*.parquet"))


# --- fixture and golden rows -----------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        RevenueCatConnector(),
        date(2026, 1, 20),
        date(2026, 1, 20),
        tmp_path / "f.json",
        transport=FakeRevenueCatApi(projects=DOCS_SAMPLE),
        salt=FIXED_SALT,
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        RC_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        RC_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(RC_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    text = json.dumps(committed)
    assert "rc-user-001@example.com" not in text  # the e-mail attribute is redacted
    assert "Authorization" not in text or "[REDACTED]" in text


async def test_fixture_replays_to_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(RC_FIXTURE))
    first = await RevenueCatConnector(CREDENTIAL).scan(client(replay), PROJECT)
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(plain(first), indent=1) + "\n", encoding="utf-8")
    assert plain(first) == json.loads(GOLDEN.read_text(encoding="utf-8"))
    second = await RevenueCatConnector(CREDENTIAL).scan(client(replay), PROJECT)
    assert second == first  # T-02
