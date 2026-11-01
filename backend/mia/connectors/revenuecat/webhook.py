# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat webhooks (optional): lifecycle events → ``raw.revenuecat__webhook_events``.

Only useful when MIA has a public URL. RevenueCat posts one JSON event per request
(``{"api_version": "1.0", "event": {...}}``), at least once and up to five attempts, with the
``Authorization`` header value the user set in the RevenueCat dashboard. ``WebhookInbox.accept`` checks
that value in constant time and parses the event; ``flush`` writes the accepted events as one ``append``
pull of the project. Duplicates are kept in raw (V-01) and removed by the models: ``core.revenue_events``
keeps one row per event id and drops a purchase or refund event the export already reports.

The inbox only receives: it makes no outbound call. Only the writer process flushes (T-01).
"""

import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import AuthError, BadResponse
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

WEBHOOK_API_VERSION: Final = "1.0"
"""The ``api_version`` of RevenueCat's webhook body (T-08)."""
SOURCE: Final = "revenuecat"
STREAM: Final = "webhook_events"
SOURCE_TZ: Final = "UTC"
MAX_BODY_BYTES: Final = 256 * 1024
TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)
_SCALE: Final = Decimal("0.000000001")

_WEBHOOK_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("event_id", pa.string(), nullable=False),
    pa.field("event_type", pa.string(), nullable=False),
    pa.field("occurred_at", TS, nullable=False),
    pa.field("app_user_id", pa.string()),
    pa.field("original_app_user_id", pa.string()),
    pa.field("aliases", pa.list_(pa.string())),
    pa.field("transferred_from", pa.list_(pa.string())),
    pa.field("transferred_to", pa.list_(pa.string())),
    pa.field("rc_app_id", pa.string()),
    pa.field("product_id", pa.string()),
    pa.field("new_product_id", pa.string()),
    pa.field("store", pa.string()),
    pa.field("environment", pa.string()),
    pa.field("period_type", pa.string()),
    pa.field("purchased_at", TS),
    pa.field("expiration_at", TS),
    pa.field("transaction_id", pa.string()),
    pa.field("original_transaction_id", pa.string()),
    pa.field("is_trial_conversion", pa.bool_()),
    pa.field("renewal_number", pa.int64()),
    pa.field("cancel_reason", pa.string()),
    pa.field("expiration_reason", pa.string()),
    pa.field("country", pa.string()),
    pa.field("currency", pa.string()),
    pa.field("price_in_purchased_currency", MONEY),
    pa.field("price_usd", MONEY),
    pa.field("takehome_percentage", MONEY),
    pa.field("tax_percentage", MONEY),
    pa.field("commission_percentage", MONEY),
]
WEBHOOK_SCHEMA: Final = pa.schema(_WEBHOOK_SCHEMA_FIELDS)
"""The raw ``webhook_events`` pull (the lake adds the provenance columns, V-02)."""

Row = dict[str, Any]


def _text(event: Mapping[str, Any], key: str) -> str | None:
    value = event.get(key)
    if value is None or value == "" or isinstance(value, bool):
        return None
    if not isinstance(value, str | int | float):
        raise BadResponse(f"webhook event: {key} is not text")
    return str(value)


def _ids(event: Mapping[str, Any], key: str) -> list[str] | None:
    """A list of app user ids (``aliases``, ``transferred_from``, ``transferred_to``) as reported."""
    value = event.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise BadResponse(f"webhook event: {key} is not a list of app user ids")
    return [v for v in value if v]


def _ms(event: Mapping[str, Any], key: str) -> datetime | None:
    value = event.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BadResponse(f"webhook event: {key} is not a millisecond timestamp")
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _number(event: Mapping[str, Any], key: str) -> Decimal | None:
    value = event.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise BadResponse(f"webhook event: {key} is not a number")
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"webhook event: {key} is not a number") from None
    if not exact.is_finite():
        raise BadResponse(f"webhook event: {key} is not a finite number")
    return exact.quantize(_SCALE)


def parse_event(body: bytes) -> Row:
    """One webhook delivery as a raw row."""
    if len(body) > MAX_BODY_BYTES:
        raise BadResponse("webhook body too large")
    try:
        decoded = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadResponse("webhook body is not JSON") from exc
    event = decoded.get("event") if isinstance(decoded, Mapping) else None
    if not isinstance(event, Mapping):
        raise BadResponse("webhook body has no event object")
    event_id, event_type = _text(event, "id"), _text(event, "type")
    occurred = _ms(event, "event_timestamp_ms")
    if event_id is None or event_type is None or occurred is None:
        raise BadResponse("webhook event lacks id, type or event_timestamp_ms")
    flag = event.get("is_trial_conversion")
    if flag is not None and not isinstance(flag, bool):
        raise BadResponse("webhook event: is_trial_conversion is not a boolean")
    renewal = event.get("renewal_number")
    if renewal is not None and (isinstance(renewal, bool) or not isinstance(renewal, int)):
        raise BadResponse("webhook event: renewal_number is not an integer")
    return {
        "source_date": occurred.date(),
        "source_tz": SOURCE_TZ,
        "event_id": event_id,
        "event_type": event_type,
        "occurred_at": occurred,
        "app_user_id": _text(event, "app_user_id"),
        "original_app_user_id": _text(event, "original_app_user_id"),
        "aliases": _ids(event, "aliases"),
        "transferred_from": _ids(event, "transferred_from"),
        "transferred_to": _ids(event, "transferred_to"),
        "rc_app_id": _text(event, "app_id"),
        "product_id": _text(event, "product_id"),
        "new_product_id": _text(event, "new_product_id"),
        "store": _text(event, "store"),
        "environment": _text(event, "environment"),
        "period_type": _text(event, "period_type"),
        "purchased_at": _ms(event, "purchased_at_ms"),
        "expiration_at": _ms(event, "expiration_at_ms"),
        "transaction_id": _text(event, "transaction_id"),
        "original_transaction_id": _text(event, "original_transaction_id"),
        "is_trial_conversion": flag,
        "renewal_number": renewal,
        "cancel_reason": _text(event, "cancel_reason"),
        "expiration_reason": _text(event, "expiration_reason"),
        "country": _text(event, "country_code"),
        "currency": _text(event, "currency"),
        "price_in_purchased_currency": _number(event, "price_in_purchased_currency"),
        "price_usd": _number(event, "price"),
        "takehome_percentage": _number(event, "takehome_percentage"),
        "tax_percentage": _number(event, "tax_percentage"),
        "commission_percentage": _number(event, "commission_percentage"),
    }


def authorized(header: str | None, secret: str) -> bool:
    """Whether ``header`` is the Authorization value set in RevenueCat (also as ``Bearer <value>``)."""
    if not secret or not header:
        return False
    given = header.strip().encode()
    expected = secret.strip().encode()
    return hmac.compare_digest(given, expected) or hmac.compare_digest(given, b"Bearer " + expected)


class WebhookInbox:
    """The accepted events of one project, held until the writer flushes them as one pull."""

    def __init__(self, project_id: str, secret: str) -> None:
        if not secret.strip():
            raise AuthError("the webhook needs the authorization value set in RevenueCat")
        self.project_id = project_id
        self._secret = secret
        self._rows: list[Row] = []

    def accept(self, body: bytes, authorization: str | None) -> Row:
        """Check the delivery's authorization and keep its event; ``AuthError`` for a wrong value."""
        if not authorized(authorization, self._secret):
            raise AuthError("webhook delivery with a wrong authorization value")
        row = parse_event(body)
        self._rows.append(row)
        return row

    def __len__(self) -> int:
        return len(self._rows)

    def flush(self, writer: LakeWriter) -> PullRecord | None:
        """Write the held events as one ``append`` pull (None when there is none)."""
        if not self._rows:
            return None
        rows = sorted(self._rows, key=lambda r: (r["occurred_at"], r["event_id"]))
        meta = PullMeta(
            source=SOURCE, stream=STREAM, account_id=self.project_id, api_version=WEBHOOK_API_VERSION
        )
        record = writer.write_pull(meta, WEBHOOK_SCHEMA, [pa.RecordBatch.from_pylist(rows, WEBHOOK_SCHEMA)])
        self._rows = []
        return record
