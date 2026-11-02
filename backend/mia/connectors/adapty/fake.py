# SPDX-License-Identifier: AGPL-3.0-only

"""Fake Adapty: the Analytics Export API and a bucket of export files from the documented columns.

``FakeAdaptyApi`` answers ``POST /api/v1/client-api/metrics/analytics/`` with ``Authorization: Api-Key``.
The documented answer shows a chart's points only as an empty list, so the docs sample serves the point
shape ``{"date", "value"}`` (and ``segment`` on one chart) that the parser reads; ``item_json`` keeps it
as served. In ``contract`` mode it serves two points a day of the ``revenue`` chart for the asked window
(``connector:contract``), records the window of each request in ``seen`` (``#window=<start>,<end>``),
forces ``status`` and, given ``redirect_host``, redirects there.

``docs_export_files`` is a bucket of the export's documented columns: a daily events file and paywall
visits file, and a manual date-range export that repeats some of them (deduplication), carries an unknown
column (kept in ``extra_columns``) and an IP address (never stored). Every value is synthetic.

``FakeAdaptyServerApi`` (P7.14) answers the server-side API paywall reads ``GET /api/v2/server-side-api/
paywalls/`` (``page[number]``, ``page[size]`` capped at ``max_page_size`` so paging is exercised,
``meta.pagination``) and ``GET .../paywalls/{paywall_id}/`` (with ``remote_configs``) in the shapes of
Adapty's OpenAPI document; ``forbidden`` answers 403. ``world`` routes ``api.adapty.io`` to it.
"""

import csv
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from mia.connectors.adapty.analytics import ANALYTICS_URL, HOST
from mia.connectors.adapty.paywalls import PAYWALLS_URL, SERVER_HOST
from mia.connectors.base.http import Request, Response
from mia.connectors.revenuecat.fake import FakeExportBucket, FakeHosts

DOCS_KEY: Final = "secret_live_fixture.notarealkey"
NO_KEY: Final = "no-key-configured"
"""What the connector sends without any credential (``mia dev record``); only a fake accepts it."""
DOCS_APP: Final = "a1b2c3d4-docs-app"
DOCS_PREFIX: Final = "adapty/"

EVENT_COLUMNS: Final = (
    "profile_id", "event_type", "event_datetime", "transaction_id", "original_transaction_id",
    "subscription_expires_at", "environment", "revenue_usd", "proceeds_usd", "net_revenue_usd",
    "tax_amount_usd", "revenue_local", "proceeds_local", "net_revenue_local", "tax_amount_local",
    "customer_user_id", "store", "product_id", "base_plan_id", "developer_id", "ab_test_name",
    "ab_test_revision", "paywall_name", "paywall_revision", "profile_county", "install_date", "idfv", "idfa",
    "advertising_id", "ip_address", "cancellation_reason", "android_app_set_id", "android_id", "device",
    "currency", "store_country", "attribution_source", "attribution_network_user_id", "attribution_status",
    "attribution_channel", "attribution_campaign", "attribution_ad_group", "attribution_ad_set",
    "attribution_creative", "attributes", "integration_ids", "variation_id", "flow_id", "flow_name",
    "flow_variation_id", "ab_test_id", "ab_test_variant_id", "ab_test_variant_name", "ab_test_parent_name",
    "profile_event_id",
)  # fmt: skip
"""The documented events columns (read 2026-10-31) plus ``profile_event_id``."""
VISIT_COLUMNS: Final = (
    "profile_id", "customer_user_id", "profile_country", "install_date", "store", "paywall_showed_at",
    "developer_id", "ab_test_name", "ab_test_revision", "paywall_name", "paywall_revision",
)  # fmt: skip
"""The documented paywall visits columns."""


def csv_bytes(columns: Sequence[str], rows: Sequence[Mapping[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({c: row.get(c, "") for c in columns})
    return out.getvalue().encode()


def event(profile: str, event_type: str, at: str, **extra: str) -> dict[str, str]:
    return {"profile_id": profile, "event_type": event_type, "event_datetime": at,
            "environment": "Production", "store": "app_store", "customer_user_id": f"user-{profile}",
            **extra}  # fmt: skip


def visit(profile: str, at: str, paywall: str = "main_paywall", revision: str = "3") -> dict[str, str]:
    return {"profile_id": profile, "customer_user_id": f"user-{profile}", "profile_country": "TR",
            "install_date": "2026-01-01 09:00:00+00:00", "store": "app_store", "paywall_showed_at": at,
            "developer_id": "onboarding", "ab_test_name": "price_test", "ab_test_revision": "2",
            "paywall_name": paywall, "paywall_revision": revision}  # fmt: skip


RENEWAL: Final = event(
    "prof-0002", "subscription_renewed", "2026-01-10 11:30:00.000000+0000", profile_event_id="pe-0002",
    transaction_id="2000000900000002", original_transaction_id="2000000900000001",
    product_id="weekly_pro", revenue_usd="9.99", proceeds_usd="8.49", net_revenue_usd="8.49",
    tax_amount_usd="1.50", revenue_local="299.99", proceeds_local="254.99", net_revenue_local="254.99",
    tax_amount_local="45.00", currency="TRY", store_country="TR", profile_county="TR",
    paywall_name="main_paywall", paywall_revision="3", ab_test_name="price_test", ab_test_revision="2",
    idfv="00000000-0000-4000-8000-0000000000a2", ip_address="203.0.113.7",
)  # fmt: skip


def docs_daily_events() -> list[dict[str, str]]:
    return [
        event("prof-0001", "trial_started", "2026-01-10 08:00:00+00:00", profile_event_id="pe-0001",
              transaction_id="2000000900000010", original_transaction_id="2000000900000010",
              product_id="weekly_pro", currency="USD", store_country="US", profile_county="US"),
        RENEWAL,
        event("prof-0003", "subscription_refunded", "2026-01-10T15:00:00Z", profile_event_id="pe-0003",
              transaction_id="GPA.3345-0000-0000-00003", store="play_store", product_id="yearly_pro",
              revenue_usd="-39.99", revenue_local="-36.99", currency="EUR", store_country="DE",
              environment="Production", cancellation_reason="refund"),
    ]  # fmt: skip


def docs_manual_events() -> list[dict[str, str]]:
    """A manual range export of 2026-01-09..10: repeats the renewal, adds an older purchase."""
    return [
        event("prof-0004", "subscription_started", "2026-01-09 20:00:00+00:00", profile_event_id="pe-0004",
              transaction_id="2000000900000004", original_transaction_id="2000000900000004",
              product_id="monthly_pro", revenue_usd="4.99", revenue_local="4.99", currency="USD",
              store_country="US", new_vendor_field="kept"),
        {**RENEWAL, "new_vendor_field": "kept"},
    ]  # fmt: skip


def docs_daily_visits() -> list[dict[str, str]]:
    return [visit("prof-0001", "2026-01-10 07:59:00+00:00"), visit("prof-0002", "2026-01-10 11:29:00+00:00")]


def docs_manual_visits() -> list[dict[str, str]]:
    return [visit("prof-0004", "2026-01-09 19:58:00+00:00", revision="2"),
            visit("prof-0002", "2026-01-10 11:29:00+00:00")]  # fmt: skip


def docs_export_files() -> dict[str, bytes]:
    """The bucket of the docs sample (keys sorted as the listing returns them)."""
    return {
        f"{DOCS_PREFIX}README.txt": b"not an export file",
        f"{DOCS_PREFIX}daily/2026-01-10_events.csv": csv_bytes(EVENT_COLUMNS, docs_daily_events()),
        f"{DOCS_PREFIX}daily/2026-01-10_paywall_visits.csv": csv_bytes(VISIT_COLUMNS, docs_daily_visits()),
        f"{DOCS_PREFIX}manual/2026-01-09_2026-01-10_events.csv": csv_bytes(
            (*EVENT_COLUMNS, "new_vendor_field"), docs_manual_events()
        ),
        f"{DOCS_PREFIX}manual/2026-01-09_2026-01-10_paywall_visits.csv": csv_bytes(
            VISIT_COLUMNS, docs_manual_visits()
        ),
    }


def docs_bucket(**fields: Any) -> FakeExportBucket:
    return FakeExportBucket(files=fields.pop("files", None) or docs_export_files(), **fields)


def docs_credential(bucket: FakeExportBucket | None = None, **extra: str) -> dict[str, str]:
    """A credential of the docs sample with the export bucket of ``bucket``."""
    bucket = bucket or docs_bucket()
    credential = {"app_id": DOCS_APP, "secret_key": DOCS_KEY, "export_provider": bucket.provider,
                  "export_bucket": bucket.bucket, "export_prefix": DOCS_PREFIX,
                  "export_access_id": bucket.access_id,
                  "export_secret": "fake-secret-key-for-tests"}  # fmt: skip
    if bucket.provider == "s3":
        credential["export_region"] = bucket.region
    credential.update(extra)
    return {k: v for k, v in credential.items() if v != ""}


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def docs_chart(chart_id: str, start: date, end: date) -> dict[str, Any]:
    """The docs sample's answer for one chart: revenue (two metrics) and installs by store; others empty."""

    def metric(name: str, title: str, unit: str, points: list[dict[str, Any]]) -> dict[str, Any]:
        return {"data": points, "value": 0, "value_from": None, "value_to": None, "compare_value_from": None,
                "compare_value_to": None, "title": name, "type": "multi", "default_aggregation": "sum",
                "description": f"<div>{title}</div>", "metric_name": title, "is_json": True, "unit": unit,
                "recommended_period": None}  # fmt: skip

    days = _days(start, end)
    if chart_id == "revenue":
        return {
            "data": {
                "revenue": metric("revenue", "Revenue", "USD",
                                  [{"date": d.isoformat(), "value": 10 + d.day} for d in days]),
                "proceeds": metric("proceeds", "Proceeds", "USD",
                                   [{"date": d.isoformat(), "value": f"{8 + d.day}.5"} for d in days]),
            }
        }  # fmt: skip
    if chart_id == "installs":
        points = [
            {"date": d.isoformat(), "segment": s, "value": n}
            for d in days
            for s, n in (("ios", 3), ("android", 2))
        ]
        return {"data": {"installs": metric("installs", "Installs", "", points)}}
    return {"data": {chart_id: metric(chart_id, chart_id, "", [])}}


@dataclass
class FakeAdaptyApi:
    """The Analytics Export API of one app (see the module doc)."""

    key: str = DOCS_KEY
    status: int = 200
    redirect_host: str | None = None
    contract: bool = False
    forbidden: bool = False
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    bodies: list[dict[str, Any]] = field(default_factory=list)

    host: str = HOST

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        fragment = urlsplit(url).fragment
        if not fragment.startswith("window="):
            return None
        first, _, last = fragment.removeprefix("window=").partition(",")
        return first, last

    async def __call__(self, request: Request) -> Response:
        headers = dict(request.headers)
        body: dict[str, Any] = json.loads(request.content or b"{}")
        window = (body.get("filters") or {}).get("date") or ["", ""]
        self.seen.append(f"{request.url}#window={window[0]},{window[-1]}")
        self.headers_seen.append(headers)
        self.bodies.append(body)
        if self.status != 200:
            error = {"source": None, "errors": ["fake"], "error_code": "fake"}
            return Response(self.status, {"errors": [error], "status_code": self.status})
        if self.redirect_host is not None:
            return Response(
                307, b"", {"Location": f"https://{self.redirect_host}{urlsplit(ANALYTICS_URL).path}"}
            )
        if request.method != "POST" or request.url != ANALYTICS_URL:
            return Response(404, {"errors": [], "status_code": 404})
        if headers.get("Authorization") not in (f"Api-Key {self.key}", f"Api-Key {NO_KEY}"):
            return Response(401, {"errors": [{"errors": ["Invalid API key"]}], "status_code": 401})
        if self.forbidden:
            return Response(403, {"errors": [{"errors": ["Forbidden"]}], "status_code": 403})
        if headers.get("Content-Type") != "application/json" or "chart_id" not in body:
            return Response(400, {"errors": [{"errors": ["chart_id is required"]}], "status_code": 400})
        start, end = date.fromisoformat(window[0]), date.fromisoformat(window[-1])
        chart_id = str(body["chart_id"])
        if self.contract:
            points = [{"date": d.isoformat(), "value": i} for d in _days(start, end) for i in range(2)]
            data = {"data": {chart_id: {"data": points if chart_id == "revenue" else [], "unit": "USD"}}}
            return Response(200, json.dumps(data).encode(), {"Content-Type": "application/json"})
        return Response(200, json.dumps(docs_chart(chart_id, start, end)).encode(),
                        {"Content-Type": "application/json"})  # fmt: skip


def _paywall(pid: str, title: str, products: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "title": title, "paywall_id": pid, "use_paywall_builder": True, "use_paywall_builder_legacy": False,
        "updated_at": "2026-01-05T10:00:00.000000+00:00", "created_at": "2025-12-01T10:00:00.000000+00:00",
        "state": "live", "is_deleted": False, "web_purchase_url": None, "products": products,
        "remote_configs": [], "main_screenshot": {"image_id": 1, "url": "https://media.example.invalid/1.jpg"},
        **extra,
    }  # fmt: skip


def _adapty_product(pid: str, title: str, product_set: str, offer: str | None = None) -> dict[str, Any]:
    return {"product_id": pid, "title": title, "product_set": product_set,
            "offer": {"product_offer_id": f"{pid}-offer", "title": offer} if offer else None}  # fmt: skip


def docs_paywalls() -> list[dict[str, Any]]:
    """The docs app's paywalls (detail shape): two live, one archived and one deleted (left out)."""
    monthly = _adapty_product(
        "7c1e2a40-0000-4000-8000-000000000001", "Premium Monthly", "monthly", "Free Trial"
    )
    annual = _adapty_product("7c1e2a40-0000-4000-8000-000000000002", "Premium Annual", "annual")
    return [
        _paywall("pw-0001", "Premium Subscription", [monthly, annual],
                 remote_configs=[{"locale": "en", "data": '{"title":"Go Premium"}'}],
                 web_purchase_url="https://example.invalid/purchase"),
        _paywall("pw-0002", "Onboarding", [annual], use_paywall_builder=False),
        _paywall("pw-0003", "Black Friday", [annual], state="archived"),
        _paywall("pw-0004", "Deleted Test", [monthly], state="inactive", is_deleted=True),
    ]  # fmt: skip


@dataclass
class FakeAdaptyServerApi:
    """The server-side API paywall reads of one app (see the module doc)."""

    key: str = DOCS_KEY
    max_page_size: int = 3
    forbidden: bool = False
    paywalls: list[dict[str, Any]] = field(default_factory=docs_paywalls)
    seen: list[str] = field(default_factory=list)

    host: str = SERVER_HOST

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        if dict(request.headers).get("Authorization") not in (f"Api-Key {self.key}", f"Api-Key {NO_KEY}"):
            return Response(
                401, {"errors": ["Invalid API key"], "error_code": "unauthorized", "status_code": 401}
            )
        if self.forbidden:
            return Response(403, {"errors": ["Forbidden"], "error_code": "forbidden", "status_code": 403})
        url = request.url.split("?", 1)[0]
        if request.method != "GET" or not url.startswith(PAYWALLS_URL):
            return Response(404, {"errors": [], "status_code": 404})
        rest = url.removeprefix(PAYWALLS_URL)
        if rest:
            found = [p for p in self.paywalls if f"{p['paywall_id']}/" == rest]
            if not found:
                missing = {"errors": [{"source": None, "errors": ["Paywall not found"]}],
                           "error_code": "paywall_does_not_exist", "status_code": 404}  # fmt: skip
                return Response(404, missing)
            return Response(200, json.dumps(found[0]).encode(), {"Content-Type": "application/json"})
        query = {k: v[-1] for k, v in parse_qs(urlsplit(request.url).query).items()}
        size = min(int(query.get("page[size]", "20")), self.max_page_size)
        number = int(query.get("page[number]", "1"))
        listed = [{k: v for k, v in p.items() if k not in ("remote_configs", "main_screenshot")}
                  for p in self.paywalls]  # fmt: skip
        pages = -(-len(listed) // size)
        body = {"data": listed[(number - 1) * size : number * size],
                "meta": {"pagination": {"count": len(listed), "page": number, "pages": pages}}}  # fmt: skip
        return Response(200, json.dumps(body).encode(), {"Content-Type": "application/json"})


def world(
    bucket: FakeExportBucket | None = None,
    api: FakeAdaptyApi | None = None,
    server: FakeAdaptyServerApi | None = None,
) -> FakeHosts:
    """One transport for the docs bucket, the docs Analytics API and the docs server-side API."""
    bucket = bucket or docs_bucket()
    api = api or FakeAdaptyApi()
    server = server or FakeAdaptyServerApi()
    return FakeHosts({bucket.host: bucket, api.host: api, server.host: server})
