# SPDX-License-Identifier: AGPL-3.0-only

"""SP-03 spike: RevenueCat export column mapping and REST scan duration.

Questions (spikes SP-03, docs/connectors/revenuecat.md):

1. How do the Scheduled Data Exports **Transactions** columns map to ``core.transactions``,
   ``core.customer_attributes`` and the attribution fields? No export bucket exists for the pilot project
   yet, so the column list is the official one (RevenueCat "Scheduled Data Exports" page, read
   2026-11-04) and every row of ``EXPORT_COLUMNS`` is marked ``origin = docs``.
2. How long does the nightly REST customer scan take for 10k, 100k and 1M customers? Success criterion:
   100k customers in under 6 hours.

The duration model is ``requests x seconds per request``: ``scan_requests`` is the exact request count of
``RevenueCatConnector.scan`` (``count_scan_requests`` proves it against the fake API), and the seconds per
request are the larger of the measured round trip (the scan awaits one request at a time) and the declared
pace (8 a second, 28,800 an hour).

``python -m spikes.sp03 probe --project <id>`` measures the round trip on a real project with **GET
requests only** (owner accounts are read-only, TODO P4): one page of projects, the overview metrics, up to
``--max-pages`` customer list pages and, for the first ``--sample`` customers, their subscriptions,
purchases and attributes. It prints only counts, timings, header values and attribute **names** (never an
id or a value). The key is read from ``MIA_REVENUECAT_SECRET_KEY``. ``python -m spikes.sp03 table`` prints
the estimates; ``tests/spikes/test_sp03_revenuecat.py`` keeps the mapping and the model honest.
"""

import argparse
import asyncio
import json
import math
import os
import statistics
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote

from mia.connectors.base import ConnectorError, HttpClient, Transport, make_client
from mia.connectors.revenuecat import budget
from mia.connectors.revenuecat.connector import (
    BASE_URL,
    PAGE_LIMIT,
    SECRET_KEY_ENV,
    RevenueCatConnector,
)
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi

# --- 1. export column mapping ------------------------------------------------------------------------------

KEPT: Final = "kept"
"""Parsed into ``raw.revenuecat__transactions`` (``export.TRANSACTIONS_SCHEMA``)."""
GAP: Final = "gap"
"""In the official export, dropped by the parser (it keeps known columns only); none since P4.20."""


@dataclass(frozen=True)
class ExportColumn:
    name: str
    status: str  # KEPT or GAP
    target: str  # where it lands; "raw" = kept in raw only
    origin: str = "docs"


EXPORT_COLUMNS: Final[tuple[ExportColumn, ...]] = (
    ExportColumn("rc_original_app_user_id", KEPT, "core.transactions.rc_original_app_user_id"),
    ExportColumn("rc_last_seen_app_user_id_alias", KEPT, "core.transactions.rc_last_seen_app_user_id_alias"),
    ExportColumn("country", KEPT, "core.transactions.country"),
    ExportColumn("country_source", KEPT, "core.transactions.country_source"),
    ExportColumn("product_identifier", KEPT, "core.transactions.product_id"),
    ExportColumn("product_display_name", KEPT, "core.transactions.product_display_name"),
    ExportColumn("product_duration", KEPT, "core.transactions.product_duration"),
    ExportColumn("start_time", KEPT, "core.transactions.purchased_at"),
    ExportColumn("end_time", KEPT, "core.transactions.expires_at"),
    ExportColumn("grace_period_end_time", KEPT, "raw"),
    ExportColumn("effective_end_time", KEPT, "core.transactions.effective_end_time"),
    ExportColumn("store", KEPT, "core.transactions.store"),
    ExportColumn("is_auto_renewable", KEPT, "core.transactions.is_auto_renewable"),
    ExportColumn("is_trial_period", KEPT, "core.transactions.is_trial_period"),
    ExportColumn("is_in_intro_offer_period", KEPT, "core.transactions.is_in_intro_offer_period"),
    ExportColumn("is_sandbox", KEPT, "core.transactions.environment"),
    ExportColumn("price_in_usd", KEPT, "core.transactions.price_usd"),
    ExportColumn("purchase_price_in_usd", KEPT, "core.transactions.purchase_price_usd"),
    ExportColumn("takehome_percentage", KEPT, "core.transactions.takehome_percentage"),
    ExportColumn("tax_percentage", KEPT, "core.transactions.tax_percentage"),
    ExportColumn("commission_percentage", KEPT, "core.transactions.commission_percentage"),
    ExportColumn("store_transaction_id", KEPT, "core.transactions.store_transaction_id"),
    ExportColumn("original_store_transaction_id", KEPT, "core.transactions.original_store_transaction_id"),
    ExportColumn("refunded_at", KEPT, "core.transactions.refunded_at"),
    ExportColumn("unsubscribe_detected_at", KEPT, "core.transactions.unsubscribe_detected_at"),
    ExportColumn("billing_issues_detected_at", KEPT, "core.transactions.billing_issues_detected_at"),
    ExportColumn("purchased_currency", KEPT, "core.transactions.currency"),
    ExportColumn("price_in_purchased_currency", KEPT, "core.transactions.price"),
    ExportColumn("purchase_price_in_purchased_currency", KEPT, "core.transactions.purchase_price"),
    ExportColumn("entitlement_identifiers", KEPT, "raw"),
    ExportColumn("renewal_number", KEPT, "core.transactions.renewal_number"),
    ExportColumn("is_trial_conversion", KEPT, "core.transactions.is_trial_conversion"),
    ExportColumn("presented_offering", KEPT, "core.transactions.presented_offering"),
    ExportColumn("ownership_type", KEPT, "core.transactions.ownership_type"),
    ExportColumn("reserved_subscriber_attributes", KEPT, "raw (JSON; core.customer_attributes candidate)"),
    ExportColumn("custom_subscriber_attributes", KEPT, "raw (JSON; core.customer_attributes candidate)"),
    ExportColumn("platform", KEPT, "core.transactions.platform"),
    ExportColumn("updated_at", KEPT, "core.transactions.updated_at"),
    ExportColumn("offer", KEPT, "core.transactions.offer"),
    ExportColumn("offer_type", KEPT, "core.transactions.offer_type"),
    ExportColumn("first_seen_time", KEPT, "raw (core.customers.first_seen_at comes from REST)"),
    ExportColumn("first_seen_or_purchased_time", KEPT, "raw (not selected by default)"),
    ExportColumn("auto_resume_time", KEPT, "core.transactions.auto_resume_time"),
    ExportColumn(
        "cancel_survey_reason", KEPT, "raw (Play survey free text, untrusted; not selected by default)"
    ),
    ExportColumn("enrolled_experiments_by_layer", KEPT, "raw (JSON)"),
    ExportColumn("payment_objects", KEPT, "raw (JSON; not selected by default)"),
)
"""Every Transactions column of the official export (read 2026-11-04) and where MIA puts it."""

ATTRIBUTION_KEYS: Final = (
    "$mediaSource",
    "$campaign",
    "$adGroup",
    "$ad",
    "$keyword",
    "$creative",
    "$appleAdsCampaignId",
    "$appleAdsAdGroupId",
    "$appleAdsKeywordId",
    "$appleAdsAdId",
    "$appleAdsOrgId",
    "$appleAdsCountryOrRegion",
    "$claimType",
    "$conversionType",
    "$supplyPlacement",
)
"""Reserved attribution attributes (docs/connectors/revenuecat.md)."""

# --- 2. REST scan duration ---------------------------------------------------------------------------------

DECLARED_RPS: Final = 8.0
"""``connector.yaml`` pace: 8 a second = 480 a minute = 28,800 an hour (Customer Information limit)."""
REQUESTS_PER_CUSTOMER: Final = budget.REQUESTS_PER_CUSTOMER
"""Subscriptions, purchases, attributes and events (P14.11); SP-03 measured three, without events."""
CRITERION_CUSTOMERS: Final = 100_000
CRITERION_SECONDS: Final = 6 * 3600
SIZES: Final = (10_000, 100_000, 1_000_000)


def scan_requests(
    customers: int,
    *,
    store_subscriptions: int = 0,
    page: int = PAGE_LIMIT,
    apps_pages: int = 1,
    product_pages: int = 1,
) -> int:
    """Requests of one ``RevenueCatConnector.scan`` when every per-customer list fits one page: one
    transactions request per App Store or Play Store subscription on top of the customer reads (P14.11)."""
    list_pages = max(1, math.ceil(customers / page))
    return list_pages + REQUESTS_PER_CUSTOMER * customers + store_subscriptions + apps_pages + product_pages


def scan_seconds(customers: int, latency: float, *, concurrency: int = 1, rps: float = DECLARED_RPS) -> float:
    """Wall time: each request costs the larger of its share of the round trip and the declared pace."""
    per_request = max(latency / concurrency, 1.0 / rps)
    return scan_requests(customers) * per_request


def estimates(latency: float) -> list[dict[str, Any]]:
    """Hours per size: as built (one request at a time) and at the declared pace (the floor)."""
    return [
        {
            "customers": n,
            "requests": scan_requests(n),
            "sequential_hours": round(scan_seconds(n, latency) / 3600, 1),
            "at_rate_limit_hours": round(scan_seconds(n, 0.0) / 3600, 1),
        }
        for n in SIZES
    ]


def _subscription(sid: str, customer_id: str, store: str) -> dict[str, Any]:
    return {"object": "subscription", "id": sid, "customer_id": customer_id, "store": store}


def synthetic_project(
    customers: int, project_id: str = "projsp03", *, store_subscribers: int = 0, web_subscribers: int = 0
) -> FakeProject:
    """A fake project of ``customers`` customers without purchases or attributes; the first
    ``store_subscribers`` have one App Store subscription each, the first ``web_subscribers`` one Stripe
    subscription each (no transactions endpoint, so no extra request)."""
    p = FakeProject(project_id, "SP-03")
    p.customers = [
        {"object": "customer", "id": f"c{i:07d}", "project_id": project_id} for i in range(customers)
    ]
    for i, c in enumerate(p.customers):
        cid = c["id"]
        subs = [_subscription(f"sa{i:07d}", cid, "app_store")] if i < store_subscribers else []
        subs += [_subscription(f"sw{i:07d}", cid, "stripe")] if i < web_subscribers else []
        if subs:
            p.subscriptions[cid] = subs
    return p


async def count_scan_requests(customers: int, *, store_subscribers: int = 0, web_subscribers: int = 0) -> int:
    """The requests ``RevenueCatConnector.scan`` really sends for a synthetic project (fake API)."""
    project = synthetic_project(
        customers, store_subscribers=store_subscribers, web_subscribers=web_subscribers
    )
    api = FakeRevenueCatApi([project], page_size=PAGE_LIMIT)
    connector = RevenueCatConnector({"secret_key": "sk_sp03fakekey"}, transport=api)
    await connector.scan(connector.client(), project.id)
    return len(api.seen)


# --- 3. read-only probe of a real project ------------------------------------------------------------------


def _ms_stats(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median_s": round(statistics.median(ordered), 3),
        "p90_s": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 3),
        "mean_s": round(statistics.fmean(ordered), 3),
    }


def _endpoint(path: str) -> str:
    """The endpoint kind of a path, without ids (``customers``, ``attributes``, ``metrics/overview``)."""
    tail = path.split("?")[0].rstrip("/").split("/")
    return "metrics/overview" if tail[-2:] == ["metrics", "overview"] else tail[-1]


async def probe(
    project_id: str, key: str, *, sample: int, max_pages: int, transport: Transport | None = None
) -> dict[str, Any]:
    """Aggregate timings and attribute names of one project, GET requests only (no id or value kept)."""
    connector = RevenueCatConnector({"secret_key": key}, transport=transport)
    client: HttpClient = (
        make_client(connector.egress_domains, rate_limit=connector.rate_limit)
        if transport is None
        else make_client(connector.egress_domains, transport)
    )
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    limits: dict[str, str] = {}

    async def get(path: str, params: Mapping[str, str] | None = None) -> tuple[float, int, dict[str, Any]]:
        url = path if path.startswith("https://") else f"{BASE_URL}{path}"
        started = time.perf_counter()
        response = await client.request("GET", url, params=params, headers=headers)
        took = time.perf_counter() - started
        body = response.body if isinstance(response.body, Mapping) else json.loads(response.body or b"{}")
        for name, value in response.headers.items():
            if name.lower() == "revenuecat-rate-limit-current-limit":
                limits[_endpoint(path)] = value
        return took, response.status, dict(body)

    p = f"/projects/{quote(project_id, safe='')}"
    metrics: dict[str, Any]
    try:  # optional (charts_metrics:charts:read); only a size hint
        _t, _status, overview = await get(f"{p}/metrics/overview")
        metrics = {
            str(m.get("id")): m.get("value") for m in overview.get("metrics", []) if isinstance(m, Mapping)
        }
    except ConnectorError as exc:
        metrics = {"unavailable": type(exc).__name__}

    page_times: list[float] = []
    customer_ids: list[str] = []
    pages = listed = 0
    following: str | None = f"{p}/customers"
    params: Mapping[str, str] | None = {"limit": str(PAGE_LIMIT)}
    while following and pages < max_pages:
        took, status, body = await get(following, params)
        if status != 200:
            break
        page_times.append(took)
        pages += 1
        items = [i for i in body.get("items", []) if isinstance(i, Mapping)]
        listed += len(items)
        if len(customer_ids) < sample:
            customer_ids += [str(i["id"]) for i in items][: sample - len(customer_ids)]
        nxt = body.get("next_page")
        following = (f"https://api.revenuecat.com{nxt}" if nxt.startswith("/") else nxt) if nxt else None
        params = None

    per_customer: list[float] = []
    names: Counter[str] = Counter()
    with_attribution = subscriptions = purchases = 0
    for cid in customer_ids:
        c = f"{p}/customers/{quote(cid, safe='')}"
        for kind in ("subscriptions", "purchases", "attributes"):
            took, status, body = await get(f"{c}/{kind}", {"limit": str(PAGE_LIMIT)})
            per_customer.append(took)
            items = [i for i in body.get("items", []) if isinstance(i, Mapping)] if status == 200 else []
            if kind == "subscriptions":
                subscriptions += len(items)
            elif kind == "purchases":
                purchases += len(items)
            else:
                found = {str(i.get("name")) for i in items}
                names.update(found)
                with_attribution += bool(found & set(ATTRIBUTION_KEYS))
    return {
        "overview_metrics": metrics,
        "customer_pages_read": pages,
        "customers_listed": listed,
        "list_complete": following is None,
        "list_page_latency": _ms_stats(page_times),
        "sampled_customers": len(customer_ids),
        "per_customer_request_latency": _ms_stats(per_customer),
        "subscriptions_seen": subscriptions,
        "purchases_seen": purchases,
        "attribute_names": dict(sorted(names.items())),
        "customers_with_attribution": with_attribution,
        "rate_limit_current_limit": limits,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m spikes.sp03")
    sub = parser.add_subparsers(dest="command", required=True)
    table = sub.add_parser("table", help="print the scan duration estimates")
    table.add_argument("--latency", type=float, default=0.348, help="seconds per request (measured mean)")
    run = sub.add_parser("probe", help="read-only timing probe of a real project")
    run.add_argument("--project", required=True)
    run.add_argument("--sample", type=int, default=100)
    run.add_argument("--max-pages", type=int, default=20)
    args = parser.parse_args(argv)
    if args.command == "table":
        print(json.dumps(estimates(args.latency), indent=2))
        return 0
    key = os.environ.get(SECRET_KEY_ENV, "").strip()
    if not key:
        print(f"{SECRET_KEY_ENV} is not set", file=sys.stderr)
        return 2
    result = asyncio.run(probe(args.project, key, sample=args.sample, max_pages=args.max_pages))
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
