# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat (docs/connectors/revenuecat.md): REST scan, export bucket and Charts of one project.

**Export path** (``export.py``, P4.04): ``pull_export_to_lake`` reads the Scheduled Data Exports
Transactions files of the user's bucket that were not read yet, one ``transactions`` pull per file
(``keyed_upsert`` on the store transaction id, revision ``updated_at``) → ``core.transactions``,
``core.revenue_events`` and ``link.transaction_xref``. **Charts** (``charts.py``, optional):
``pull_charts_to_lake`` writes RevenueCat's own chart values of a window as one ``charts`` pull →
``core.vendor_charts`` (``vendor_computed``). **Webhooks** (``webhook.py``, optional) arrive through
``WebhookInbox``; the REST scan below is the status path.

**REST path:**

RevenueCat's REST API v2 has no ``updated_since`` filter on the customer list, so the status path reads the
whole customer list every night, and per customer its subscriptions, purchases, attributes and events (four
requests a customer) plus the transactions of each App Store or Play Store subscription (one more request
each, P14.11), plus the product catalog and the apps it belongs to. Three requests stay in flight, started no
closer than the declared pace allows (``budget.Pacer``: 8 a second, never more, a retry paced like a first
attempt). One scan becomes seven pulls of the project (the RevenueCat project id is the stream's account):

- ``customers`` → ``core.customers``; ``subscriptions`` → ``core.subscriptions``;
  ``customer_attributes`` → ``core.customer_attributes`` and ``link.attribution_claims``;
  ``products`` → ``core.products``; ``purchases`` (non-subscription) and ``subscription_transactions``
  (every renewal of an App Store or Play Store subscription, with local and USD revenue as RevenueCat
  reports it) → ``core.transactions`` while the project has no export; ``customer_events`` (RevenueCat's
  per-customer event history, the pull equivalent of the webhook feed) → ``core.revenue_events``. A
  subscription of another store (Stripe, RevenueCat Billing, Paddle) has no transactions endpoint: its revenue
  stays in ``total_revenue_in_usd`` and the Charts. The event ``body`` is kept as JSON text (untrusted,
  S-08) until a recorded probe confirms its key set.
- **Budget (P4.21, ADR-0032):** when a full scan's estimate at the declared pace exceeds 6 hours, the scan
  is bounded: the list is still read in full, but the per-customer reads go only to the customers
  ``budget.select_customers`` picks (overdue for the plan's ``refresh_days`` bound, P4.24: at least 14
  nights, more when the nightly read limit cannot cover the list in 14; never read, ``last_seen_at`` moved,
  tonight's rolling share of the oldest of the rest), capped at the requests the budget leaves. Known
  subscribers (the last complete read had a subscription or purchase) come first and are read every night
  (P14.10); when they alone exceed the limit the plan says so and the scan logs a warning.
  ``customers.details_read`` marks the customers read in full tonight; the next night's selection reads
  that history from the lake.
- **Replacement:** ``customers`` and ``products`` are ``replace_scope`` by account: the newest complete scan
  is the list. ``subscriptions``, ``purchases``, ``customer_attributes``, ``subscription_transactions`` and
  ``customer_events`` are ``replace_scope`` by account x customer: per customer the newest pull that read it
  in full is the state. A customer read in full without any item gets one marker row (every column but
  ``customer_id`` empty) so that its read still replaces older rows; the models drop the markers, and a
  customer that a later customer list no longer has (deleted in RevenueCat) leaves ``core``. A per-customer
  read that fails (a refused or failing request) publishes nothing for that customer, which keeps its previous
  read and is read again the next night (V-02). A scan whose list, apps or products fail writes nothing; an
  unchanged pull writes no file (V-08).
- **T-08:** the pinned version ``v2`` is the first path segment of every request.
- **Permissions:** a 403 is re-raised as ``PermissionMissing`` naming the RevenueCat permission the call
  needs; ``test_connection`` makes one small call per permission.
- **Money:** RevenueCat's own USD figures (``revenue_in_usd``, ``total_revenue_in_usd``) are kept exact as
  ``DECIMAL(38,9)`` and documented ``vendor_computed``; MIA adds nothing up (U-01, V-04).
- **Offerings** (``offerings.py``, P7.13, owner decision KR4): ``pull_offerings_to_lake`` writes every
  offering of a project with its packages and their products as one daily full-snapshot ``offerings`` pull
  (``append``) → ``hist.offerings``; it needs the offerings and packages read permissions of project
  configuration, and a 403 there stops only that stream (``optional``).
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive the connector through it.
"""

import asyncio
import json
import logging
import os
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final
from urllib.parse import quote, urljoin

import pyarrow as pa

from mia.connectors.base import (
    AuthError,
    BadResponse,
    ConnectionFacts,
    ConnectorSpec,
    HttpClient,
    PermissionMissing,
    RequestRejected,
    TransientError,
    Transport,
    load_spec,
    make_client,
)
from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
from mia.connectors.base.scope import PullScope, Restatement
from mia.connectors.base.spec import RateLimitSpec
from mia.connectors.revenuecat.budget import (
    IN_FLIGHT,
    REREAD_DAYS,
    TRANSACTION_STORES,
    CustomerRead,
    Pacer,
    ScanPlan,
    bounded_advice,
    duration_text,
    estimate_seconds,
    plan_scan,
    read_history,
    select_customers,
    subscribers_warning,
)
from mia.connectors.revenuecat.charts import (
    CHARTS,
    CHARTS_RATE_LIMIT,
    CHARTS_SCHEMA,
    PERMISSION_CHARTS,
    SEGMENT_DIMENSIONS,
    SEGMENTED_CHARTS,
    layout_changes,
    measure_layout,
    parse_chart,
    parse_chart_options,
    sort_rows,
    stored_layout,
)
from mia.connectors.revenuecat.export import (
    TRANSACTIONS_SCHEMA,
    BucketLocation,
    ExportBucket,
    read_export_file,
)
from mia.connectors.revenuecat.offerings import (
    OFFERINGS_SCHEMA,
    PERMISSION_OFFERINGS,
    PERMISSION_PACKAGES,
    attached_product_id,
    offering_key,
    parse_offering,
    parse_package,
)
from mia.connectors.revenuecat.offerings import STREAM as OFFERINGS_STREAM
from mia.connectors.revenuecat.webhook import STREAM as WEBHOOK_STREAM
from mia.connectors.revenuecat.webhook import WEBHOOK_SCHEMA, WebhookInbox
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

log = logging.getLogger(__name__)

API_VERSION: Final = "v2"
"""RevenueCat REST API version (T-08, docs/deprecations.yaml)."""

HOST: Final = "api.revenuecat.com"
ORIGIN: Final = f"https://{HOST}"
BASE_URL: Final = f"{ORIGIN}/{API_VERSION}"
SOURCE: Final = "revenuecat"
STREAMS: Final = (
    "customers",
    "subscriptions",
    "purchases",
    "customer_attributes",
    "products",
    "subscription_transactions",
    "customer_events",
)
"""The streams of the nightly REST scan."""
PER_CUSTOMER_STREAMS: Final = (
    "subscriptions",
    "purchases",
    "customer_attributes",
    "subscription_transactions",
    "customer_events",
)
"""The streams read per customer: ``replace_scope`` by account x customer (P4.21, P14.11)."""
SIZE_PROBE_PAGES: Final = 10
"""Customer list pages the connection test reads to estimate the scan (1,000 customers, a few seconds)."""
EXPORT_STREAM: Final = "transactions"
CHARTS_STREAM: Final = "charts"
PERMISSION_EXPORT: Final = "export bucket: list and read objects"
NO_EXPORT_REASON: Final = (
    "no export bucket: subscription renewals come from the REST subscription transactions read "
    "(App Store and Play Store only); an export bucket adds renewal_number, refunded_at, offer and tax "
    "columns"
)
"""Why ``transactions`` is not scheduled without an export bucket (P14.14): panel, sync_status and
capabilities."""
PROJECT_SELECTOR: Final = "rc_project"
"""The binding that names the RevenueCat project a scheduled pull reads (P11.14)."""
PAGE_LIMIT: Final = 100
"""Items asked per list page."""
PROBE_LIMIT: Final = 20
"""Items the live check (``live_probe``) asks per list: one page, never followed."""
SECRET_KEY_ENV: Final = "MIA_REVENUECAT_SECRET_KEY"  # noqa: S105 - a variable name, not a secret
"""Where ``mia dev record revenuecat`` (no connection) reads the key; pass it with ``--secret-env`` too."""
_NO_KEY: Final = "no-key-configured"
"""Sent when neither a credential nor the environment names a key: only a fake API accepts it."""

ATTRIBUTION_ATTRIBUTES: Final = frozenset(
    {
        "$mediaSource", "$campaign", "$adGroup", "$ad", "$keyword", "$creative", "$appleAdsCampaignId",
        "$appleAdsAdGroupId", "$appleAdsKeywordId", "$appleAdsAdId", "$appleAdsOrgId",
        "$appleAdsCountryOrRegion", "$claimType", "$conversionType", "$supplyPlacement",
        "$attConsentStatus",
    }
)  # fmt: skip
"""Customer attributes a recorded fixture keeps in clear (``link.attribution_claims`` reads them); every
other attribute value (``$email``, ``$idfa``, push tokens, custom attributes) is pseudonymised (P4.14)."""
PERSONAL_PATHS: Final = (r"/customers/([^/?#]+)",)
"""The customer id in a per-customer URL is the developer's app user id: a fixture keeps its pseudonym."""


def personal_json(obj: Mapping[str, Any]) -> frozenset[str]:
    """The personal keys of one RevenueCat v2 object (``mia dev record``, P4.14): a customer's ``id`` (the
    app user id) and the value of a customer attribute that is not an attribution field."""
    kind = obj.get("object")
    if kind == "customer":
        return frozenset({"id"})
    if kind == "customer.attribute" and obj.get("name") not in ATTRIBUTION_ATTRIBUTES:
        return frozenset({"value"})
    return frozenset()


PERMISSION_PROJECTS: Final = "project_configuration:projects:read"
PERMISSION_APPS: Final = "project_configuration:apps:read"
PERMISSION_PRODUCTS: Final = "project_configuration:products:read"
PERMISSION_CUSTOMERS: Final = "customer_information:customers:read"
PERMISSION_SUBSCRIPTIONS: Final = "customer_information:subscriptions:read"
PERMISSION_PURCHASES: Final = "customer_information:purchases:read"

TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)
_SCALE: Final = Decimal("0.000000001")
_USD_PARTS: Final = ("gross", "commission", "tax", "proceeds")


def _schema(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    "customers": _schema(
        [
            ("customer_id", pa.string(), False),
            ("first_seen_at", TS, True),
            ("last_seen_at", TS, True),
            ("last_seen_app_version", pa.string(), True),
            ("last_seen_country", pa.string(), True),
            ("last_seen_platform", pa.string(), True),
            ("last_seen_platform_version", pa.string(), True),
            # MIA's own mark, not a source value: this scan read the customer's subscriptions, purchases and
            # attributes in full (the bounded scan's history, P4.21)
            ("details_read", pa.bool_(), True),
        ]
    ),
    "subscriptions": _schema(
        [
            ("subscription_id", pa.string(), True),  # empty: a marker row
            ("customer_id", pa.string(), False),
            ("original_customer_id", pa.string(), True),
            ("product_id", pa.string(), True),
            ("store", pa.string(), True),
            ("store_subscription_identifier", pa.string(), True),
            ("environment", pa.string(), True),
            ("status", pa.string(), True),
            ("auto_renewal_status", pa.string(), True),
            ("gives_access", pa.bool_(), True),
            ("pending_payment", pa.bool_(), True),
            ("starts_at", TS, True),
            ("current_period_starts_at", TS, True),
            ("current_period_ends_at", TS, True),
            ("ends_at", TS, True),
            ("country", pa.string(), True),
            ("ownership", pa.string(), True),
            ("presented_offering_id", pa.string(), True),
            *((f"total_revenue_usd_{p}", MONEY, True) for p in _USD_PARTS),
            ("total_revenue_currency", pa.string(), True),
        ]
    ),
    "purchases": _schema(
        [
            ("purchase_id", pa.string(), True),  # empty: a marker row
            ("customer_id", pa.string(), False),
            ("original_customer_id", pa.string(), True),
            ("product_id", pa.string(), True),
            ("store", pa.string(), True),
            ("store_purchase_identifier", pa.string(), True),
            ("environment", pa.string(), True),
            ("status", pa.string(), True),
            ("purchased_at", TS, True),
            ("quantity", pa.int64(), True),
            ("country", pa.string(), True),
            ("ownership", pa.string(), True),
            ("presented_offering_id", pa.string(), True),
            *((f"revenue_usd_{p}", MONEY, True) for p in _USD_PARTS),
            ("revenue_currency", pa.string(), True),
        ]
    ),
    "customer_attributes": _schema(
        [
            ("customer_id", pa.string(), False),
            ("name", pa.string(), True),  # empty: a marker row
            ("value", pa.string(), True),
            ("updated_at", TS, True),
        ]
    ),
    "subscription_transactions": _schema(
        [
            ("subscription_id", pa.string(), True),  # empty: a marker row
            ("customer_id", pa.string(), False),
            ("transaction_id", pa.string(), True),
            ("purchased_at", TS, True),
            ("expires_at", TS, True),
            ("effective_expires_at", TS, True),
            ("product_store_identifier", pa.string(), True),
            ("local_currency", pa.string(), True),
            *((f"local_{p}", MONEY, True) for p in _USD_PARTS),
            *((f"usd_{p}", MONEY, True) for p in _USD_PARTS),
            # the parent subscription's fields (the transaction object does not repeat them)
            ("product_id", pa.string(), True),
            ("store", pa.string(), True),
            ("environment", pa.string(), True),
            ("country", pa.string(), True),
        ]
    ),
    "customer_events": _schema(
        [
            ("event_id", pa.string(), True),  # empty: a marker row
            ("customer_id", pa.string(), False),
            ("app_id", pa.string(), True),
            ("type", pa.string(), True),
            ("occurred_at", TS, True),
            ("created_at", TS, True),
            ("body_json", pa.string(), True),
        ]
    ),
    "products": _schema(
        [
            ("product_id", pa.string(), False),
            ("store_identifier", pa.string(), True),
            ("type", pa.string(), True),
            ("app_id", pa.string(), True),
            ("app_type", pa.string(), True),
            ("display_name", pa.string(), True),
            ("subscription_duration", pa.string(), True),
            ("trial_duration", pa.string(), True),
            ("grace_period_duration", pa.string(), True),
            ("created_at", TS, True),
        ]
    ),
}
"""The raw pull of each REST stream (the lake adds the provenance columns, V-02)."""
RAW_SCHEMAS: Final[Mapping[str, pa.Schema]] = {
    **SCHEMAS,
    EXPORT_STREAM: TRANSACTIONS_SCHEMA,
    WEBHOOK_STREAM: WEBHOOK_SCHEMA,
    CHARTS_STREAM: CHARTS_SCHEMA,
    OFFERINGS_STREAM: OFFERINGS_SCHEMA,
}
"""Every declared stream's raw schema; the warehouse stands in an empty view for a stream without pulls."""
_KEYS: Final[Mapping[str, tuple[str, ...]]] = {
    "customers": ("customer_id",),
    "subscriptions": ("subscription_id",),
    "purchases": ("purchase_id",),
    "customer_attributes": ("customer_id", "name"),
    "products": ("product_id",),
    # one row per store transaction / event id in a pull, under the first customer (sorted) that holds it
    "subscription_transactions": ("transaction_id",),
    "customer_events": ("event_id",),
}

Row = dict[str, Any]
Snapshot = dict[str, list[Row]]


# --- parsing -----------------------------------------------------------------------------------------------


def _text(obj: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None or value == "":
        if required:
            raise BadResponse(f"{where}: {key} is missing")
        return None
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise BadResponse(f"{where}: {key} is not text")
    return str(value)


def _bool(obj: Mapping[str, Any], key: str, where: str) -> bool | None:
    value = obj.get(key)
    if value is None or isinstance(value, bool):
        return value
    raise BadResponse(f"{where}: {key} is not a boolean")


def _int(obj: Mapping[str, Any], key: str, where: str) -> int | None:
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadResponse(f"{where}: {key} is not an integer")
    return value


def _ms(obj: Mapping[str, Any], key: str, where: str) -> datetime | None:
    """A RevenueCat timestamp (milliseconds since the epoch) as an aware UTC datetime (V-03)."""
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BadResponse(f"{where}: {key} is not a millisecond timestamp")
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _decimal(value: object, where: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise BadResponse(f"{where} is not a number")
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{where} is not a number") from None
    if not exact.is_finite():
        raise BadResponse(f"{where} is not a finite number")
    return exact.quantize(_SCALE)


def _usd(obj: Mapping[str, Any], key: str, prefix: str, where: str) -> Row:
    """RevenueCat's own USD amounts of ``obj[key]`` as ``<prefix>_<part>`` plus ``<currency>``."""
    money = obj.get(key)
    currency_col = prefix.replace("_usd", "_currency")
    if money is None:
        return {**{f"{prefix}_{p}": None for p in _USD_PARTS}, currency_col: None}
    if not isinstance(money, Mapping):
        raise BadResponse(f"{where}: {key} is not an object")
    row: Row = {f"{prefix}_{p}": _decimal(money.get(p), f"{where}: {key}.{p}") for p in _USD_PARTS}
    row[currency_col] = _text(money, "currency", f"{where}: {key}")
    return row


def _object(item: object, kind: str, where: str) -> Mapping[str, Any]:
    if not isinstance(item, Mapping):
        raise BadResponse(f"{where}: an item is not an object")
    if item.get("object", kind) != kind:
        raise BadResponse(f"{where}: expected {kind} items, got {str(item.get('object'))[:30]!r}")
    return item


def parse_customer(item: object) -> Row:
    obj = _object(item, "customer", "customer")
    where = "customer"
    return {
        "customer_id": _text(obj, "id", where, required=True),
        "first_seen_at": _ms(obj, "first_seen_at", where),
        "last_seen_at": _ms(obj, "last_seen_at", where),
        "last_seen_app_version": _text(obj, "last_seen_app_version", where),
        "last_seen_country": _text(obj, "last_seen_country", where),
        "last_seen_platform": _text(obj, "last_seen_platform", where),
        "last_seen_platform_version": _text(obj, "last_seen_platform_version", where),
    }


def parse_subscription(item: object, customer_id: str) -> Row:
    obj = _object(item, "subscription", "subscription")
    where = "subscription"
    return {
        "subscription_id": _text(obj, "id", where, required=True),
        # the scanned customer; the object's own customer_id is the same customer (or an alias of it)
        "customer_id": customer_id,
        "original_customer_id": _text(obj, "original_customer_id", where),
        "product_id": _text(obj, "product_id", where),
        "store": _text(obj, "store", where),
        "store_subscription_identifier": _text(obj, "store_subscription_identifier", where),
        "environment": _text(obj, "environment", where),
        "status": _text(obj, "status", where),
        "auto_renewal_status": _text(obj, "auto_renewal_status", where),
        "gives_access": _bool(obj, "gives_access", where),
        "pending_payment": _bool(obj, "pending_payment", where),
        "starts_at": _ms(obj, "starts_at", where),
        "current_period_starts_at": _ms(obj, "current_period_starts_at", where),
        "current_period_ends_at": _ms(obj, "current_period_ends_at", where),
        "ends_at": _ms(obj, "ends_at", where),
        "country": _text(obj, "country", where),
        "ownership": _text(obj, "ownership", where),
        "presented_offering_id": _text(obj, "presented_offering_id", where),
        **_usd(obj, "total_revenue_in_usd", "total_revenue_usd", where),
    }


def parse_purchase(item: object, customer_id: str) -> Row:
    obj = _object(item, "purchase", "purchase")
    where = "purchase"
    return {
        "purchase_id": _text(obj, "id", where, required=True),
        "customer_id": customer_id,
        "original_customer_id": _text(obj, "original_customer_id", where),
        "product_id": _text(obj, "product_id", where),
        "store": _text(obj, "store", where),
        "store_purchase_identifier": _text(obj, "store_purchase_identifier", where),
        "environment": _text(obj, "environment", where),
        "status": _text(obj, "status", where),
        "purchased_at": _ms(obj, "purchased_at", where),
        "quantity": _int(obj, "quantity", where),
        "country": _text(obj, "country", where),
        "ownership": _text(obj, "ownership", where),
        "presented_offering_id": _text(obj, "presented_offering_id", where),
        **_usd(obj, "revenue_in_usd", "revenue_usd", where),
    }


def _money(obj: Mapping[str, Any], key: str, prefix: str, where: str) -> Row:
    """The amounts of ``obj[key]`` as ``<prefix>_<part>`` (gross, commission, tax, proceeds) plus currency."""
    money = obj.get(key)
    if money is None:
        return {**{f"{prefix}_{p}": None for p in _USD_PARTS}, f"{prefix}_currency": None}
    if not isinstance(money, Mapping):
        raise BadResponse(f"{where}: {key} is not an object")
    row: Row = {f"{prefix}_{p}": _decimal(money.get(p), f"{where}: {key}.{p}") for p in _USD_PARTS}
    row[f"{prefix}_currency"] = _text(money, "currency", f"{where}: {key}")
    return row


def parse_subscription_transaction(item: object, subscription: Mapping[str, Any]) -> Row:
    """One renewal of an App Store or Play Store subscription (``GET .../subscriptions/{id}/transactions``,
    P14.11). The id is the store's transaction id; amounts are as reported, the USD ones RevenueCat's own."""
    where = "subscription transaction"
    obj = _object(item, "subscription_transaction", where)
    local = _money(obj, "revenue_in_local_currency", "local", where)
    usd = _money(obj, "revenue_in_usd", "usd", where)
    usd.pop("usd_currency")
    return {
        "subscription_id": subscription["subscription_id"],
        "customer_id": subscription["customer_id"],
        "transaction_id": _text(obj, "id", where, required=True),
        "purchased_at": _ms(obj, "purchased_at", where),
        "expires_at": _ms(obj, "expiration_date", where),
        "effective_expires_at": _ms(obj, "effective_expiration_date", where),
        "product_store_identifier": _text(obj, "product_store_identifier", where),
        **local,
        **usd,
        "product_id": subscription.get("product_id"),
        "store": subscription.get("store"),
        "environment": subscription.get("environment"),
        "country": subscription.get("country"),
    }


def parse_customer_event(item: object, customer_id: str) -> Row:
    """One event of a customer's history (``GET .../customers/{id}/events``, P14.11). The body's key set
    varies by type and is not confirmed by a recorded probe yet, so it is kept whole as JSON text (S-08)."""
    where = "customer event"
    obj = _object(item, "customer.event", where)
    body = obj.get("body")
    if body is not None and not isinstance(body, Mapping):
        raise BadResponse(f"{where}: body is not an object")
    return {
        "event_id": _text(obj, "id", where, required=True),
        "customer_id": customer_id,
        "app_id": _text(obj, "app_id", where),
        "type": _text(obj, "type", where),
        "occurred_at": _ms(obj, "occurred_at", where),
        "created_at": _ms(obj, "created_at", where),
        "body_json": json.dumps(body, sort_keys=True, separators=(",", ":")) if body is not None else None,
    }


def parse_attribute(item: object, customer_id: str) -> Row:
    obj = _object(item, "customer.attribute", "attribute")
    where = "attribute"
    value = obj.get("value")
    if value is not None and not isinstance(value, str):
        raise BadResponse(f"{where}: value is not text")
    return {
        "customer_id": customer_id,
        "name": _text(obj, "name", where, required=True),
        "value": value,
        "updated_at": _ms(obj, "updated_at", where),
    }


def parse_product(item: object, app_types: Mapping[str, str]) -> Row:
    obj = _object(item, "product", "product")
    where = "product"
    subscription = obj.get("subscription")
    if subscription is not None and not isinstance(subscription, Mapping):
        raise BadResponse(f"{where}: subscription is not an object")
    sub: Mapping[str, Any] = subscription or {}
    app_id = _text(obj, "app_id", where)
    return {
        "product_id": _text(obj, "id", where, required=True),
        "store_identifier": _text(obj, "store_identifier", where),
        "type": _text(obj, "type", where),
        "app_id": app_id,
        "app_type": app_types.get(app_id) if app_id else None,
        "display_name": _text(obj, "display_name", where),
        "subscription_duration": _text(sub, "duration", where),
        "trial_duration": _text(sub, "trial_duration", where),
        "grace_period_duration": _text(sub, "grace_period_duration", where),
        "created_at": _ms(obj, "created_at", where),
    }


def to_batch(stream: str, rows: Sequence[Row]) -> pa.RecordBatch:
    """The raw rows of ``stream`` in ``SCHEMAS[stream]``."""
    return pa.RecordBatch.from_pylist(list(rows), schema=SCHEMAS[stream])


def with_read_markers(stream: str, rows: Sequence[Row], read: Collection[str]) -> list[Row]:
    """``rows`` plus one marker row (only ``customer_id`` set) per customer of ``read`` without a row.

    The marker makes a full read of a customer without any item a row of the per-customer scope
    (``replace_scope`` by account x customer), so it still replaces that customer's older rows (P4.21).
    """
    if stream not in PER_CUSTOMER_STREAMS:
        return list(rows)
    have = {str(row["customer_id"]) for row in rows}
    markers = [
        {name: (cid if name == "customer_id" else None) for name in SCHEMAS[stream].names}
        for cid in sorted(set(read) - have)
    ]
    return [*rows, *markers]


def _unique_sorted(stream: str, rows: list[Row]) -> list[Row]:
    """One row per key (the first seen), sorted by key, so equal content gives an equal pull (T-02, V-08)."""
    keys = _KEYS[stream]
    seen: dict[tuple[str, ...], Row] = {}
    for row in rows:
        seen.setdefault(tuple(str(row[k]) for k in keys), row)
    return [seen[k] for k in sorted(seen)]


@dataclass(frozen=True)
class ScanResult:
    """One night's scan of a project: its rows, the customers read in full and the plan it followed."""

    snapshot: Snapshot
    read: frozenset[str]
    """Customers whose subscriptions, purchases and attributes were all read."""
    failed: tuple[str, ...]
    """Selected customers whose read failed: nothing is published for them tonight (V-02)."""
    plan: ScanPlan


@dataclass(frozen=True)
class ExportResult:
    """What one export run wrote: a pull per new file, and the files it read (the caller's cursor)."""

    records: tuple[PullRecord, ...]
    files_read: tuple[str, ...]


@dataclass(frozen=True)
class ChartsResult:
    record: PullRecord
    skipped: tuple[str, ...]
    """Charts the project does not offer (HTTP 404)."""
    layout_changed: tuple[str, ...] = ()
    """Charts whose measure positions name other measures than in the newest earlier pull (P14.12)."""
    segments_skipped: tuple[str, ...] = ()
    """``chart:dimension`` of each offered segmentation RevenueCat refused (HTTP 400; P14.13)."""


# --- connector ---------------------------------------------------------------------------------------------


_DOCS: Final = "https://www.revenuecat.com/docs"
CAPABILITIES: Final[Sequence[Mapping[str, str]]] = (
    {
        "question_type": "subscription_state",
        "status": "available",
        "fed_by": "subscriptions",
        "reason": (
            "core.subscriptions holds every subscription RevenueCat reports per customer (status, store, "
            "product, period, auto-renewal, environment) as of the nightly customers scan: up to about one "
            "day old, and a bounded scan reads known subscribers first and the rest on later nights "
            "(sync_status shows the last scan)."
        ),
        "evidence": f"{_DOCS}/api-v2",
    },
    {
        "question_type": "vendor_charts_revenue_churn_trials",
        "status": "available",
        "reason": (
            "core.vendor_charts holds RevenueCat's own Charts series (revenue, MRR, actives, churn, trials, "
            "conversion) per day as RevenueCat computes them (vendor_computed; MIA computes nothing)."
        ),
        "evidence": f"{_DOCS}/dashboard-and-metrics/charts",
    },
    {
        "question_type": "per_segment_charts",
        "status": "available",
        "reason": (
            "The revenue, actives, MRR, new actives, new trials, new customers, conversion to paying and "
            "churn charts are also pulled per store, country, product and platform segment where RevenueCat "
            "offers them (core.vendor_charts.segment_dimension)."
        ),
        "evidence": f"{_DOCS}/dashboard-and-metrics/charts",
    },
    {
        "question_type": "transaction_level_revenue",
        "status": "available",
        "requires": EXPORT_STREAM,
        "unmet_status": "restricted",
        "reason": (
            "core.transactions holds every transaction of the Scheduled Data Exports bucket, for every "
            "store, with the export's own price, proceeds and tax columns."
        ),
        "evidence": f"{_DOCS}/integrations/scheduled-data-exports",
    },
    {
        "question_type": "transaction_export_details",
        "status": "available",
        "requires": EXPORT_STREAM,
        "reason": (
            "renewal_number, refunded_at, offer and tax columns per transaction come from the Scheduled Data "
            "Exports bucket (core.transactions, observation_source export)."
        ),
        "evidence": f"{_DOCS}/integrations/scheduled-data-exports",
    },
    {
        "question_type": "subscription_lifecycle_events",
        "status": "available",
        "fed_by": "customer_events",
        "reason": (
            "core.revenue_events holds each customer's RevenueCat event history from the nightly REST read "
            "(observation_source rest; RevenueCat's own event type kept in raw_event_type), up to about one "
            "day old; this MIA mounts no RevenueCat webhook route, so no event arrives in real time."
        ),
        "evidence": f"{_DOCS}/api-v2",
    },
)
"""What RevenueCat answers on this install (``meta.capabilities``, P14.14); the transaction entries follow the
connection's export configuration (basis ``configuration``); the subscription and lifecycle entries wait for
a complete pull of the stream that fills their table (``fed_by``, basis ``pull_state``, P15.10)."""


class RevenueCatConnector:
    """The C-01 REST connector: ``scan`` reads a project, ``pull_to_lake`` writes it as seven pulls."""

    id: str = SOURCE
    CAPABILITIES: Sequence[Mapping[str, str]] = CAPABILITIES
    API_VERSION: str = API_VERSION
    RAW_SCHEMAS: Mapping[str, pa.Schema] = RAW_SCHEMAS
    full_snapshot: bool = True
    """``connector:contract`` checks a full-snapshot connector without windows (no date filter)."""
    account_personal_fields: frozenset[str] = frozenset(
        {
            "original_customer_id",
            "store_subscription_identifier",
            "store_purchase_identifier",
            "starting_after",
            # an event body (P14.11) names the customer like a webhook delivery does
            "app_user_id",
            "original_app_user_id",
            "aliases",
            "transferred_from",
            "transferred_to",
        }
    )
    """Keys an account recording pseudonymises besides the recorder's defaults (``customer_id`` among
    them); ``starting_after`` is the list cursor, which names the last customer of a page (P4.14)."""
    personal_paths: tuple[str, ...] = PERSONAL_PATHS
    personal_json = staticmethod(personal_json)

    def __init__(
        self,
        credential: Mapping[str, str] | None = None,
        *,
        transport: Transport | None = None,
        spec_path: Path | None = None,
        now: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream("customers").max_window_days
        self._credential = dict(credential) if credential is not None else None
        self._transport = transport
        self._now = now
        self._monotonic = monotonic
        self._sleep = sleep
        self.last_plan: ScanPlan | None = None
        """The plan of the newest ``pull_to_lake`` (its estimate and mode)."""
        self.restatements: list[Restatement] = []
        """Streams a pull of this connector asks the scheduler to read again in full (P14.12)."""

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake RevenueCat API ``connector:contract`` drives this connector with."""
        from mia.connectors.revenuecat.fake import FakeRevenueCatApi, contract_world

        return FakeRevenueCatApi(contract_world(), host=host, status=status, redirect_host=next_host)

    # --- requests -------------------------------------------------------------------------------------

    def _key(self, credential: Mapping[str, str] | None = None) -> str:
        chosen = credential if credential is not None else self._credential
        if chosen is not None:
            key = str(chosen.get("secret_key") or "").strip()
            if not key:
                raise AuthError("the credential has no secret key")
            return key
        return os.environ.get(SECRET_KEY_ENV, "").strip() or _NO_KEY

    def client(self) -> HttpClient:
        """The connection's client: paced by the declared rate limit on the network (T-03)."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=self.rate_limit)
        return make_client(self.egress_domains, self._transport)

    def charts_client(self) -> HttpClient:
        """The client of the Charts endpoints: 25 requests a minute on the network."""
        if self._transport is None:
            return make_client(self.egress_domains, rate_limit=CHARTS_RATE_LIMIT)
        return make_client(self.egress_domains, self._transport)

    def export_bucket(self, credential: Mapping[str, str] | None = None) -> ExportBucket | None:
        """The export bucket of the credential; None when no export path is configured."""
        chosen = credential if credential is not None else self._credential
        location = BucketLocation.from_credential(chosen) if chosen is not None else None
        return ExportBucket(location, now=self._now) if location is not None else None

    @staticmethod
    @asynccontextmanager
    async def _needs(permission: str) -> AsyncIterator[None]:
        """Re-raise a 403 as ``PermissionMissing`` naming the RevenueCat permission the call needs."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.permission is not None:
                raise
            raise PermissionMissing(f"{exc} (needs {permission})", permission=permission) from None

    @staticmethod
    @asynccontextmanager
    async def _optional_stream() -> AsyncIterator[None]:
        """Mark a 403 of an optional stream (Charts, export bucket): it does not hold the connection."""
        try:
            yield
        except PermissionMissing as exc:
            if exc.optional:
                raise
            raise PermissionMissing(str(exc), permission=exc.permission, optional=True) from None

    async def _pages(
        self,
        client: HttpClient,
        key: str,
        path: str,
        permission: str,
        *,
        limit: int = PAGE_LIMIT,
        pacer: Pacer | None = None,
        query: Mapping[str, str] | None = None,
    ) -> AsyncGenerator[list[object]]:
        """Every page of a v2 list endpoint, following ``next_page`` to the end."""
        url: str | None = f"{BASE_URL}{path}"
        params: Mapping[str, str] | None = {"limit": str(limit), **(query or {})}
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        pace = pacer.wait if pacer is not None else None
        while url is not None:
            async with self._needs(permission):
                # paced per attempt: a retry inside the client is a request too (P4 review r1)
                body = await client.get(url, params=params, headers=headers, pace=pace)
            items = body.get("items")
            if body.get("object") != "list" or not isinstance(items, list):
                raise BadResponse(f"answer from {HOST}{path} is not a list object")
            yield items
            following = body.get("next_page")
            if following is None or following == "":
                url = None
            elif isinstance(following, str):
                url = urljoin(ORIGIN, following)  # a path; an absolute URL is checked against the allowlist
                params = None  # next_page carries the cursor and the limit
            else:
                raise BadResponse(f"answer from {HOST}{path} has a malformed next_page")

    async def _all(
        self,
        client: HttpClient,
        key: str,
        path: str,
        permission: str,
        pacer: Pacer | None = None,
        query: Mapping[str, str] | None = None,
    ) -> list[object]:
        found: list[object] = []
        async for page in self._pages(client, key, path, permission, pacer=pacer, query=query):
            found += page
        return found

    async def projects(self, client: HttpClient, key: str) -> list[tuple[str, str]]:
        """``(project_id, name)`` of every project the key reaches."""
        out = []
        for item in await self._all(client, key, "/projects", PERMISSION_PROJECTS):
            obj = _object(item, "project", "project")
            project_id = str(_text(obj, "id", "project", required=True))
            out.append((project_id, _text(obj, "name", "project") or project_id))
        return sorted(out)

    def pacer(self, client: HttpClient) -> Pacer:
        """The scan's pacer at the client's rate (a fake transport's unpaced client is not paced)."""
        kwargs: dict[str, Any] = {}
        if self._monotonic is not None:
            kwargs["clock"] = self._monotonic
        if self._sleep is not None:
            kwargs["sleep"] = self._sleep
        return Pacer(client.bucket.policy.requests_per_second, **kwargs)

    def _today(self) -> date:
        return (datetime.now(UTC) if self._now is None else self._now()).date()

    async def scan(self, client: HttpClient, project_id: str, key: str | None = None) -> Snapshot:
        """The state of one project without history: every stream's rows, deduplicated and sorted."""
        return (await self.scan_project(client, project_id, key)).snapshot

    async def scan_project(
        self,
        client: HttpClient,
        project_id: str,
        key: str | None = None,
        *,
        history: Callable[[], Mapping[str, CustomerRead]] | None = None,
    ) -> ScanResult:
        """Read the customer list, plan the night (``budget.plan_scan``), then the selected customers.

        ``history()`` gives the App Store and Play Store subscriptions of the last reads, whose transactions
        calls the plan counts (P14.11). Within the budget every customer is read; a bounded scan reads
        ``select_customers`` over the history. Per-customer reads keep ``IN_FLIGHT`` requests open at the
        pace.
        """
        key = key or self._key()
        pacer = self.pacer(client)
        p = f"/projects/{quote(project_id, safe='')}"
        listed: dict[str, Row] = {}
        async for page in self._pages(client, key, f"{p}/customers", PERMISSION_CUSTOMERS, pacer=pacer):
            for item in page:
                customer = parse_customer(item)
                listed.setdefault(str(customer["customer_id"]), customer)
        customers = [listed[cid] for cid in sorted(listed)]
        rps = self.rate_limit.requests_per_second
        known: Mapping[str, CustomerRead] = history() if history is not None else {}
        # the transactions calls of the App Store and Play Store subscriptions the last reads found (P14.11)
        store_subscriptions = sum(read.store_subscriptions for read in known.values())
        plan = plan_scan(len(customers), rps)
        if store_subscriptions:
            plan = plan_scan(len(customers), rps, store_subscriptions=store_subscriptions)
        if plan.bounded:
            days = plan.refresh_days or REREAD_DAYS  # no bound: the limit is 0, nothing is selected
            selected = select_customers(customers, known, self._today(), plan.read_limit, days=days)
            plan = replace(plan, subscribers=sum(1 for read in known.values() if read.has_items))
            if plan.subscribers_over_limit:
                log.warning("%s", subscribers_warning(plan.subscribers, plan.read_limit))
        else:
            selected = [str(c["customer_id"]) for c in customers]

        app_types: dict[str, str] = {}
        for item in await self._all(client, key, f"{p}/apps", PERMISSION_APPS, pacer):
            app = _object(item, "app", "app")
            app_id, app_type = _text(app, "id", "app", required=True), _text(app, "type", "app")
            if app_id is not None and app_type is not None:
                app_types[app_id] = app_type
        products = [
            parse_product(item, app_types)
            for item in await self._all(client, key, f"{p}/products", PERMISSION_PRODUCTS, pacer)
        ]

        details, failed = await self._read_customers(client, key, p, selected, pacer)
        snapshot: Snapshot = {stream: [] for stream in STREAMS}
        snapshot["customers"] = [{**c, "details_read": str(c["customer_id"]) in details} for c in customers]
        snapshot["products"] = products
        for cid in sorted(details):
            for stream in PER_CUSTOMER_STREAMS:
                snapshot[stream] += details[cid][stream]
        return ScanResult(
            snapshot={stream: _unique_sorted(stream, rows) for stream, rows in snapshot.items()},
            read=frozenset(details),
            failed=tuple(sorted(failed)),
            plan=plan,
        )

    async def _read_customers(
        self, client: HttpClient, key: str, p: str, selected: Sequence[str], pacer: Pacer
    ) -> tuple[dict[str, Snapshot], list[str]]:
        """The subscriptions, purchases, attributes and events of every selected customer and the transactions
        of each of its App Store or Play Store subscriptions (P14.11), ``IN_FLIGHT`` customers at a time.

        A customer whose read is refused (4xx other than 401/403/429) or keeps failing (5xx, timeouts) is
        left out (V-02: nothing published for it); a missing permission or credential stops the scan, and so
        does a night where every read failed.
        """
        queue = iter(selected)
        details: dict[str, Snapshot] = {}
        failed: list[str] = []
        last_error: list[Exception] = []

        async def worker() -> None:
            for cid in queue:
                c = f"{p}/customers/{quote(cid, safe='')}"
                try:
                    subs = await self._all(client, key, f"{c}/subscriptions", PERMISSION_SUBSCRIPTIONS, pacer)
                    buys = await self._all(client, key, f"{c}/purchases", PERMISSION_PURCHASES, pacer)
                    attrs = await self._all(client, key, f"{c}/attributes", PERMISSION_CUSTOMERS, pacer)
                    events = await self._all(client, key, f"{c}/events", PERMISSION_CUSTOMERS, pacer)
                    subscriptions = [parse_subscription(item, cid) for item in subs]
                    renewals: list[Row] = []
                    for sub in subscriptions:
                        if sub["store"] not in TRANSACTION_STORES:
                            continue  # no transactions endpoint for this store: total_revenue_in_usd holds it
                        s = f"{p}/subscriptions/{quote(str(sub['subscription_id']), safe='')}/transactions"
                        renewals += [
                            parse_subscription_transaction(item, sub)
                            for item in await self._all(
                                client, key, s, PERMISSION_SUBSCRIPTIONS, pacer, {"sort": "purchased_at"}
                            )
                        ]
                except PermissionMissing:
                    raise
                except (RequestRejected, TransientError) as exc:
                    failed.append(cid)
                    last_error[:] = [exc]
                    continue
                details[cid] = {
                    "subscriptions": subscriptions,
                    "purchases": [parse_purchase(item, cid) for item in buys],
                    "customer_attributes": [parse_attribute(item, cid) for item in attrs],
                    "subscription_transactions": renewals,
                    "customer_events": [parse_customer_event(item, cid) for item in events],
                }

        tasks = [asyncio.ensure_future(worker()) for _ in range(min(IN_FLIGHT, len(selected)))]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        if failed and not details and last_error:
            raise last_error[0]
        return details, failed

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, stream:project:key)`` of every row of every project the key reaches.

        A full scan has no window: ``start``/``end`` are ignored (``connector:contract``, ``mia dev record``).
        """
        key = self._key()
        rows: list[tuple[str, str]] = []
        for project_id, _name in await self.projects(client, key):
            snapshot = await self.scan(client, project_id, key)
            for stream in STREAMS:
                for row in snapshot[stream]:
                    ident = "/".join(str(row[k]) for k in _KEYS[stream])
                    rows.append(("", f"{stream}:{project_id}:{ident}"))
        return rows

    async def live_probe(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """A bounded read of every stream for ``mia dev live-check`` (R-01): never the full customer scan.

        Per project: the first page of customers, apps and products (``PROBE_LIMIT`` items each) and the
        first page of the first customer's subscriptions, purchases, attributes and events, and of the
        transactions of its first App Store or Play Store subscription. Every item is parsed, so
        a changed answer shape fails here as it would fail the scan. ``start``/``end`` are ignored.
        """
        key = self._key()
        rows: list[tuple[str, str]] = []
        for project_id, _name in await self.projects(client, key):
            p = f"/projects/{quote(project_id, safe='')}"
            customers = [
                parse_customer(item)
                for item in await self._first_page(
                    client, key, f"{p}/customers", PERMISSION_CUSTOMERS, limit=PROBE_LIMIT
                )
            ]
            found: Snapshot = {stream: [] for stream in STREAMS}
            found["customers"] = customers
            if customers:
                cid = str(customers[0]["customer_id"])
                c = f"{p}/customers/{quote(cid, safe='')}"
                for stream, path, permission, parse in (
                    ("subscriptions", "/subscriptions", PERMISSION_SUBSCRIPTIONS, parse_subscription),
                    ("purchases", "/purchases", PERMISSION_PURCHASES, parse_purchase),
                    ("customer_attributes", "/attributes", PERMISSION_CUSTOMERS, parse_attribute),
                ):
                    page = await self._first_page(client, key, f"{c}{path}", permission, limit=PROBE_LIMIT)
                    found[stream] = [parse(item, cid) for item in page]
                page = await self._first_page(
                    client, key, f"{c}/events", PERMISSION_CUSTOMERS, limit=PROBE_LIMIT
                )
                found["customer_events"] = [parse_customer_event(item, cid) for item in page]
                for sub in found["subscriptions"]:
                    if sub["store"] in TRANSACTION_STORES:
                        s = f"{p}/subscriptions/{quote(str(sub['subscription_id']), safe='')}/transactions"
                        page = await self._first_page(
                            client, key, s, PERMISSION_SUBSCRIPTIONS, limit=PROBE_LIMIT
                        )
                        found["subscription_transactions"] = [
                            parse_subscription_transaction(item, sub) for item in page
                        ]
                        break
            app_types: dict[str, str] = {}
            for item in await self._first_page(client, key, f"{p}/apps", PERMISSION_APPS, limit=PROBE_LIMIT):
                app = _object(item, "app", "app")
                app_id, app_type = _text(app, "id", "app", required=True), _text(app, "type", "app")
                if app_id is not None and app_type is not None:
                    app_types[app_id] = app_type
            products = await self._first_page(
                client, key, f"{p}/products", PERMISSION_PRODUCTS, limit=PROBE_LIMIT
            )
            found["products"] = [parse_product(item, app_types) for item in products]
            for stream in STREAMS:
                for row in found[stream]:
                    ident = "/".join(str(row[k]) for k in _KEYS[stream])
                    rows.append(("", f"{stream}:{project_id}:{ident}"))
        return rows

    async def pull_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        project_id: str,
        *,
        history: Mapping[str, CustomerRead] | None = None,
    ) -> list[PullRecord]:
        """Scan ``project_id`` and write one pull per stream (V-02, V-08), in ``STREAMS`` order.

        Nothing is written unless the list, apps and products were read; the per-customer streams hold the
        customers read in full (with marker rows) and are written before ``customers``, whose
        ``details_read`` is the next night's history (``history`` overrides the lake's, for tests). Only the
        writer process calls this (T-01).
        """

        def known() -> Mapping[str, CustomerRead]:
            return history if history is not None else read_history(writer.lake, SOURCE, project_id)

        result = await self.scan_project(client, project_id, history=known)
        self.last_plan = result.plan
        written: dict[str, PullRecord] = {}
        for stream in (*PER_CUSTOMER_STREAMS, "products", "customers"):
            meta = PullMeta(source=SOURCE, stream=stream, account_id=project_id, api_version=API_VERSION)
            rows = with_read_markers(stream, result.snapshot[stream], result.read)
            written[stream] = writer.write_pull(
                meta, SCHEMAS[stream], [to_batch(stream, rows)] if rows else []
            )
        return [written[stream] for stream in STREAMS]

    # --- export path (P4.04) ---------------------------------------------------------------------------

    async def pull_export_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        project_id: str,
        already_read: Collection[str] = (),
    ) -> ExportResult:
        """Read every export file not in ``already_read`` (``ExportObject.file_id``), one pull per file.

        A file is written only after it was downloaded and parsed in full (V-02); a file whose content an
        earlier pull holds writes no new file (V-08). Only the writer process calls this (T-01).
        """
        bucket = self.export_bucket()
        if bucket is None:
            raise AuthError("the credential configures no export bucket")
        async with self._optional_stream(), self._needs(PERMISSION_EXPORT):
            listing = await bucket.list_exports(client)
        records: list[PullRecord] = []
        read: list[str] = []
        for obj in listing:
            if obj.file_id in already_read:
                continue
            async with self._optional_stream(), self._needs(PERMISSION_EXPORT):
                data = await bucket.download(client, obj)
            rows = read_export_file(obj.key, data)
            meta = PullMeta(
                source=SOURCE, stream=EXPORT_STREAM, account_id=project_id, api_version=API_VERSION
            )
            batches = [pa.RecordBatch.from_pylist(rows, schema=TRANSACTIONS_SCHEMA)] if rows else []
            records.append(writer.write_pull(meta, TRANSACTIONS_SCHEMA, batches))
            read.append(obj.file_id)
        return ExportResult(tuple(records), tuple(read))

    def webhook_inbox(self, project_id: str) -> WebhookInbox:
        """The inbox of this connection's webhook deliveries for ``project_id`` (optional path)."""
        secret = str((self._credential or {}).get("webhook_authorization") or "")
        return WebhookInbox(project_id, secret)

    # --- charts (P4.04, optional) ----------------------------------------------------------------------

    async def chart(
        self,
        client: HttpClient,
        project_id: str,
        name: str,
        start: date,
        end: date,
        key: str | None = None,
        segment: str | None = None,
    ) -> list[Row]:
        """The daily values of one chart for ``start``..``end``; with ``segment`` the chart split by that
        segment id (P14.13), all segments (no ``limit_num_segments``, so RevenueCat folds nothing)."""
        key = key or self._key()
        path = f"/projects/{quote(project_id, safe='')}/charts/{quote(name, safe='')}"
        params = {"resolution": "day", "start_date": start.isoformat(), "end_date": end.isoformat()}
        if segment is not None:
            params["segment"] = segment
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        async with self._needs(PERMISSION_CHARTS):
            body = await client.get(f"{BASE_URL}{path}", params=params, headers=headers)
        return parse_chart(name, body, start, end, segment)

    async def chart_segments(self, client: HttpClient, project_id: str, name: str, key: str) -> list[str]:
        """The segment ids ``/charts/{name}/options`` offers for the chart (P14.13)."""
        path = f"/projects/{quote(project_id, safe='')}/charts/{quote(name, safe='')}/options"
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        async with self._needs(PERMISSION_CHARTS):
            body = await client.get(f"{BASE_URL}{path}", headers=headers)
        return parse_chart_options(name, body)

    async def pull_charts_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        project_id: str,
        start: date,
        end: date,
        charts: Sequence[str] = CHARTS,
    ) -> ChartsResult:
        """Every chart's values of the window as one ``charts`` pull, written only when all were read.

        P14.12: RevenueCat's measures have no id, only a display name, and their order in the answer changes
        (2026-10-28 churn split). The pull compares each chart's layout with the newest earlier pull holding
        that chart; ``layout_changed`` names the charts whose positions now name other measures.

        P14.13: a chart of ``SEGMENTED_CHARTS`` is read again once per ``SEGMENT_DIMENSIONS`` id its
        ``/options`` offers; a segmentation RevenueCat refuses (400) is skipped and named in
        ``segments_skipped``, never failing the pull. Every segmentation lands in the same pull, so
        ``replace_scope [account, source_date]`` holds. The scheduled pull (``pull_stream_to_lake``) then
        logs the refused segmentations by name and ends normally (review r1)."""
        key = self._key()
        rows: list[Row] = []
        skipped: list[str] = []
        segments_skipped: list[str] = []
        for name in charts:
            try:
                async with self._optional_stream():
                    rows += await self.chart(client, project_id, name, start, end, key)
            except RequestRejected as exc:
                if exc.status != 404:
                    raise
                skipped.append(name)
                continue
            if name not in SEGMENTED_CHARTS:
                continue
            try:
                async with self._optional_stream():
                    offered = await self.chart_segments(client, project_id, name, key)
            except RequestRejected as exc:
                if exc.status not in (400, 404):
                    raise
                segments_skipped.append(f"{name}:options")
                continue
            for dimension in (d for d in SEGMENT_DIMENSIONS if d in offered):
                try:
                    async with self._optional_stream():
                        rows += await self.chart(client, project_id, name, start, end, key, dimension)
                except RequestRejected as exc:
                    if exc.status not in (400, 404):
                        raise
                    segments_skipped.append(f"{name}:{dimension}")
        meta = PullMeta(
            source=SOURCE,
            stream=CHARTS_STREAM,
            account_id=project_id,
            window_start=start,
            window_end=end,
            api_version=API_VERSION,
        )
        ordered = sort_rows(rows)
        before = stored_layout(writer.lake, SOURCE, CHARTS_STREAM, project_id)
        changed = tuple(layout_changes(before, measure_layout(ordered)))
        batches = [pa.RecordBatch.from_pylist(ordered, schema=CHARTS_SCHEMA)] if ordered else []
        record = writer.write_pull(meta, CHARTS_SCHEMA, batches)
        return ChartsResult(record, tuple(skipped), changed, tuple(segments_skipped))

    # --- offerings (P7.13) -----------------------------------------------------------------------------

    async def offerings(self, client: HttpClient, project_id: str, key: str | None = None) -> list[Row]:
        """Every offering, package and product of the project, one row each, sorted and deduplicated."""
        key = key or self._key()
        p = f"/projects/{quote(project_id, safe='')}"
        rows: list[Row] = []
        for item in await self._all(client, key, f"{p}/offerings", PERMISSION_OFFERINGS):
            offering = parse_offering(item)
            o = f"{p}/offerings/{quote(str(offering['offering_id']), safe='')}/packages"
            packages = [parse_package(pkg) for pkg in await self._all(client, key, o, PERMISSION_PACKAGES)]
            if not packages:
                rows.append(offering)
            for package in packages:
                path = f"{p}/packages/{quote(str(package['package_id']), safe='')}/products"
                products = [
                    attached_product_id(prod)
                    for prod in await self._all(client, key, path, PERMISSION_PACKAGES)
                ]
                attached: list[str | None] = [*products] if products else [None]
                rows.extend({**offering, **package, "product_id": product_id} for product_id in attached)
        unique: dict[tuple[str, str, str], Row] = {}
        for row in rows:
            unique.setdefault(offering_key(row), row)
        return [unique[k] for k in sorted(unique)]

    async def pull_offerings_to_lake(
        self, client: HttpClient, writer: LakeWriter, project_id: str
    ) -> PullRecord:
        """The project's offerings as one full-snapshot pull, written only after the last page (V-02); an
        unchanged snapshot writes nothing (V-08). A 403 is an optional ``PermissionMissing`` naming the
        permission and writes nothing. Only the writer process calls this (T-01)."""
        async with self._optional_stream():
            rows = await self.offerings(client, project_id)
        meta = PullMeta(
            source=SOURCE, stream=OFFERINGS_STREAM, account_id=project_id, api_version=API_VERSION
        )
        batches = [pa.RecordBatch.from_pylist(rows, schema=OFFERINGS_SCHEMA)] if rows else []
        return writer.write_pull(meta, OFFERINGS_SCHEMA, batches)

    # --- the app's scheduler (P11.14) --------------------------------------------------------------------

    written_by: Mapping[str, str] = MappingProxyType(dict.fromkeys(STREAMS[1:], STREAMS[0]))
    """Streams another stream's job writes (P15.09): the ``customers`` scan writes the six scan sub-streams,
    so their pulls follow that job's runs, not their own (``sync_status`` ``written_by``)."""
    gap_streams: frozenset[str] = frozenset({CHARTS_STREAM})
    """The day stream the daily gap scan checks: a ``charts`` pull covers exactly the days of its window."""
    bound_selector: str = PROJECT_SELECTOR
    """Every pull reads the connection's bound RevenueCat projects: history is backfilled per project."""

    def plannable(self, stream: str, connection: ConnectionFacts) -> str | None:
        """Why ``stream`` is not scheduled for ``connection`` (P11.52), or ``None`` when it is.

        The six scan sub-streams are written by the ``customers`` scan and pull nothing themselves;
        ``webhook_events`` arrive only by webhook and this MIA mounts no webhook route; ``transactions``
        read only the export bucket, so a credential without an export provider pulls nothing. Only the
        filled credential field names are read (U-08); while they are unknown ``transactions`` is planned.
        """
        if stream in STREAMS[1:]:
            return "written by the nightly customers scan"
        if stream == WEBHOOK_STREAM:
            if connection.has("webhook_authorization") is False:
                return "no webhook authorization value is saved and webhook events are never pulled"
            return "webhook events arrive only by webhook and this MIA has no RevenueCat webhook route"
        if stream == EXPORT_STREAM and connection.has("export_provider") is False:
            return NO_EXPORT_REASON
        return None

    def lake_accounts(self, scope: PullScope) -> tuple[str, ...]:
        """The lake accounts this connection's pulls write: its bound RevenueCat projects."""
        return scope.bound(PROJECT_SELECTOR)

    async def pull_stream_to_lake(
        self,
        client: HttpClient,
        writer: LakeWriter,
        stream: str,
        start: date,
        end: date,
        *,
        scope: PullScope | None = None,
    ) -> list[PullRecord]:
        """The scheduler's pull of one declared stream for every bound RevenueCat project (``rc_project``).

        ``customers`` runs the nightly scan, which writes all seven scan streams at once; the other six scan
        streams are written by it and pull nothing themselves (one scan a night, not five).
        ``transactions`` reads the export bucket when the credential configures one (else nothing: the
        nightly scan stands in); ``webhook_events`` arrive by webhook and are never pulled; ``charts`` reads
        its window under the Charts rate limit; ``offerings`` takes the daily snapshot. Only the writer
        process calls this (T-01).
        """
        if stream not in {s.name for s in self.spec.streams}:
            raise KeyError(f"{SOURCE} has no stream {stream!r}")
        if stream in STREAMS[1:] or stream == WEBHOOK_STREAM:
            return []
        if stream == EXPORT_STREAM and self.export_bucket() is None:
            return []
        projects = (scope or PullScope()).require(PROJECT_SELECTOR, "RevenueCat project")
        records: list[PullRecord] = []
        refused: list[str] = []
        for project_id in projects:
            if stream == "customers":
                records += await self.pull_to_lake(client, writer, project_id)
            elif stream == EXPORT_STREAM:
                records += (await self.pull_export_to_lake(client, writer, project_id)).records
            elif stream == CHARTS_STREAM:
                charts = await self.pull_charts_to_lake(self.charts_client(), writer, project_id, start, end)
                records.append(charts.record)
                if charts.skipped:
                    log.info(
                        "RevenueCat project %s: chart(s) not found (404), left out: %s",
                        project_id, ", ".join(charts.skipped),
                    )  # fmt: skip
                refused += [f"{project_id} {name}" for name in charts.segments_skipped]
                if charts.layout_changed:
                    # P14.12: older days keep the old positions; every stored day is read again
                    names = ", ".join(charts.layout_changed)
                    log.warning("RevenueCat project %s: the measure layout of %s changed", project_id, names)
                    self.restatements.append(
                        Restatement(CHARTS_STREAM, f"RevenueCat changed the measures of chart {names}")
                    )
            else:
                records.append(await self.pull_offerings_to_lake(client, writer, project_id))
        if refused:
            # review r1 (orchestrator decision): a refusal is permanent, so it never stops the job (a stop
            # held the stream on every run and left the charts stale). Every chart total and read
            # segmentation is written; the refused ones are named in a structured warning (ids and chart
            # names only, S-01) and the catalog says a refused segmentation has no row (no data, not zero).
            log.warning(
                "RevenueCat refused %d chart segmentation(s), left out: %s",
                len(refused), ", ".join(refused),
                extra={"stream": CHARTS_STREAM, "refused_segmentations": tuple(refused)},
            )  # fmt: skip
        return records

    # --- source card ----------------------------------------------------------------------------------

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]:
        """Every RevenueCat project the key reaches, as an ``rc_project`` binding."""
        key = self._key(credential)
        return [
            DiscoveredPart(selector_type="rc_project", selector_value=pid, label=name)
            for pid, name in await self.projects(self.client(), key)
        ]

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
        """One small call per read permission the scan needs; a 403 names the missing permission."""
        key = self._key(credential)
        client = self.client()
        projects = await self.projects(client, key)
        if not projects:
            raise PermissionMissing("the key reaches no RevenueCat project", permission=PERMISSION_PROJECTS)
        customers_seen = False
        sizes: list[str] = []
        for project_id, name in projects:
            p = f"/projects/{quote(project_id, safe='')}"
            for path, permission in (("/apps", PERMISSION_APPS), ("/products", PERMISSION_PRODUCTS)):
                await self._first_page(client, key, f"{p}{path}", permission)
            first, size = await self._size_probe(client, key, p)
            sizes.append(f"{name}: {size}")
            if first:
                cid = str(parse_customer(first[0])["customer_id"])
                c = f"{p}/customers/{quote(cid, safe='')}"
                for path, permission in (
                    ("/subscriptions", PERMISSION_SUBSCRIPTIONS),
                    ("/purchases", PERMISSION_PURCHASES),
                    ("/attributes", PERMISSION_CUSTOMERS),
                ):
                    await self._first_page(client, key, f"{c}{path}", permission)
                customers_seen = True
        extras = await self._test_optional(credential, client, key, projects[0][0])
        names = ", ".join(name for _pid, name in projects)
        checked = (
            "customers, subscriptions, purchases, attributes, apps and products"
            if customers_seen
            else "customers, apps and products (subscriptions and purchases are checked once a customer "
            "exists)"
        )
        return ConnectionCheck(
            message=f"{len(projects)} RevenueCat project(s): {names}. Read access confirmed for {checked}."
            + " Nightly scan: "
            + " ".join(sizes)
            + extras
        )

    async def _size_probe(self, client: HttpClient, key: str, p: str) -> tuple[list[object], str]:
        """The first customers and the scan estimate the source card shows (P4.21).

        Reads at most ``SIZE_PROBE_PAGES`` list pages: a smaller project gets its exact estimate, a larger
        one the lower bound and the bounded-scan advice (the export and webhook paths).
        """
        rps = self.rate_limit.requests_per_second
        first: list[object] = []
        count = 0
        pages = self._pages(client, key, f"{p}/customers", PERMISSION_CUSTOMERS)
        complete = True
        try:
            n = 0
            async for page in pages:
                first = first or page
                count += len(page)
                n += 1
                if n == SIZE_PROBE_PAGES:
                    complete = len(page) < PAGE_LIMIT  # a full last page: the list may go on
                    break
        finally:
            await pages.aclose()
        if complete:
            return first, plan_scan(count, rps).card_text(rps)
        lower = duration_text(estimate_seconds(count, rps)).removeprefix("about ")
        days = plan_scan(count, rps).refresh_days or REREAD_DAYS  # the probe stops far below a 0 limit
        return first, (
            f"at least {count:,} customers: a full nightly scan takes over {lower} at "
            f"RevenueCat's rate limit (about 1 hour per 10,000 customers). "
            f"{bounded_advice(rps, days, at_least=True)}"
        )

    async def _test_optional(
        self, credential: Mapping[str, str], client: HttpClient, key: str, project_id: str
    ) -> str:
        """The export bucket (when configured: a missing right fails the test), Charts and offerings
        (optional)."""
        notes = ""
        bucket = self.export_bucket(credential)
        if bucket is not None:
            async with self._needs(PERMISSION_EXPORT):
                files = await bucket.list_exports(client, limit=100)  # one listing page
            notes += f" Export bucket {bucket.location.bucket} ({bucket.location.provider}) is readable" + (
                " and holds export files." if files else "; no export file has arrived yet."
            )
        today = datetime.now(UTC).date() if self._now is None else self._now().date()
        try:
            await self.chart(self.charts_client(), project_id, "revenue", today, today, key)
        except PermissionMissing:
            notes += f" Charts are not readable (optional; needs {PERMISSION_CHARTS})."
        except RequestRejected:
            notes += " Charts are not offered for this project (optional)."
        else:
            notes += " Charts are readable."
        p = f"/projects/{quote(project_id, safe='')}"
        try:
            first = await self._first_page(client, key, f"{p}/offerings", PERMISSION_OFFERINGS)
            if first:
                oid = quote(str(parse_offering(first[0])["offering_id"]), safe="")
                await self._first_page(client, key, f"{p}/offerings/{oid}/packages", PERMISSION_PACKAGES)
        except PermissionMissing as exc:
            notes += f" Offerings are not readable (optional; needs {exc.permission})."
        else:
            notes += " Offerings are readable."
        return notes

    async def _first_page(
        self, client: HttpClient, key: str, path: str, permission: str, *, limit: int = 1
    ) -> list[object]:
        pages = self._pages(client, key, path, permission, limit=limit)
        try:
            return await anext(pages, [])
        finally:
            await pages.aclose()
