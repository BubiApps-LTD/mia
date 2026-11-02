# SPDX-License-Identifier: AGPL-3.0-only

"""C-15 Adjust Report Service (docs/connectors/adjust.md): the requests MIA sends and the raw rows it keeps.

``GET https://automate.adjust.com/reports-service/parquet_report`` answers one brotli Parquet file; the JSON
variant ``/reports-service/report`` takes the same parameters and answers ``{"rows": [...]}``. MIA reads the
Parquet endpoint for data pulls (ADR-0030); the JSON variant serves the recorder and ``connector:contract``,
because a binary answer cannot be redacted into a fixture. Both answers go through ``report_rows``, so they
give the same raw rows.

Every request names its parameters explicitly instead of relying on Adjust's defaults:

- ``dimensions`` ``day,app_token,network,campaign,country_code`` and ``metrics``
  ``installs,clicks,impressions,sessions,cost,all_revenue``, one app per request (``app_token__in``);
- ``date_period`` ``YYYY-MM-DD:YYYY-MM-DD``, ``utc_offset`` ``+00:00`` (UTC days) and ``currency`` ``USD``;
- ``attribution_source`` ``dynamic`` (Adjust's default, the dashboard's view), ``attribution_types``
  ``click,impression,engaged_ad`` and ``cohort_maturity`` ``immature`` (current values; the metrics MIA asks
  are not cohort metrics, the parameter is set so the answer never depends on an account default). Each row
  keeps the values it was asked with.

Metric values are kept as Adjust reports them; nothing is computed (U-01). A column MIA did not ask for is
kept in ``extra_columns``; an answer without ``day`` or ``app_token`` is schema drift.
"""

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.parquet as pq

from mia.connectors.base import BadResponse

Row = dict[str, Any]

HOST: Final = "automate.adjust.com"
API_VERSION: Final = "reports-service"
"""The Report Service path family (``/reports-service/...``; Adjust versions it by path, T-08)."""
PARQUET_PATH: Final = f"/{API_VERSION}/parquet_report"
JSON_PATH: Final = f"/{API_VERSION}/report"
SOURCE_TZ: Final = "UTC"
UTC_OFFSET: Final = "+00:00"
CURRENCY: Final = "USD"
ATTRIBUTION_SOURCE: Final = "dynamic"
ATTRIBUTION_TYPES: Final = "click,impression,engaged_ad"
COHORT_MATURITY: Final = "immature"
DIMENSIONS: Final = ("day", "app_token", "network", "campaign", "country_code")
METRICS: Final = ("installs", "clicks", "impressions", "sessions", "cost", "all_revenue")
APP_TOKEN: Final = re.compile(r"[a-z0-9]{6,32}")
"""An Adjust app token (12 lower-case letters and digits today; a little room either way)."""
HISTORY_FROM: Final = date(2012, 1, 1)
"""The first day the history measurement asks (Adjust began in 2012)."""

REPORT_DAILY: Final = "report_daily"
RAW_ACTIVITIES: Final = "raw_activities"
PLAN_ACCESS: Final = "plan_access"
HISTORY_START: Final = "history_start"
REPORT_NAME: Final = "parquet_report"
"""The ``report`` label of the Report Service rows (``core.mmp_aggregate_daily``)."""

ACCESS_AVAILABLE: Final = "available"
ACCESS_DENIED: Final = "plan_or_permission"

_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)
_TS: Final = pa.timestamp("us", tz="UTC")


def report_params(
    app_token: str,
    first: date,
    last: date,
    dimensions: Sequence[str] = DIMENSIONS,
    metrics: Sequence[str] = METRICS,
) -> dict[str, str]:
    """The query of one Report Service request for one app and the UTC days ``[first, last]``."""
    return {
        "app_token__in": app_token,
        "date_period": f"{first.isoformat()}:{last.isoformat()}",
        "dimensions": ",".join(dimensions),
        "metrics": ",".join(metrics),
        "utc_offset": UTC_OFFSET,
        "currency": CURRENCY,
        "attribution_source": ATTRIBUTION_SOURCE,
        "attribution_types": ATTRIBUTION_TYPES,
        "cohort_maturity": COHORT_MATURITY,
    }


def report_url(app_token: str, first: date, last: date, *, parquet: bool = True, **kw: Any) -> str:
    """One Report Service request: the Parquet endpoint, or its JSON variant (``parquet=False``)."""
    path = PARQUET_PATH if parquet else JSON_PATH
    return f"https://{HOST}{path}?{urlencode(report_params(app_token, first, last, **kw))}"


# --- values ------------------------------------------------------------------------------------------------

_EMPTY: Final = frozenset({"", "n/a", "null", "none"})


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _EMPTY else text


def _amount(value: object, where: str, name: str) -> Decimal | None:
    if isinstance(value, bool):
        raise BadResponse(f"{where}: {name} is not a number")
    text = _text(value)
    if text is None:
        return None
    try:
        amount = Decimal(text)  # a float from Parquet is read through its shortest repr
    except InvalidOperation:
        raise BadResponse(f"{where}: {name} is not a number") from None
    if not amount.is_finite():
        raise BadResponse(f"{where}: {name} is not a number")
    return amount.quantize(_NANO)


def _count(value: object, where: str, name: str) -> int | None:
    amount = _amount(value, where, name)
    if amount is None:
        return None
    if amount != amount.to_integral_value():
        raise BadResponse(f"{where}: {name} is not an integer")
    return int(amount)


def _day(value: object, where: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(_text(value) or "")
    except ValueError:
        raise BadResponse(f"{where}: day {value!r} is not a YYYY-MM-DD day") from None


# --- answers -----------------------------------------------------------------------------------------------


def parquet_records(body: object, where: str) -> list[dict[str, object]]:
    """The rows of a Parquet answer (an empty body, HTTP 204, is no row)."""
    if body is None or body == b"" or body == "":
        return []
    if not isinstance(body, bytes | bytearray):
        raise BadResponse(f"{where}: the answer is not a Parquet file")
    try:
        table = pq.read_table(pa.BufferReader(bytes(body)))
    except (pa.ArrowInvalid, OSError) as exc:
        raise BadResponse(f"{where}: the answer is not a readable Parquet file") from exc
    return [dict(r) for r in table.to_pylist()]


def json_records(body: object, where: str) -> list[dict[str, object]]:
    """The ``rows`` of a JSON answer (an empty body, HTTP 204, is no row)."""
    if body is None or body == b"" or body == "":
        return []
    if not isinstance(body, Mapping):
        try:
            body = json.loads(
                bytes(body).decode("utf-8") if isinstance(body, bytes | bytearray) else str(body)
            )
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadResponse(f"{where}: the answer is not JSON") from exc
    if not isinstance(body, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    rows = body.get("rows", [])
    if not isinstance(rows, list) or not all(isinstance(r, Mapping) for r in rows):
        raise BadResponse(f"{where}: rows is not a list of objects")
    return [dict(r) for r in rows]


_REPORT_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_token", pa.string(), nullable=False),
    pa.field("network", pa.string()),
    pa.field("campaign", pa.string()),
    pa.field("country_code", pa.string()),
    pa.field("installs", pa.int64()),
    pa.field("clicks", pa.int64()),
    pa.field("impressions", pa.int64()),
    pa.field("sessions", pa.int64()),
    pa.field("cost", _DECIMAL),
    pa.field("all_revenue", _DECIMAL),
    pa.field("currency", pa.string(), nullable=False),
    pa.field("attribution_source", pa.string(), nullable=False),
    pa.field("attribution_types", pa.string(), nullable=False),
    pa.field("cohort_maturity", pa.string(), nullable=False),
    pa.field("extra_columns", pa.string()),
]
REPORT_SCHEMA: Final[pa.Schema] = pa.schema(_REPORT_FIELDS)
"""The raw row of ``report_daily``: one Report Service row (app, UTC day, network, campaign, country)."""

_COUNTS: Final = ("installs", "clicks", "impressions", "sessions")
_MONEY: Final = ("cost", "all_revenue")
_PINNED: Final = frozenset({*DIMENSIONS, *_COUNTS, *_MONEY})


def _extra(record: Mapping[str, object]) -> str | None:
    extra = {
        str(k): (v.isoformat() if isinstance(v, date) else v if isinstance(v, int | str) else str(v))
        for k, v in record.items()
        if str(k) not in _PINNED and v is not None and str(v).strip() != ""
    }
    return json.dumps(extra, sort_keys=True) if extra else None


def report_rows(records: Sequence[Mapping[str, object]], app_token: str, where: str) -> list[Row]:
    """The raw rows of one answer (Parquet or JSON records); only rows of ``app_token`` are kept."""
    rows: list[Row] = []
    for record in records:
        for required in ("day", "app_token"):
            if required not in record:
                raise BadResponse(f"{where}: no {required} column (schema drift)")
        token = _text(record.get("app_token"))
        if token != app_token:
            continue  # the request filters one app; anything else is not this pull's (U-09)
        rows.append(
            {
                "source_date": _day(record.get("day"), where),
                "source_tz": SOURCE_TZ,
                "app_token": app_token,
                "network": _text(record.get("network")),
                "campaign": _text(record.get("campaign")),
                "country_code": (_text(record.get("country_code")) or "").upper() or None,
                **{k: _count(record.get(k), where, k) for k in _COUNTS},
                **{k: _amount(record.get(k), where, k) for k in _MONEY},
                "currency": CURRENCY,
                "attribution_source": ATTRIBUTION_SOURCE,
                "attribution_types": ATTRIBUTION_TYPES,
                "cohort_maturity": COHORT_MATURITY,
                "extra_columns": _extra(record),
            }
        )
    return sorted(rows, key=report_key)


def report_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k] for k in ("source_date", "network", "campaign", "country_code")
    )


def earliest_day(records: Sequence[Mapping[str, object]], where: str) -> date | None:
    """The earliest ``day`` of a history answer (``dimensions=day``), None for an empty answer."""
    days = [_day(r.get("day"), where) for r in records if r.get("day") is not None]
    return min(days) if days else None


# --- plan access and history -------------------------------------------------------------------------------

_ACCESS_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_token", pa.string(), nullable=False),
    pa.field("checked_stream", pa.string(), nullable=False),
    pa.field("access", pa.string(), nullable=False),
    pa.field("http_status", pa.int32(), nullable=False),
    pa.field("detail", pa.string()),
    pa.field("checked_at", _TS, nullable=False),
]
ACCESS_SCHEMA: Final[pa.Schema] = pa.schema(_ACCESS_FIELDS)
"""The raw row of ``plan_access``: the answer of one stream's test call for one app."""


def access_row(app_token: str, stream: str, status: int, checked_at: datetime, detail: str | None) -> Row:
    return {
        "app_token": app_token,
        "checked_stream": stream,
        "access": ACCESS_AVAILABLE if 200 <= status < 300 else ACCESS_DENIED,
        "http_status": status,
        "detail": detail,
        "checked_at": checked_at.astimezone(UTC),
    }


_HISTORY_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_token", pa.string(), nullable=False),
    pa.field("asked_from", pa.date32(), nullable=False),
    pa.field("asked_to", pa.date32(), nullable=False),
    pa.field("earliest_day", pa.date32()),
    pa.field("checked_at", _TS, nullable=False),
]
HISTORY_SCHEMA: Final[pa.Schema] = pa.schema(_HISTORY_FIELDS)
"""The raw row of ``history_start``: the earliest day the Report Service answered for one app."""


def history_row(app_token: str, asked: tuple[date, date], earliest: date | None, checked_at: datetime) -> Row:
    return {
        "app_token": app_token,
        "asked_from": asked[0],
        "asked_to": asked[1],
        "earliest_day": earliest,
        "checked_at": checked_at.astimezone(UTC),
    }


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
