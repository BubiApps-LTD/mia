# SPDX-License-Identifier: AGPL-3.0-only

"""C-02 Adapty cloud export: the event and paywall visit CSV files of the user's S3 or GCS bucket.

Adapty writes the previous UTC day every 24 hours at 04:00 UTC as ``.csv`` into the bucket and folder the
user set, with the paywall visits in a separate file; a manual date-range export of the dashboard lands in
the same place (docs/connectors/adapty.md). File names are not documented, so a file's kind comes from its
header: a file with ``event_type`` holds events, one with ``paywall_showed_at`` and no ``event_type`` paywall
visits. The bucket is listed and read through C-01's read-only bucket reader (S3 SigV4 or GCS HMAC, GET
only, through the connector's allowlisted base client, T-07/U-05).

**Columns by name.** Adapty says the export "structure may grow", so every known column is read by its
name, a missing one is NULL and an unknown one is kept in ``extra_columns`` (a JSON object, sorted keys).
``ip_address`` is the one known column MIA does not keep (data minimisation, ADR-0023).

**Duplicates.** Daily files and manual range exports overlap. Raw keeps every copy (``append``); each row
carries a deterministic key the models deduplicate on: ``event_key`` is Adapty's ``profile_event_id`` when
the file has it, else a hash of profile, event type, event time and transaction id (``event_key_basis``
says which); ``visit_key`` is a hash of profile, showing time, placement and paywall revision.
"""

import csv
import gzip
import hashlib
import io
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

SOURCE_TZ: Final = "UTC"
EVENTS: Final = "events"
PAYWALL_VISITS: Final = "paywall_visits"
DROPPED_COLUMNS: Final = frozenset({"ip_address"})
"""Known export columns MIA never stores."""
_SCALE: Final = Decimal("0.000000001")

TS: Final = pa.timestamp("us", tz="UTC")
MONEY: Final = pa.decimal128(38, 9)

_EVENT_TEXT: Final = (
    "profile_event_id",
    "profile_id",
    "customer_user_id",
    "transaction_id",
    "original_transaction_id",
    "environment",
    "store",
    "product_id",
    "base_plan_id",
    "developer_id",
    "currency",
    "store_country",
    "cancellation_reason",
    "ab_test_name",
    "ab_test_revision",
    "ab_test_id",
    "ab_test_variant_id",
    "ab_test_variant_name",
    "ab_test_parent_name",
    "variation_id",
    "paywall_name",
    "paywall_revision",
    "flow_id",
    "flow_name",
    "flow_variation_id",
    "attribution_source",
    "attribution_network_user_id",
    "attribution_status",
    "attribution_channel",
    "attribution_campaign",
    "attribution_ad_group",
    "attribution_ad_set",
    "attribution_creative",
    "idfa",
    "idfv",
    "advertising_id",
    "android_app_set_id",
    "android_id",
    "device",
    "attributes",
    "integration_ids",
)
_EVENT_TIMES: Final = ("subscription_expires_at", "install_date")
_EVENT_AMOUNTS: Final = (
    "revenue_usd",
    "proceeds_usd",
    "net_revenue_usd",
    "tax_amount_usd",
    "revenue_local",
    "proceeds_local",
    "net_revenue_local",
    "tax_amount_local",
)
_VISIT_TEXT: Final = (
    "profile_id",
    "customer_user_id",
    "store",
    "developer_id",
    "ab_test_name",
    "ab_test_revision",
    "paywall_name",
    "paywall_revision",
)
# The events table spells the profile country ``profile_county`` (sic); paywall visits ``profile_country``.
_COUNTRY_COLUMNS: Final = ("profile_country", "profile_county")

_EVENTS_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("event_key", pa.string(), nullable=False),
    pa.field("event_key_basis", pa.string(), nullable=False),
    pa.field("event_type", pa.string(), nullable=False),
    pa.field("event_datetime", TS, nullable=False),
    *(pa.field(name, pa.string()) for name in _EVENT_TEXT),
    pa.field("profile_country", pa.string()),
    *(pa.field(name, TS) for name in _EVENT_TIMES),
    *(pa.field(name, MONEY) for name in _EVENT_AMOUNTS),
    pa.field("extra_columns", pa.string()),
    pa.field("export_file", pa.string(), nullable=False),
]
EVENTS_SCHEMA: Final = pa.schema(_EVENTS_SCHEMA_FIELDS)
"""The raw ``events`` pull (the lake adds the provenance columns, V-02)."""

_PAYWALL_VISITS_SCHEMA_FIELDS: list["pa.Field[Any]"] = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("visit_key", pa.string(), nullable=False),
    pa.field("paywall_showed_at", TS, nullable=False),
    *(pa.field(name, pa.string()) for name in _VISIT_TEXT),
    pa.field("profile_country", pa.string()),
    pa.field("install_date", TS),
    pa.field("extra_columns", pa.string()),
    pa.field("export_file", pa.string(), nullable=False),
]
PAYWALL_VISITS_SCHEMA: Final = pa.schema(_PAYWALL_VISITS_SCHEMA_FIELDS)
"""The raw ``paywall_visits`` pull."""

SCHEMAS: Final[Mapping[str, pa.Schema]] = {EVENTS: EVENTS_SCHEMA, PAYWALL_VISITS: PAYWALL_VISITS_SCHEMA}
_KNOWN: Final[Mapping[str, frozenset[str]]] = {
    EVENTS: frozenset(
        {"event_type", "event_datetime", *_EVENT_TEXT, *_EVENT_TIMES, *_EVENT_AMOUNTS, *_COUNTRY_COLUMNS}
    ),
    PAYWALL_VISITS: frozenset({"paywall_showed_at", "install_date", *_VISIT_TEXT, *_COUNTRY_COLUMNS}),
}

Row = dict[str, Any]


# --- values ------------------------------------------------------------------------------------------------


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text == "" or text.lower() in ("null", "none", "nan") else text


def _time(value: object, where: str) -> datetime | None:
    text = _clean(value)
    if text is None:
        return None
    text = text.replace(" ", "T", 1).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise BadResponse(f"{where} is not a timestamp") from None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _number(value: object, where: str) -> Decimal | None:
    text = _clean(value)
    if text is None:
        return None
    try:
        exact = Decimal(text)
    except InvalidOperation:
        raise BadResponse(f"{where} is not a number") from None
    if not exact.is_finite():
        raise BadResponse(f"{where} is not a finite number")
    return exact.quantize(_SCALE)


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _digest(*parts: str | None) -> str:
    """A stable key of several fields: ``h:`` and 32 hex digits of their SHA-256."""
    joined = "\x1f".join("" if p is None else p for p in parts)
    return "h:" + hashlib.sha256(joined.encode()).hexdigest()[:32]


def _extra(record: Mapping[str, object], kind: str) -> str | None:
    unknown = {
        str(k): _clean(v)
        for k, v in record.items()
        if k is not None and k not in _KNOWN[kind] and k not in DROPPED_COLUMNS
    }
    return json.dumps(unknown, sort_keys=True, ensure_ascii=False) if unknown else None


def _country(record: Mapping[str, object]) -> str | None:
    for name in _COUNTRY_COLUMNS:
        found = _clean(record.get(name))
        if found is not None:
            return found
    return None


# --- rows --------------------------------------------------------------------------------------------------


def parse_event(record: Mapping[str, object], export_file: str) -> Row:
    """One events row of an export file as a raw row."""
    where = f"{export_file}: event"
    event_type = _clean(record.get("event_type"))
    if event_type is None:
        raise BadResponse(f"{where}: event_type is missing")
    happened = _time(record.get("event_datetime"), f"{where}: event_datetime")
    if happened is None:
        raise BadResponse(f"{where}: event_datetime is missing")
    row: Row = {name: _clean(record.get(name)) for name in _EVENT_TEXT}
    for name in _EVENT_TIMES:
        row[name] = _time(record.get(name), f"{where}: {name}")
    for name in _EVENT_AMOUNTS:
        row[name] = _number(record.get(name), f"{where}: {name}")
    if row["profile_event_id"] is not None:
        key, basis = str(row["profile_event_id"]), "profile_event_id"
    else:
        key = _digest(row["profile_id"], event_type, _stamp(happened), row["transaction_id"])
        basis = "profile_event_time_transaction"
    row.update(
        source_date=happened.date(),
        source_tz=SOURCE_TZ,
        event_key=key,
        event_key_basis=basis,
        event_type=event_type,
        event_datetime=happened,
        profile_country=_country(record),
        extra_columns=_extra(record, EVENTS),
        export_file=export_file,
    )
    return row


def parse_paywall_visit(record: Mapping[str, object], export_file: str) -> Row:
    """One paywall visits row of an export file as a raw row."""
    where = f"{export_file}: paywall visit"
    shown = _time(record.get("paywall_showed_at"), f"{where}: paywall_showed_at")
    if shown is None:
        raise BadResponse(f"{where}: paywall_showed_at is missing")
    row: Row = {name: _clean(record.get(name)) for name in _VISIT_TEXT}
    row.update(
        source_date=shown.date(),
        source_tz=SOURCE_TZ,
        visit_key=_digest(
            row["profile_id"],
            _stamp(shown),
            row["developer_id"],
            row["paywall_name"],
            row["paywall_revision"],
        ),
        paywall_showed_at=shown,
        profile_country=_country(record),
        install_date=_time(record.get("install_date"), f"{where}: install_date"),
        extra_columns=_extra(record, PAYWALL_VISITS),
        export_file=export_file,
    )
    return row


def file_kind(header: Sequence[str]) -> str | None:
    """``events`` or ``paywall_visits`` from a file's header; None for a file of neither kind."""
    names = {h.strip() for h in header}
    if "event_type" in names:
        return EVENTS
    if "paywall_showed_at" in names:
        return PAYWALL_VISITS
    return None


def read_export_file(name: str, data: bytes) -> tuple[str | None, list[Row]]:
    """The kind and the raw rows of one export file (``.csv``, also gzip-compressed), sorted by key.

    An empty file has no kind and no rows; a file with a header of neither kind is a ``BadResponse``.
    """
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError) as exc:
            raise BadResponse(f"{name}: not a gzip file") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BadResponse(f"{name}: not UTF-8 text") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = reader.fieldnames
    if not header:
        return None, []
    kind = file_kind(header)
    if kind is None:
        raise BadResponse(f"{name}: neither an events nor a paywall visits file (no event_type column)")
    if kind == EVENTS:
        rows = [parse_event(r, name) for r in reader]
        return kind, sorted(rows, key=lambda r: (r["event_key"], _stamp(r["event_datetime"])))
    visits = [parse_paywall_visit(r, name) for r in reader]
    return kind, sorted(visits, key=lambda r: r["visit_key"])


def window_of(rows: Sequence[Row]) -> tuple[date, date] | None:
    """The first and last ``source_date`` of the rows."""
    days = [r["source_date"] for r in rows]
    return (min(days), max(days)) if days else None
