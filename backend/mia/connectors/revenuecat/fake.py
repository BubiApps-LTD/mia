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
- Offerings (P7.13): ``GET /v2/projects/{id}/offerings``, ``.../offerings/{offering_id}/packages`` and
  ``.../packages/{package_id}/products`` (items ``{"product": {...}, "eligibility_criteria"}``) answer the
  project's ``offerings`` (each with its nested ``packages`` and their ``products``); the docs sample has a
  current offering with three packages, a second one with an empty package and one without packages.
- Subscription transactions and customer events (P14.11): ``GET /v2/projects/{id}/subscriptions/{sub_id}/
  transactions`` answers the subscription's ``transactions`` sorted by ``purchased_at`` (a 404 for an unknown
  subscription) and ``GET /v2/projects/{id}/customers/{cid}/events`` the customer's ``events``; the docs
  sample has two App Store renewals in USD, one Play purchase in TRY and three events, one of which the
  webhook sample delivers too.
- Charts (P4.04): ``GET /v2/projects/{id}/charts/{name}`` answers the project's ``charts`` (a 404 for any
  other chart) without segments; ``segment=<id>`` answers ``chart_segments`` or 400 ``parameter_error``, and
  ``/charts/{name}/options`` lists the offered segment ids (P14.13). ``FakeExportBucket`` is an S3/GCS
  (ListObjectsV2, SigV4 header) or Azure (List Blobs, SAS) bucket of export files; ``docs_export_files()``
  are the Transactions files of the docs sample and ``docs_webhook_bodies()`` its webhook deliveries.
  ``FakeHosts`` routes one transport to several fakes.
"""

import copy
import csv
import gzip
import io
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import parse_qs, quote, unquote, urlsplit
from xml.sax.saxutils import escape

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
    events: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Per customer id: its ``customer.event`` objects (P14.11)."""
    transactions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Per subscription id: its ``subscription_transaction`` objects (P14.11)."""
    apps: list[dict[str, Any]] = field(default_factory=list)
    products: list[dict[str, Any]] = field(default_factory=list)
    charts: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Per chart: the unsegmented answer (no ``segment`` parameter), which carries no segments."""
    chart_segments: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    """Per chart and segment id: the answer to ``segment=<id>`` (P14.13)."""
    chart_options: dict[str, list[str]] = field(default_factory=dict)
    """Per chart: the segment ids ``/options`` offers; defaults to the ids of ``chart_segments``. An offered
    id without an answer is refused with 400 ``parameter_error``, as RevenueCat refuses one it cannot use."""
    offerings: list[dict[str, Any]] = field(default_factory=list)
    """Offerings with a nested ``packages`` list, each package with a nested ``products`` list (ids)."""

    def package(self, package_id: str) -> dict[str, Any] | None:
        return next(
            (pkg for o in self.offerings for pkg in o.get("packages", []) if pkg["id"] == package_id), None
        )

    def rows(self) -> int:
        """The raw rows a full scan of this project yields."""
        per_customer = (self.subscriptions, self.purchases, self.attributes, self.events)
        asked = {
            str(sub["id"])
            for subs in self.subscriptions.values()
            for sub in subs
            if sub.get("store") in ("app_store", "play_store")
        }
        renewals = sum(len(v) for sid, v in self.transactions.items() if sid in asked)
        return (
            len(self.customers)
            + len(self.products)
            + sum(len(v) for m in per_customer for v in m.values())
            + renewals
        )

    def subscription(self, subscription_id: str) -> dict[str, Any] | None:
        return next(
            (sub for subs in self.subscriptions.values() for sub in subs if sub["id"] == subscription_id),
            None,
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


def _money(currency: str, gross: str, commission: str, tax: str, proceeds: str) -> dict[str, Any]:
    return {**_usd(gross, commission, tax, proceeds), "currency": currency}


def renewal(
    tx_id: str, day: str, hour: int, ends: str, local: dict[str, Any], usd: dict[str, Any], store_product: str
) -> dict[str, Any]:
    """One ``subscription_transaction`` in the documented shape (P14.11)."""
    return {"object": "subscription_transaction", "id": tx_id, "purchased_at": _ms(day, hour),
            "expiration_date": _ms(ends, hour), "effective_expiration_date": _ms(ends, hour),
            "product_store_identifier": store_product, "revenue_in_local_currency": local,
            "revenue_in_usd": usd}  # fmt: skip


def customer_event(event_id: str, kind: str, day: str, hour: int, **body: object) -> dict[str, Any]:
    """One ``customer.event`` in the documented shape (P14.11); ``body`` varies by type."""
    return {"object": "customer.event", "id": event_id, "app_id": body.pop("app_id", "app1a2b3c4"),
            "type": kind, "body": body, "created_at": _ms(day, hour) + 1500,
            "occurred_at": _ms(day, hour)}  # fmt: skip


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
    p.transactions = {
        "sub1ab2c3d4e5": [
            renewal("2000000845123456", "2026-01-02", 8, "2026-01-09", _money("USD", "0", "0", "0", "0"),
                    _usd("0", "0", "0", "0"), "mw_premium_monthly"),
            renewal("2000000845123457", "2026-01-09", 8, "2026-02-09",
                    _money("USD", "9.99", "1.5", "0.75", "7.74"), _usd("9.99", "1.5", "0.75", "7.74"),
                    "mw_premium_monthly"),
        ],
        "sub6f7g8h9i0j": [
            renewal("GPA.3345-1234-5678-90123", "2025-11-14", 7, "2026-01-04",
                    _money("TRY", "899.99", "135", "150.03", "614.96"), _usd("29.99", "4.5", "5.4", "20.09"),
                    "mw_premium_annual:base"),
        ],
    }  # fmt: skip
    p.events = {
        "rc-user-001": [
            # the webhook delivers the same event (whevt-0001): core keeps one row per event id
            customer_event("whevt-0001", "INITIAL_PURCHASE", "2026-01-02", 8, period_type="TRIAL",
                           transaction_id="2000000845123456", app_user_id="rc-user-001"),
            customer_event("rcevt-0101", "RENEWAL", "2026-01-09", 8, period_type="NORMAL",
                           is_trial_conversion=True, transaction_id="2000000845123457",
                           app_user_id="rc-user-001"),
        ],
        "rc-user-002": [
            customer_event("rcevt-0201", "EXPIRATION", "2026-01-04", 7, app_id="app5e6f7g8",
                           expiration_reason="UNSUBSCRIBE", app_user_id="rc-user-002"),
        ],
        "rc-user-003": [],
    }  # fmt: skip
    p.charts = docs_charts()
    p.chart_segments = docs_chart_segments()
    p.offerings = docs_offerings(p.id)
    return [p]


def _package(pid: str, ident: str, lookup: str, position: int | None, products: list[str]) -> dict[str, Any]:
    return {"object": "package", "id": ident, "lookup_key": lookup,
            "display_name": lookup.removeprefix("$rc_"), "position": position,
            "created_at": _ms("2025-06-03"), "products": products}  # fmt: skip


def docs_offerings(pid: str) -> list[dict[str, Any]]:
    """The documented offering and package shapes with synthetic values (P4.14 re-records)."""
    return [
        {"object": "offering", "id": "ofrnge1a2b3c4d5", "lookup_key": "default", "display_name": "Default",
         "is_current": True, "created_at": _ms("2025-06-03"), "project_id": pid,
         "metadata": {"title": "Go Premium", "cta": {"color": "#FFAA00"}},
         "packages": [
             _package(pid, "pkge1a2b3c4d5", "$rc_monthly", 1, ["prod1a2b3c4d5e"]),
             _package(pid, "pkge6f7g8h9i0", "$rc_annual", 2, ["prod6f7g8h9i0j"]),
             _package(pid, "pkgek1l2m3n4o", "$rc_lifetime", 3, ["prodk1l2m3n4o5"]),
         ]},
        {"object": "offering", "id": "ofrngf6g7h8i9j0", "lookup_key": "winter_sale",
         "display_name": "Winter sale",
         "is_current": False, "created_at": _ms("2025-12-01"), "project_id": pid, "metadata": None,
         "packages": [
             _package(pid, "pkgep1q2r3s4t", "$rc_annual", 1, ["prod6f7g8h9i0j", "prod1a2b3c4d5e"]),
             _package(pid, "pkgeu5v6w7x8y", "$rc_custom_gift", None, []),
         ]},
        {"object": "offering", "id": "ofrngz9y8x7w6v", "lookup_key": "holdout", "display_name": "Holdout",
         "is_current": False, "created_at": _ms("2026-01-05"), "project_id": pid, "metadata": {},
         "packages": []},
    ]  # fmt: skip


def _cohort(day: str) -> int:
    return _ms(day, 0) // 1000


def docs_charts() -> dict[str, dict[str, Any]]:
    """Two charts in the documented ``chart_data`` shape (synthetic values; P4.14 re-records)."""
    days = ("2026-01-07", "2026-01-08", "2026-01-09", "2026-01-10")
    revenue = {
        "object": "chart_data", "category": "revenue", "display_name": "Revenue", "resolution": "day",
        "yaxis_currency": "USD", "last_computed_at": _ms("2026-01-10", 23),
        "measures": [{"display_name": "Revenue", "unit": "$", "decimals": 2},
                     {"display_name": "Transactions", "unit": "#", "decimals": 0}],
        "values": [
            *({"cohort": _cohort(d), "measure": 0, "value": v, "incomplete": d == days[-1]}
              for d, v in zip(days, (0, 0, 9.99, 49.99), strict=True)),
            *({"cohort": _cohort(d), "measure": 1, "value": n, "incomplete": d == days[-1]}
              for d, n in zip(days, (0, 0, 1, 1), strict=True)),
        ],
    }  # fmt: skip
    actives = {
        "object": "chart_data", "category": "subscription_state", "display_name": "Active Subscriptions",
        "resolution": "day", "yaxis_currency": None, "last_computed_at": _ms("2026-01-10", 23),
        "measures": [{"display_name": "Actives", "unit": "#", "decimals": 0}],
        "values": [
            {"cohort": _cohort(d), "measure": 0, "value": 1, "incomplete": False} for d in days[:3]
        ],
    }  # fmt: skip
    return {"revenue": revenue, "actives": actives}


def docs_chart_segments() -> dict[str, dict[str, dict[str, Any]]]:
    """The segmented answers of the docs charts (P14.13): actives by platform (synthetic values)."""
    days = ("2026-01-07", "2026-01-08", "2026-01-09")
    platform = {
        "object": "chart_data", "category": "subscription_state", "display_name": "Active Subscriptions",
        "resolution": "day", "yaxis_currency": None, "last_computed_at": _ms("2026-01-10", 23),
        "measures": [{"display_name": "Actives", "unit": "#", "decimals": 0}],
        "segments": [{"display_name": "iOS", "is_total": False, "is_other": False},
                     {"display_name": "Android", "is_total": False, "is_other": False}],
        "values": [
            {"cohort": _cohort(d), "measure": 0, "segment": seg, "value": n, "incomplete": False}
            for d in days for seg, n in ((0, 1), (1, 0))
        ],
    }  # fmt: skip
    return {"actives": {"platform": platform}}


EXPORT_COLUMNS: Final = (
    "rc_original_app_user_id", "rc_last_seen_app_user_id_alias", "country", "product_identifier",
    "start_time", "end_time", "store", "is_auto_renewable", "is_trial_period", "is_in_intro_offer_period",
    "is_sandbox", "price_in_usd", "takehome_percentage", "store_transaction_id",
    "original_store_transaction_id", "refunded_at", "unsubscribe_detected_at", "billing_issues_detected_at",
    "purchased_currency", "price_in_purchased_currency", "entitlement_identifiers", "renewal_number",
    "is_trial_conversion", "presented_offering", "reserved_subscriber_attributes",
    "custom_subscriber_attributes", "platform", "ownership_type", "product_duration",
    "grace_period_end_time", "tax_percentage", "commission_percentage",
    "purchase_price_in_purchased_currency", "purchase_price_in_usd", "offer", "offer_type", "updated_at",
)  # fmt: skip
"""The Transactions columns the docs sample writes (a subset of the documented export columns)."""


def _tx(**values: object) -> dict[str, object]:
    row: dict[str, object] = dict.fromkeys(EXPORT_COLUMNS, "")
    row.update({"is_sandbox": "false", "is_in_intro_offer_period": "false", "ownership_type": "PURCHASED",
                "reserved_subscriber_attributes": "{}", "custom_subscriber_attributes": "{}"})  # fmt: skip
    row.update(values)
    return row


def docs_export_rows() -> list[list[dict[str, object]]]:
    """Two daily Transactions files of the docs sample: the second refunds the Play purchase."""
    trial = _tx(
        rc_original_app_user_id="rc-user-001",
        rc_last_seen_app_user_id_alias="rc-user-001",
        country="US",
        product_identifier="mw_premium_monthly",
        start_time="2026-01-02 08:00:00",
        end_time="2026-01-09 08:00:00",
        store="app_store",
        is_auto_renewable="true",
        is_trial_period="true",
        price_in_usd="0",
        takehome_percentage="0.85",
        store_transaction_id="2000000845123456",
        original_store_transaction_id="2000000845123456",
        purchased_currency="USD",
        price_in_purchased_currency="0",
        entitlement_identifiers='["premium"]',
        renewal_number="1",
        is_trial_conversion="false",
        presented_offering="default",
        platform="iOS",
        product_duration="P1M",
        tax_percentage="0",
        commission_percentage="0.15",
        purchase_price_in_purchased_currency="0",
        purchase_price_in_usd="0",
        updated_at="2026-01-02 08:00:05",
        reserved_subscriber_attributes='{"$mediaSource": {"value": "Apple Search Ads"}}',
    )
    converted = _tx(
        rc_original_app_user_id="rc-user-001",
        rc_last_seen_app_user_id_alias="rc-user-001",
        country="US",
        product_identifier="mw_premium_monthly",
        start_time="2026-01-09 08:00:00",
        end_time="2026-02-09 08:00:00",
        store="app_store",
        is_auto_renewable="true",
        is_trial_period="false",
        price_in_usd="9.99",
        takehome_percentage="0.85",
        store_transaction_id="2000000845123457",
        original_store_transaction_id="2000000845123456",
        purchased_currency="USD",
        price_in_purchased_currency="9.99",
        entitlement_identifiers='["premium"]',
        renewal_number="2",
        is_trial_conversion="true",
        presented_offering="default",
        platform="iOS",
        product_duration="P1M",
        tax_percentage="0.0751",
        commission_percentage="0.15",
        purchase_price_in_purchased_currency="9.99",
        purchase_price_in_usd="9.99",
        updated_at="2026-01-09 08:00:07",
    )
    play = _tx(
        rc_original_app_user_id="rc-user-002",
        rc_last_seen_app_user_id_alias="rc-user-002",
        country="TR",
        product_identifier="mw_premium_annual:base",
        start_time="2025-11-14 07:00:00",
        end_time="2026-01-04 07:00:00",
        store="play_store",
        is_auto_renewable="true",
        is_trial_period="false",
        price_in_usd="29.99",
        takehome_percentage="0.85",
        store_transaction_id="GPA.3345-1234-5678-90123",
        original_store_transaction_id="GPA.3345-1234-5678-90123",
        purchased_currency="TRY",
        price_in_purchased_currency="899.99",
        renewal_number="1",
        is_trial_conversion="false",
        platform="Android",
        product_duration="P1Y",
        tax_percentage="0.1667",
        commission_percentage="0.15",
        purchase_price_in_purchased_currency="899.99",
        purchase_price_in_usd="29.99",
        updated_at="2025-11-14 07:00:09",
    )
    lifetime = _tx(
        rc_original_app_user_id="rc-user-003",
        rc_last_seen_app_user_id_alias="rc-user-003",
        country="DE",
        product_identifier="mw_lifetime",
        start_time="2026-01-10 10:00:00",
        store="app_store",
        is_auto_renewable="false",
        is_trial_period="false",
        price_in_usd="49.99",
        takehome_percentage="0.85",
        store_transaction_id="2000000845999999",
        original_store_transaction_id="2000000845999999",
        purchased_currency="EUR",
        price_in_purchased_currency="45.99",
        renewal_number="1",
        is_trial_conversion="false",
        presented_offering="default",
        platform="iOS",
        tax_percentage="0.1597",
        commission_percentage="0.15",
        purchase_price_in_purchased_currency="45.99",
        purchase_price_in_usd="49.99",
        updated_at="2026-01-10T10:00:03Z",
    )
    refunded = dict(play)
    refunded.update(refunded_at="2026-01-11 12:30:00", price_in_usd="0", price_in_purchased_currency="0",
                    updated_at="2026-01-11 12:30:04")  # fmt: skip
    return [[trial, converted, play, lifetime], [refunded]]


def csv_gz(rows: Sequence[Mapping[str, object]]) -> bytes:
    """Rows as an export ``.csv.gz`` file (fixed mtime, so the bytes are stable)."""
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=list(EXPORT_COLUMNS))
    writer.writeheader()
    writer.writerows(rows)
    return gzip.compress(text.getvalue().encode(), mtime=0)


def docs_export_files(prefix: str = "revenuecat/") -> dict[str, bytes]:
    """The docs sample's export files by object key."""
    first, second = docs_export_rows()
    return {
        f"{prefix}proj1ab2c3d4_transactions_2026-01-10.csv.gz": csv_gz(first),
        f"{prefix}proj1ab2c3d4_transactions_2026-01-11.csv.gz": csv_gz(second),
        f"{prefix}README.txt": b"not an export file",
    }


def webhook_body(event_id: str, kind: str, day: str, hour: int, **fields: object) -> bytes:
    """One webhook delivery in the documented shape."""
    event: dict[str, object] = {
        "id": event_id, "type": kind, "event_timestamp_ms": _ms(day, hour), "app_id": "app1a2b3c4",
        "environment": "PRODUCTION", "aliases": [], "subscriber_attributes": {},
    }  # fmt: skip
    event.update(fields)
    return json.dumps({"api_version": "1.0", "event": event}, sort_keys=True).encode()


def docs_webhook_bodies() -> list[bytes]:
    """Deliveries of the docs sample: duplicates of export rows, a redelivery and webhook-only events."""
    return [
        webhook_body("whevt-0001", "INITIAL_PURCHASE", "2026-01-02", 8, app_user_id="rc-user-001",
                     original_app_user_id="rc-user-001", product_id="mw_premium_monthly", store="APP_STORE",
                     period_type="TRIAL", transaction_id="2000000845123456",
                     original_transaction_id="2000000845123456", purchased_at_ms=_ms("2026-01-02", 8),
                     expiration_at_ms=_ms("2026-01-09", 8), price=0, price_in_purchased_currency=0,
                     currency="USD", country_code="US"),
        webhook_body("whevt-0002", "CANCELLATION", "2026-01-11", 12, app_user_id="rc-user-002",
                     product_id="mw_premium_annual:base", store="PLAY_STORE", period_type="NORMAL",
                     transaction_id="GPA.3345-1234-5678-90123", cancel_reason="CUSTOMER_SUPPORT",
                     price=-29.99, price_in_purchased_currency=-899.99, currency="TRY", country_code="TR"),
        webhook_body("whevt-0003", "EXPIRATION", "2026-01-04", 7, app_user_id="rc-user-002",
                     product_id="mw_premium_annual:base", store="PLAY_STORE", period_type="NORMAL",
                     transaction_id="GPA.3345-1234-5678-90123", expiration_reason="UNSUBSCRIBE",
                     country_code="TR"),
        webhook_body("whevt-0003", "EXPIRATION", "2026-01-04", 7, app_user_id="rc-user-002",
                     product_id="mw_premium_annual:base", store="PLAY_STORE", period_type="NORMAL",
                     transaction_id="GPA.3345-1234-5678-90123", expiration_reason="UNSUBSCRIBE",
                     country_code="TR"),
        webhook_body("whevt-0004", "RENEWAL", "2026-02-09", 8, app_user_id="rc-user-001",
                     product_id="mw_premium_monthly", store="APP_STORE", period_type="NORMAL",
                     transaction_id="2000000845123458", original_transaction_id="2000000845123456",
                     is_trial_conversion=False, price=9.99, price_in_purchased_currency=9.99,
                     currency="USD", country_code="US", takehome_percentage=0.85),
    ]  # fmt: skip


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
        p.events[cid] = [customer_event(f"evtc{i}", "RENEWAL", "2026-01-01", 9)]
    return [p]


_PERMISSIONS: Final = {
    "projects": "project_configuration:projects:read",
    "apps": "project_configuration:apps:read",
    "products": "project_configuration:products:read",
    "customers": "customer_information:customers:read",
    "attributes": "customer_information:customers:read",
    "subscriptions": "customer_information:subscriptions:read",
    "purchases": "customer_information:purchases:read",
    "events": "customer_information:customers:read",
    "transactions": "customer_information:subscriptions:read",
    "charts": "charts_metrics:charts:read",
    "offerings": "project_configuration:offerings:read",
    "packages": "project_configuration:packages:read",
}


def _item_id(item: Mapping[str, Any]) -> str:
    """The paging cursor of a list item (a package's product items carry the product's id)."""
    if "product" in item and "id" not in item:
        return str(item["product"]["id"])
    return str(item.get("id", item.get("name")))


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

    def _chart(
        self, project: FakeProject, name: str, options: bool, query: Mapping[str, list[str]]
    ) -> Response:
        """A chart answer, its ``/options`` or a refusal (P4.04, P14.13): the unsegmented answer carries no
        segments; ``segment=<id>`` answers that segmentation or 400 ``parameter_error``."""
        if _PERMISSIONS["charts"] in self.forbidden:
            return _error(403, "authorization_error", f"The API key lacks {_PERMISSIONS['charts']}.")
        chart = project.charts.get(name)
        if chart is None:
            return _error(404, "resource_missing", "Chart not found.")
        by_segment = project.chart_segments.get(name, {})
        if options:
            offered = project.chart_options.get(name, list(by_segment))
            body: dict[str, Any] = {
                "object": "chart_options",
                "resolutions": [{"id": "day", "display_name": "Day"}],
                "segments": [{"id": s, "display_name": s.title()} for s in offered],
                "filters": [],
            }
            return Response(200, json.dumps(body).encode(), JSON)
        segment = query.get("segment", [None])[0]
        if segment is None:
            return Response(200, json.dumps(chart).encode(), JSON)
        answer = by_segment.get(segment)
        if answer is None:
            return _error(400, "parameter_error", f"Segment {segment} is not available for chart {name}.")
        return Response(200, json.dumps(answer).encode(), JSON)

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
                and rest[3] in ("subscriptions", "purchases", "attributes", "events")
            ):
                kind = rest[3]
                by_customer: Mapping[str, list[dict[str, Any]]] = getattr(project, kind)
                if rest[2] not in by_customer and all(c["id"] != rest[2] for c in project.customers):
                    return _error(404, "resource_missing", "Customer not found.")
                items = by_customer.get(rest[2], [])
            elif len(rest) == 4 and rest[1] == "subscriptions" and rest[3] == "transactions":
                kind = "transactions"
                if project.subscription(rest[2]) is None:
                    return _error(404, "resource_missing", "Subscription not found.")
                items = sorted(project.transactions.get(rest[2], []), key=lambda t: int(t["purchased_at"]))
            elif rest[1:] == ["offerings"]:
                kind = "offerings"
                items = [{k: v for k, v in o.items() if k != "packages"} for o in project.offerings]
            elif len(rest) == 4 and rest[1] == "offerings" and rest[3] == "packages":
                kind = "packages"
                offering = next((o for o in project.offerings if o["id"] == rest[2]), None)
                if offering is None:
                    return _error(404, "resource_missing", "Offering not found.")
                items = [{k: v for k, v in pkg.items() if k != "products"} for pkg in offering["packages"]]
            elif len(rest) == 4 and rest[1] == "packages" and rest[3] == "products":
                kind = "packages"
                package = project.package(rest[2])
                if package is None:
                    return _error(404, "resource_missing", "Package not found.")
                by_id = {prod["id"]: prod for prod in project.products}
                items = [
                    {
                        "product": by_id.get(ident, {"object": "product", "id": ident}),
                        "eligibility_criteria": "all",
                    }
                    for ident in package["products"]
                ]
            elif rest[1:2] == ["charts"] and (len(rest) == 3 or (len(rest) == 4 and rest[3] == "options")):
                return self._chart(project, rest[2], len(rest) == 4, parse_qs(parts.query))
        if items is None:
            return _error(404, "resource_missing", "Not found.")
        permission = _PERMISSIONS[kind]
        if permission in self.forbidden:
            return _error(403, "authorization_error", f"The API key lacks {permission}.")
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        limit = min(int(q.get("limit", "20")), self.page_size)
        start = 0
        if "starting_after" in q:
            ids = [_item_id(i) for i in items]
            start = ids.index(q["starting_after"]) + 1 if q["starting_after"] in ids else len(ids)
        page = copy.deepcopy(items[start : start + limit])
        body: dict[str, Any] = {"object": "list", "items": page, "next_page": None, "url": parts.path}
        if start + limit < len(items):
            last = _item_id(page[-1])
            following = f"{parts.path}?starting_after={last}&limit={limit}"
            body["next_page"] = (
                f"https://{self.redirect_host}{following}" if self.redirect_host is not None else following
            )
        return Response(200, json.dumps(body).encode(), JSON)


# --- the export bucket -------------------------------------------------------------------------------------


@dataclass
class FakeExportBucket:
    """A read-only bucket of export files: S3/GCS ListObjectsV2 + GetObject, or Azure List Blobs + Get Blob.

    S3/GCS requests must carry a SigV4 ``Authorization`` header of ``access_id``; Azure requests the SAS
    token ``sig``. A wrong credential is a 403; ``page_size`` pages the listing.
    """

    files: Mapping[str, bytes] = field(default_factory=docs_export_files)
    provider: str = "s3"
    bucket: str = "mw-exports"
    region: str = "eu-west-1"
    access_id: str = "AKIAEXPORTREADONLY"
    sas_signature: str = "fakesig"
    page_size: int = 2
    seen: list[str] = field(default_factory=list)

    @property
    def host(self) -> str:
        if self.provider == "gcs":
            return "storage.googleapis.com"
        if self.provider == "azure":
            return f"{self.access_id}.blob.core.windows.net"
        return f"{self.bucket}.s3.{self.region}.amazonaws.com"

    def _etag(self, key: str) -> str:
        import hashlib

        return hashlib.md5(self.files[key], usedforsecurity=False).hexdigest()

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request.url)
        parts = urlsplit(request.url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        headers = {k.lower(): v for k, v in request.headers.items()}
        if request.method != "GET":
            return Response(405, b"<Error><Code>MethodNotAllowed</Code></Error>")
        if self.provider == "azure":
            if q.get("sig") != self.sas_signature or headers.get("x-ms-version") is None:
                return Response(403, b"<Error><Code>AuthenticationFailed</Code></Error>")
        elif not headers.get("authorization", "").startswith(
            f"AWS4-HMAC-SHA256 Credential={self.access_id}/"
        ):
            return Response(403, b"<Error><Code>AccessDenied</Code></Error>")
        path = unquote(parts.path)
        root = "/" if self.provider == "s3" else f"/{self.bucket}"
        prefix = q.get("prefix", "")
        keys = sorted(k for k in self.files if k.startswith(prefix))
        listing = (self.provider == "azure" and q.get("comp") == "list") or (
            self.provider != "azure" and q.get("list-type") == "2"
        )
        if listing and path.rstrip("/") == root.rstrip("/"):
            return self._listing(keys, q)
        key = path.removeprefix(root).lstrip("/")
        if key not in self.files:
            return Response(404, b"<Error><Code>NoSuchKey</Code></Error>")
        return Response(200, self.files[key], {"ETag": f'"{self._etag(key)}"'})

    def _listing(self, keys: list[str], q: Mapping[str, str]) -> Response:
        token = q.get("marker" if self.provider == "azure" else "continuation-token")
        start = keys.index(token) if token in keys else 0
        asked = q.get("maxresults" if self.provider == "azure" else "max-keys", "1000")
        size = min(self.page_size, int(asked))
        page, rest = keys[start : start + size], keys[start + size :]
        if self.provider == "azure":
            blobs = "".join(
                f"<Blob><Name>{escape(k)}</Name><Properties><Etag>0x{self._etag(k)}</Etag>"
                f"<Content-Length>{len(self.files[k])}</Content-Length></Properties></Blob>"
                for k in page
            )
            marker = f"<NextMarker>{escape(rest[0])}</NextMarker>" if rest else "<NextMarker />"
            body = (
                '<?xml version="1.0" encoding="utf-8"?>'
                f"<EnumerationResults><Blobs>{blobs}</Blobs>{marker}</EnumerationResults>"
            )
        else:
            items = "".join(
                f"<Contents><Key>{escape(k)}</Key><ETag>&quot;{self._etag(k)}&quot;</ETag>"
                f"<Size>{len(self.files[k])}</Size></Contents>"
                for k in page
            )
            more = f"<NextContinuationToken>{escape(rest[0])}</NextContinuationToken>" if rest else ""
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<Name>{self.bucket}</Name><KeyCount>{len(page)}</KeyCount>"
                f"<IsTruncated>{'true' if rest else 'false'}</IsTruncated>{items}{more}</ListBucketResult>"
            )
        return Response(200, body.encode(), {"Content-Type": "application/xml"})


@dataclass
class FakeHosts:
    """One transport for several fakes, chosen by host (the REST API and an export bucket)."""

    routes: Mapping[str, Callable[[Request], Awaitable[Response]]]

    async def __call__(self, request: Request) -> Response:
        host = (urlsplit(request.url).hostname or "").lower()
        target = self.routes.get(host)
        if target is None:
            return Response(404, b"no fake for this host")
        return await target(request)


def docs_credential(bucket: FakeExportBucket | None = None, **extra: str) -> dict[str, str]:
    """A credential of the docs sample with the export bucket of ``bucket``."""
    bucket = bucket or FakeExportBucket()
    credential = {"secret_key": "sk_fixture_not_a_real_key", "export_provider": bucket.provider,
                  "export_bucket": bucket.bucket, "export_prefix": "revenuecat/",
                  "export_access_id": bucket.access_id}  # fmt: skip
    if bucket.provider == "s3":
        credential["export_region"] = bucket.region
    credential["export_secret"] = (
        f"sv=2021-08-06&sp=rl&sig={quote(bucket.sas_signature)}"
        if bucket.provider == "azure"
        else "fake-secret-key-for-tests"
    )
    credential.update(extra)
    return credential


def at(day: str, hour: int = 0) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00").replace(tzinfo=UTC)
