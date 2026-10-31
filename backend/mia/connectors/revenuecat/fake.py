# SPDX-License-Identifier: AGPL-3.0-only

"""A fake RevenueCat REST API v2 for tests: the list endpoints the C-01 scan reads.

It is a transport for the base client (``make_client(..., transport=FakeRevenueCatApi(...))``), never a
server, and reaches no network. It answers the way the documented API does
(https://www.revenuecat.com/docs/api-v2): list objects ``{"object": "list", "items", "next_page", "url"}``
paged by ``limit`` and ``starting_after`` with ``next_page`` as a path, millisecond timestamps, HTTP 401
without a bearer key and HTTP 403 ``authorization_error`` for a permission the key lacks.

- ``DOCS_SAMPLE``: the committed fixture's project (``fixture_origin: docs``): three customers with
  subscriptions, purchases, reserved and custom attributes (Apple Ads and Meta attribution, an e-mail, an
  ad id), two apps and three products. ``contract_world()``: five customers paged two at a time
  (``connector:contract``).
- ``status`` forces an HTTP error; ``redirect_host`` points every ``next_page`` at that host (the
  contract's egress probe); ``forbidden`` answers 403 for the endpoints of those permissions.
"""

import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlsplit

from mia.connectors.base.http import Request, Response

JSON: Final = {"Content-Type": "application/json"}


@dataclass
class FakeProject:
    id: str
    name: str
    customers: list[dict[str, Any]] = field(default_factory=list)
    subscriptions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    purchases: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    attributes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    apps: list[dict[str, Any]] = field(default_factory=list)
    products: list[dict[str, Any]] = field(default_factory=list)

    def rows(self) -> int:
        """The raw rows a full scan of this project yields."""
        per_customer = (self.subscriptions, self.purchases, self.attributes)
        return (
            len(self.customers) + len(self.products) + sum(len(v) for m in per_customer for v in m.values())
        )


def _ms(day: str, hour: int = 12) -> int:
    from datetime import UTC, datetime

    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00").replace(tzinfo=UTC).timestamp() * 1000)


def _usd(gross: str, commission: str, tax: str, proceeds: str) -> dict[str, Any]:
    return {
        "currency": "USD",
        "gross": float(gross),
        "commission": float(commission),
        "tax": float(tax),
        "proceeds": float(proceeds),
    }


def _attr(name: str, value: str, day: str) -> dict[str, Any]:
    return {"object": "customer.attribute", "name": name, "value": value, "updated_at": _ms(day, 9)}


def docs_sample() -> list[FakeProject]:
    """The documented answer shapes with synthetic values (``fixture_origin: docs``; P4.14 re-records)."""
    p = FakeProject("proj1ab2c3d4", "MagicWeather")
    p.apps = [
        {"object": "app", "id": "app1a2b3c4", "name": "MagicWeather iOS", "type": "app_store",
         "project_id": p.id, "created_at": _ms("2025-06-01")},
        {"object": "app", "id": "app5e6f7g8", "name": "MagicWeather Android", "type": "play_store",
         "project_id": p.id, "created_at": _ms("2025-06-01")},
    ]  # fmt: skip
    p.products = [
        {"object": "product", "id": "prod1a2b3c4d5e", "store_identifier": "mw_premium_monthly",
         "type": "subscription", "subscription": {"duration": "P1M", "grace_period_duration": "P3D",
         "trial_duration": "P1W"}, "app_id": "app1a2b3c4", "display_name": "Premium Monthly",
         "created_at": _ms("2025-06-02")},
        {"object": "product", "id": "prod6f7g8h9i0j", "store_identifier": "mw_premium_annual:base",
         "type": "subscription", "subscription": {"duration": "P1Y", "grace_period_duration": None,
         "trial_duration": None}, "app_id": "app5e6f7g8", "display_name": "Premium Annual",
         "created_at": _ms("2025-06-02")},
        {"object": "product", "id": "prodk1l2m3n4o5", "store_identifier": "mw_lifetime",
         "type": "non_consumable", "subscription": None, "one_time": {"is_consumable": False},
         "app_id": "app1a2b3c4", "display_name": "Lifetime", "created_at": _ms("2025-07-15")},
    ]  # fmt: skip
    p.customers = [
        {"object": "customer", "id": "rc-user-001", "project_id": p.id,
         "first_seen_at": _ms("2026-01-02", 8), "last_seen_at": _ms("2026-01-20", 19),
         "last_seen_app_version": "3.2.0", "last_seen_country": "US", "last_seen_platform": "iOS",
         "last_seen_platform_version": "26.1"},
        {"object": "customer", "id": "rc-user-002", "project_id": p.id,
         "first_seen_at": _ms("2025-11-14", 7), "last_seen_at": _ms("2026-01-05", 21),
         "last_seen_app_version": "3.1.4", "last_seen_country": "TR", "last_seen_platform": "Android",
         "last_seen_platform_version": "15"},
        {"object": "customer", "id": "rc-user-003", "project_id": p.id,
         "first_seen_at": _ms("2026-01-10", 10), "last_seen_at": _ms("2026-01-10", 11),
         "last_seen_app_version": None, "last_seen_country": "DE", "last_seen_platform": "iOS",
         "last_seen_platform_version": None},
    ]  # fmt: skip
    p.subscriptions = {
        "rc-user-001": [
            {"object": "subscription", "id": "sub1ab2c3d4e5", "customer_id": "rc-user-001",
             "original_customer_id": "rc-user-001", "product_id": "prod1a2b3c4d5e",
             "starts_at": _ms("2026-01-02", 8), "current_period_starts_at": _ms("2026-01-09", 8),
             "current_period_ends_at": _ms("2026-02-09", 8), "ends_at": None, "gives_access": True,
             "pending_payment": False, "auto_renewal_status": "will_renew", "status": "active",
             "total_revenue_in_usd": _usd("9.99", "1.5", "0.75", "7.74"),
             "presented_offering_id": "ofrnge1a2b3c4d5", "environment": "production",
             "store": "app_store", "store_subscription_identifier": "2000000845123456",
             "ownership": "purchased", "country": "US"},
        ],
        "rc-user-002": [
            {"object": "subscription", "id": "sub6f7g8h9i0j", "customer_id": "rc-user-002",
             "original_customer_id": "rc-user-002", "product_id": "prod6f7g8h9i0j",
             "starts_at": _ms("2025-11-14", 7), "current_period_starts_at": _ms("2025-11-14", 7),
             "current_period_ends_at": _ms("2026-01-04", 7), "ends_at": _ms("2026-01-04", 7),
             "gives_access": False, "pending_payment": False, "auto_renewal_status": "will_not_renew",
             "status": "expired", "total_revenue_in_usd": _usd("29.99", "4.5", "5.4", "20.09"),
             "presented_offering_id": None, "environment": "production", "store": "play_store",
             "store_subscription_identifier": "GPA.3345-1234-5678-90123", "ownership": "purchased",
             "country": "TR"},
        ],
        "rc-user-003": [],
    }  # fmt: skip
    p.purchases = {
        "rc-user-001": [],
        "rc-user-002": [],
        "rc-user-003": [
            {"object": "purchase", "id": "purc1a2b3c4d5e", "customer_id": "rc-user-003",
             "original_customer_id": "rc-user-003", "product_id": "prodk1l2m3n4o5",
             "purchased_at": _ms("2026-01-10", 10), "revenue_in_usd": _usd("49.99", "7.5", "7.98", "34.51"),
             "quantity": 1, "status": "owned", "presented_offering_id": "ofrnge1a2b3c4d5",
             "environment": "production", "store": "app_store",
             "store_purchase_identifier": "2000000845999999",
             "ownership": "purchased", "country": "DE"},
        ],
    }  # fmt: skip
    p.attributes = {
        "rc-user-001": [
            _attr("$mediaSource", "Apple Search Ads", "2026-01-02"),
            _attr("$campaign", "Brand US", "2026-01-02"),
            _attr("$adGroup", "Exact brand", "2026-01-02"),
            _attr("$keyword", "magic weather", "2026-01-02"),
            _attr("$appleAdsCampaignId", "542370539", "2026-01-02"),
            _attr("$appleAdsAdGroupId", "542317095", "2026-01-02"),
            _attr("$appleAdsKeywordId", "87675432", "2026-01-02"),
            _attr("$appleAdsAdId", "542317136", "2026-01-02"),
            _attr("$appleAdsOrgId", "40669820", "2026-01-02"),
            _attr("$appleAdsCountryOrRegion", "US", "2026-01-02"),
            _attr("$claimType", "click", "2026-01-02"),
            _attr("$conversionType", "download", "2026-01-02"),
            _attr("$email", "rc-user-001@example.com", "2026-01-03"),
            _attr("onboarding_variant", "b", "2026-01-03"),
        ],
        "rc-user-002": [
            _attr("$mediaSource", "Facebook Ads", "2025-11-14"),
            _attr("$campaign", "tr_install_q4", "2025-11-14"),
            _attr("$adGroup", "lookalike_1pct", "2025-11-14"),
            _attr("$ad", "video_15s", "2025-11-14"),
            _attr("$creative", "cr_88", "2025-11-14"),
            _attr("$gpsAdId", "38400000-8cf0-11bd-b23e-10b96e40000d", "2025-11-14"),
        ],
        "rc-user-003": [_attr("$displayName", "Test Person", "2026-01-10")],
    }
    return [p]


DOCS_SAMPLE: Final = docs_sample()


def contract_world() -> list[FakeProject]:
    """Five customers with one row of every kind, paged two at a time (``connector:contract``)."""
    p = FakeProject("projcontract", "Contract")
    p.apps = [{"object": "app", "id": "appc1", "name": "C iOS", "type": "app_store", "project_id": p.id}]
    p.products = [
        {"object": "product", "id": f"prodc{i}", "store_identifier": f"c_{i}", "type": "subscription",
         "subscription": {"duration": "P1M"}, "app_id": "appc1", "display_name": f"C {i}"}
        for i in range(2)
    ]  # fmt: skip
    for i in range(5):
        cid = f"contract-user-{i}"
        p.customers.append({"object": "customer", "id": cid, "first_seen_at": _ms("2026-01-01")})
        p.subscriptions[cid] = [{"object": "subscription", "id": f"subc{i}", "product_id": "prodc0"}]
        p.purchases[cid] = [{"object": "purchase", "id": f"purc{i}", "product_id": "prodc1"}]
        p.attributes[cid] = [_attr("$mediaSource", "Contract", "2026-01-01")]
    return [p]


_PERMISSIONS: Final = {
    "projects": "project_configuration:projects:read",
    "apps": "project_configuration:apps:read",
    "products": "project_configuration:products:read",
    "customers": "customer_information:customers:read",
    "attributes": "customer_information:customers:read",
    "subscriptions": "customer_information:subscriptions:read",
    "purchases": "customer_information:purchases:read",
}


def _error(status: int, kind: str, message: str) -> Response:
    body = {"object": "error", "type": kind, "message": message, "retryable": False}
    return Response(status, json.dumps(body).encode(), JSON)


@dataclass
class FakeRevenueCatApi:
    projects: Sequence[FakeProject] = field(default_factory=docs_sample)
    host: str = "api.revenuecat.com"
    status: int = 200
    redirect_host: str | None = None
    page_size: int = 2
    forbidden: frozenset[str] = frozenset()
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        """The rows a full scan of every project yields (``connector:contract``)."""
        return sum(p.rows() for p in self.projects)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        """A full scan asks for no window."""
        return None

    def _project(self, project_id: str) -> FakeProject | None:
        return next((p for p in self.projects if p.id == project_id), None)

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return _error(self.status, "fake_error", "forced by the test")
        auth = dict(request.headers).get("Authorization", "")
        if not auth.startswith("Bearer ") or not auth.removeprefix("Bearer ").strip():
            return _error(401, "authentication_error", "Missing or invalid API key.")
        parts = urlsplit(url)
        segments = [unquote(s) for s in parts.path.strip("/").split("/")]
        if request.method != "GET" or segments[:2] != ["v2", "projects"]:
            return _error(404, "resource_missing", "Not found.")
        rest = segments[2:]
        items: list[dict[str, Any]] | None = None
        kind = "projects"
        if not rest:
            items = [
                {"object": "project", "id": p.id, "name": p.name, "created_at": 0} for p in self.projects
            ]
        else:
            project = self._project(rest[0])
            if project is None:
                return _error(404, "resource_missing", "Project not found.")
            if rest[1:] in (["apps"], ["products"], ["customers"]):
                kind = rest[1]
                items = {"apps": project.apps, "products": project.products, "customers": project.customers}[
                    kind
                ]
            elif (
                len(rest) == 4
                and rest[1] == "customers"
                and rest[3] in ("subscriptions", "purchases", "attributes")
            ):
                kind = rest[3]
                by_customer: Mapping[str, list[dict[str, Any]]] = getattr(project, kind)
                if rest[2] not in by_customer and all(c["id"] != rest[2] for c in project.customers):
                    return _error(404, "resource_missing", "Customer not found.")
                items = by_customer.get(rest[2], [])
        if items is None:
            return _error(404, "resource_missing", "Not found.")
        permission = _PERMISSIONS[kind]
        if permission in self.forbidden:
            return _error(403, "authorization_error", f"The API key lacks {permission}.")
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        limit = min(int(q.get("limit", "20")), self.page_size)
        start = 0
        if "starting_after" in q:
            ids = [str(i.get("id", i.get("name"))) for i in items]
            start = ids.index(q["starting_after"]) + 1 if q["starting_after"] in ids else len(ids)
        page = copy.deepcopy(items[start : start + limit])
        body: dict[str, Any] = {"object": "list", "items": page, "next_page": None, "url": parts.path}
        if start + limit < len(items):
            last = str(page[-1].get("id", page[-1].get("name")))
            following = f"{parts.path}?starting_after={last}&limit={limit}"
            body["next_page"] = (
                f"https://{self.redirect_host}{following}" if self.redirect_host is not None else following
            )
        return Response(200, json.dumps(body).encode(), JSON)
