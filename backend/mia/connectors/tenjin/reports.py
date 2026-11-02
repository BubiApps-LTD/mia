# SPDX-License-Identifier: AGPL-3.0-only

"""C-16 Tenjin Reporting Metrics API (docs/connectors/tenjin.md): the requests MIA sends and the raw rows.

``GET https://api.tenjin.com/v2/reports/{spend,ad_revenue}`` answers a JSON:API document
``{"data": [{"id", "type", "attributes": {...}}], "links": {"self", "next"?}, "meta": {...}}``; a longer
answer is paged with ``page``/``per_page`` (at most 1000) and ``links.next`` names the next page (ADR-0030).

Every request names its parameters explicitly instead of relying on Tenjin's defaults (``start_date``,
``end_date``, ``granularity`` ``daily``, ``group_by``, ``metrics``, one app per request with ``app_ids``):

- ``spend_daily``: ``/v2/reports/spend`` by ``campaign,country`` (each campaign row also names its app and
  channel) with counts and spend only: ``spend``, ``impressions``, ``clicks``, ``installs`` (as the ad
  network reports them) and ``tracked_impressions``, ``tracked_clicks``, ``tracked_installs`` (as Tenjin
  attributes them); ``cohort_strategy`` ``RELATIVE`` so the answer never follows a user setting.
- ``ad_revenue_daily``: ``/v2/reports/ad_revenue`` by ``channel,app,country`` with ``ad_revenue``,
  ``impressions`` and ``clicks``.
- ``cohort_daily``: ``/v2/reports/spend`` by ``campaign,country`` with Tenjin's cohort metrics (``_Nd``
  suffix, N days after install): Tenjin's own computation, stored one raw row per metric and kept
  ``vendor_computed`` (ADR-0010).

Tenjin's ratios (``cpi``, ``ctr``, ``cvr``, ``ecpm``…) are not asked and nothing is computed (U-01). An
attribute MIA did not ask for is kept in ``extra_columns``; a row without ``date`` or ``app_id`` is schema
drift; a pinned metric Tenjin leaves out (it drops unknown metric names) is NULL.
"""

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import urlencode

import pyarrow as pa

from mia.connectors.base import BadResponse

Row = dict[str, Any]

HOST: Final = "api.tenjin.com"
API_VERSION: Final = "v2"
"""The Reporting Metrics API version (every path starts with it, T-08)."""
SPEND_PATH: Final = f"/{API_VERSION}/reports/spend"
AD_REVENUE_PATH: Final = f"/{API_VERSION}/reports/ad_revenue"
SOURCE_TZ: Final = "UTC"
CURRENCY: Final = "USD"
COHORT_STRATEGY: Final = "RELATIVE"
GRANULARITY: Final = "daily"
PER_PAGE: Final = 1000
APP_ID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
"""A Tenjin app id (a UUID)."""
HISTORY_FROM: Final = date(2014, 1, 1)
"""The first day the history measurement asks (Tenjin began in 2014)."""

SPEND_DAILY: Final = "spend_daily"
AD_REVENUE_DAILY: Final = "ad_revenue_daily"
COHORT_DAILY: Final = "cohort_daily"
PLAN_ACCESS: Final = "plan_access"
HISTORY_START: Final = "history_start"
DATA_STREAMS: Final = (SPEND_DAILY, AD_REVENUE_DAILY, COHORT_DAILY)

SPEND_GROUP_BY: Final = ("campaign", "country")
SPEND_METRICS: Final = (
    "spend", "impressions", "clicks", "installs", "tracked_impressions", "tracked_clicks", "tracked_installs",
)  # fmt: skip
AD_REVENUE_GROUP_BY: Final = ("channel", "app", "country")
AD_REVENUE_METRICS: Final = ("ad_revenue", "impressions", "clicks")
COHORT_DAYS: Final = (0, 1, 3, 7, 14, 30)
COHORT_BASES: Final = ("users", "sessions", "revenues", "pubrev", "total_rev", "retention", "roas")
"""Tenjin's cohort metric names (Metric Definitions): retained users, sessions, IAP LTV, ad network revenue
LTV, total LTV, retention rate and ROAS; each with the ``_Nd`` suffix of ``COHORT_DAYS``."""
COHORT_METRICS: Final = tuple(f"{base}_{n}d" for base in COHORT_BASES for n in COHORT_DAYS)
_COHORT_MONEY: Final = frozenset({"revenues", "pubrev", "total_rev"})

ACCESS_AVAILABLE: Final = "available"
ACCESS_DENIED: Final = "plan_or_permission"

_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)
_TS: Final = pa.timestamp("us", tz="UTC")


def report_params(
    app_id: str,
    first: date,
    last: date,
    group_by: Sequence[str],
    metrics: Sequence[str],
    *,
    granularity: str = GRANULARITY,
    cohort_strategy: bool = True,
    omit_blank_rows: bool = False,
) -> dict[str, str]:
    """The query of one report request for one app and the days ``[first, last]`` (first page)."""
    params = {
        "app_ids": app_id,
        "start_date": first.isoformat(),
        "end_date": last.isoformat(),
        "granularity": granularity,
        "group_by": ",".join(group_by),
        "metrics": ",".join(metrics),
        "per_page": str(PER_PAGE),
        "page": "1",
    }
    if cohort_strategy:
        params["cohort_strategy"] = COHORT_STRATEGY
    if omit_blank_rows:
        params["omit_blank_rows"] = "true"
    return params


def stream_url(stream: str, app_id: str, first: date, last: date) -> str:
    """The first page of one data stream's request."""
    if stream == SPEND_DAILY:
        path, params = SPEND_PATH, report_params(app_id, first, last, SPEND_GROUP_BY, SPEND_METRICS)
    elif stream == COHORT_DAILY:
        path, params = SPEND_PATH, report_params(app_id, first, last, SPEND_GROUP_BY, COHORT_METRICS)
    elif stream == AD_REVENUE_DAILY:
        path = AD_REVENUE_PATH
        params = report_params(
            app_id, first, last, AD_REVENUE_GROUP_BY, AD_REVENUE_METRICS, cohort_strategy=False
        )
    else:
        raise KeyError(f"tenjin has no report stream {stream!r}")
    return f"https://{HOST}{path}?{urlencode(params)}"


def probe_url(stream: str, app_id: str, day: date) -> str:
    """A small one-day request of ``stream`` for ``app_id`` (plan detection, ADR-0030)."""
    if stream == AD_REVENUE_DAILY:
        params = report_params(app_id, day, day, ("app",), ("ad_revenue",), cohort_strategy=False)
        return f"https://{HOST}{AD_REVENUE_PATH}?{urlencode(params)}"
    metric = "users_1d" if stream == COHORT_DAILY else "tracked_installs"
    params = report_params(app_id, day, day, ("app",), (metric,))
    return f"https://{HOST}{SPEND_PATH}?{urlencode(params)}"


def history_url(app_id: str, first: date, last: date, granularity: str) -> str:
    """Tracked installs of ``app_id`` per ``granularity`` period, blank periods left out (history start)."""
    params = report_params(
        app_id, first, last, ("app",), ("tracked_installs",), granularity=granularity, omit_blank_rows=True
    )
    return f"https://{HOST}{SPEND_PATH}?{urlencode(params)}"


# --- values ------------------------------------------------------------------------------------------------

_EMPTY: Final = frozenset({"", "n/a", "null", "none"})


def _text(value: object) -> str | None:
    if value is None or isinstance(value, bool):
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
        amount = Decimal(text)  # a JSON float is read through its shortest repr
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
    try:
        return date.fromisoformat(_text(value) or "")
    except ValueError:
        raise BadResponse(f"{where}: date {value!r} is not a YYYY-MM-DD day") from None


def _country(value: object) -> str | None:
    text = _text(value)
    return text.upper() if text else None


# --- answers -----------------------------------------------------------------------------------------------


def page(body: object, where: str) -> tuple[list[dict[str, object]], str | None]:
    """The ``attributes`` of one answer page and the URL of the next page (None on the last)."""
    if isinstance(body, bytes | bytearray | str):
        try:
            body = json.loads(bytes(body).decode("utf-8") if isinstance(body, bytes | bytearray) else body)
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadResponse(f"{where}: the answer is not JSON") from exc
    if not isinstance(body, Mapping):
        raise BadResponse(f"{where}: the answer is not a JSON object")
    data = body.get("data")
    if not isinstance(data, list) or not all(isinstance(d, Mapping) for d in data):
        raise BadResponse(f"{where}: data is not a list of objects")
    records: list[dict[str, object]] = []
    for item in data:
        attributes = item.get("attributes")
        if not isinstance(attributes, Mapping):
            raise BadResponse(f"{where}: a row has no attributes object")
        records.append(dict(attributes))
    links = body.get("links")
    nxt = links.get("next") if isinstance(links, Mapping) else None
    return records, (str(nxt) if isinstance(nxt, str) and nxt else None)


def _required(record: Mapping[str, object], where: str) -> None:
    for name in ("date", "app_id"):
        if name not in record:
            raise BadResponse(f"{where}: no {name} attribute (schema drift)")


def _extra(record: Mapping[str, object], pinned: frozenset[str]) -> str | None:
    extra = {
        str(k): (v if isinstance(v, bool | int | str) else str(v))
        for k, v in record.items()
        if str(k) not in pinned and v is not None and str(v).strip() != ""
    }
    return json.dumps(extra, sort_keys=True) if extra else None


def _network_id(value: object, where: str) -> int | None:
    return _count(value, where, "ad_network_id")


_CAMPAIGN_DIMENSIONS: Final = (
    pa.field("ad_network_id", pa.int64()),
    pa.field("ad_network_name", pa.string()),
    pa.field("campaign_id", pa.string()),
    pa.field("campaign_name", pa.string()),
    pa.field("country", pa.string()),
)
_SPEND_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    *_CAMPAIGN_DIMENSIONS,
    pa.field("spend", _DECIMAL),
    *(pa.field(m, pa.int64()) for m in SPEND_METRICS if m != "spend"),
    pa.field("currency", pa.string(), nullable=False),
    pa.field("cohort_strategy", pa.string(), nullable=False),
    pa.field("extra_columns", pa.string()),
]
SPEND_SCHEMA: Final[pa.Schema] = pa.schema(_SPEND_FIELDS)
"""The raw row of ``spend_daily``: one spend report row (UTC day, campaign, country) of one app."""

# the identity attributes of a campaign row: kept by name, never in extra_columns
_CAMPAIGN_KEYS: Final = frozenset(
    {"date", "app_id", "ad_network_id", "ad_network_name", "campaign_id", "name", "campaign_name", "country"}
)
_CAMPAIGN_DESCRIPTIVE: Final = frozenset(
    {"icon_url", "app_name", "app_icon_url", "ad_network_icon_url", "campaign_icon_url", "platform",
     "bundle_id", "store_id"}
)  # fmt: skip
"""Display attributes Tenjin adds to a campaign row (icons, app store ids): not data, not kept."""


def _campaign(record: Mapping[str, object], where: str) -> Row:
    return {
        "ad_network_id": _network_id(record.get("ad_network_id"), where),
        "ad_network_name": _text(record.get("ad_network_name")),
        "campaign_id": _text(record.get("campaign_id")),
        "campaign_name": _text(record.get("campaign_name")) or _text(record.get("name")),
        "country": _country(record.get("country")),
    }


def _of_app(record: Mapping[str, object], app_id: str, where: str) -> bool:
    _required(record, where)
    return (_text(record.get("app_id")) or "").lower() == app_id  # the request filters one app (U-09)


def spend_rows(records: Sequence[Mapping[str, object]], app_id: str, where: str) -> list[Row]:
    """The raw ``spend_daily`` rows of one answer; only rows of ``app_id`` are kept."""
    pinned = _CAMPAIGN_KEYS | _CAMPAIGN_DESCRIPTIVE | frozenset(SPEND_METRICS)
    rows: list[Row] = []
    for record in records:
        if not _of_app(record, app_id, where):
            continue
        rows.append(
            {
                "source_date": _day(record.get("date"), where),
                "source_tz": SOURCE_TZ,
                "app_id": app_id,
                **_campaign(record, where),
                "spend": _amount(record.get("spend"), where, "spend"),
                **{m: _count(record.get(m), where, m) for m in SPEND_METRICS if m != "spend"},
                "currency": CURRENCY,
                "cohort_strategy": COHORT_STRATEGY,
                "extra_columns": _extra(record, pinned),
            }
        )
    return sorted(rows, key=campaign_key)


def campaign_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else str(row[k])
        for k in ("source_date", "ad_network_id", "campaign_id", "campaign_name", "country")
    )


_AD_REVENUE_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("app_name", pa.string()),
    pa.field("platform", pa.string()),
    pa.field("ad_network_id", pa.int64()),
    pa.field("ad_network_name", pa.string()),
    pa.field("country", pa.string()),
    pa.field("ad_revenue", _DECIMAL),
    pa.field("impressions", pa.int64()),
    pa.field("clicks", pa.int64()),
    pa.field("currency", pa.string(), nullable=False),
    pa.field("extra_columns", pa.string()),
]
AD_REVENUE_SCHEMA: Final[pa.Schema] = pa.schema(_AD_REVENUE_FIELDS)
"""The raw row of ``ad_revenue_daily``: one ad revenue report row (UTC day, channel, country) of one app."""

_AD_REVENUE_PINNED: Final = frozenset(
    {"date", "app_id", "app_name", "platform", "ad_network_id", "ad_network_name", "country", "country_name",
     "app_icon_url", "bundle_id", "store_id", "ad_network_icon_url", "ad_network_short_id",
     "ad_network_custom", *AD_REVENUE_METRICS}
)  # fmt: skip


def ad_revenue_rows(records: Sequence[Mapping[str, object]], app_id: str, where: str) -> list[Row]:
    """The raw ``ad_revenue_daily`` rows of one answer; only rows of ``app_id`` are kept."""
    rows: list[Row] = []
    for record in records:
        if not _of_app(record, app_id, where):
            continue
        rows.append(
            {
                "source_date": _day(record.get("date"), where),
                "source_tz": SOURCE_TZ,
                "app_id": app_id,
                "app_name": _text(record.get("app_name")),
                "platform": _text(record.get("platform")),
                "ad_network_id": _network_id(record.get("ad_network_id"), where),
                "ad_network_name": _text(record.get("ad_network_name")),
                "country": _country(record.get("country") or record.get("country_name")),
                "ad_revenue": _amount(record.get("ad_revenue"), where, "ad_revenue"),
                "impressions": _count(record.get("impressions"), where, "impressions"),
                "clicks": _count(record.get("clicks"), where, "clicks"),
                "currency": CURRENCY,
                "extra_columns": _extra(record, _AD_REVENUE_PINNED),
            }
        )
    return sorted(
        rows,
        key=lambda r: tuple(
            "" if r[k] is None else str(r[k]) for k in ("source_date", "ad_network_id", "country")
        ),
    )


_COHORT_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    *_CAMPAIGN_DIMENSIONS,
    pa.field("metric", pa.string(), nullable=False),
    pa.field("metric_index", pa.int32(), nullable=False),
    pa.field("value", _DECIMAL, nullable=False),
    pa.field("unit", pa.string()),
    pa.field("cohort_strategy", pa.string(), nullable=False),
    pa.field("vendor_computed", pa.bool_(), nullable=False),
    pa.field("extra_columns", pa.string()),
]
COHORT_SCHEMA: Final[pa.Schema] = pa.schema(_COHORT_FIELDS)
"""The raw row of ``cohort_daily``: one cohort metric of one install day, campaign and country, as Tenjin
computed it (``vendor_computed``)."""


def cohort_unit(metric: str) -> str | None:
    """``USD`` for a money cohort metric, None for counts and rates (Tenjin publishes no unit)."""
    return CURRENCY if metric.rsplit("_", 1)[0] in _COHORT_MONEY else None


def cohort_rows(records: Sequence[Mapping[str, object]], app_id: str, where: str) -> list[Row]:
    """The raw ``cohort_daily`` rows of one answer: one row per reported cohort metric (an absent or empty
    metric is no row); only rows of ``app_id`` are kept."""
    pinned = _CAMPAIGN_KEYS | _CAMPAIGN_DESCRIPTIVE | frozenset(COHORT_METRICS)
    rows: list[Row] = []
    for record in records:
        if not _of_app(record, app_id, where):
            continue
        base = {
            "source_date": _day(record.get("date"), where),
            "source_tz": SOURCE_TZ,
            "app_id": app_id,
            **_campaign(record, where),
        }
        extra = _extra(record, pinned)
        for index, metric in enumerate(COHORT_METRICS):
            value = _amount(record.get(metric), where, metric)
            if value is None:
                continue
            rows.append(
                {
                    **base,
                    "metric": metric,
                    "metric_index": index,
                    "value": value,
                    "unit": cohort_unit(metric),
                    "cohort_strategy": COHORT_STRATEGY,
                    "vendor_computed": True,
                    "extra_columns": extra,
                }
            )
    return sorted(rows, key=lambda r: (*campaign_key(r), r["metric_index"]))


def earliest_date(records: Sequence[Mapping[str, object]], where: str) -> date | None:
    """The earliest ``date`` of a history answer, None for an empty answer."""
    days = [_day(r.get("date"), where) for r in records if r.get("date") is not None]
    return min(days) if days else None


# --- plan access and history -------------------------------------------------------------------------------

_ACCESS_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("checked_stream", pa.string(), nullable=False),
    pa.field("access", pa.string(), nullable=False),
    pa.field("http_status", pa.int32(), nullable=False),
    pa.field("detail", pa.string()),
    pa.field("checked_at", _TS, nullable=False),
]
ACCESS_SCHEMA: Final[pa.Schema] = pa.schema(_ACCESS_FIELDS)
"""The raw row of ``plan_access``: the answer of one stream's test call for one app."""


def access_row(app_id: str, stream: str, status: int, checked_at: datetime, detail: str | None) -> Row:
    return {
        "app_id": app_id,
        "checked_stream": stream,
        "access": ACCESS_AVAILABLE if 200 <= status < 300 else ACCESS_DENIED,
        "http_status": status,
        "detail": detail,
        "checked_at": checked_at.astimezone(UTC),
    }


_HISTORY_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("asked_from", pa.date32(), nullable=False),
    pa.field("asked_to", pa.date32(), nullable=False),
    pa.field("earliest_day", pa.date32()),
    pa.field("checked_at", _TS, nullable=False),
]
HISTORY_SCHEMA: Final[pa.Schema] = pa.schema(_HISTORY_FIELDS)
"""The raw row of ``history_start``: the earliest day with tracked installs Tenjin answered for one app."""


def history_row(app_id: str, asked: tuple[date, date], earliest: date | None, checked_at: datetime) -> Row:
    return {
        "app_id": app_id,
        "asked_from": asked[0],
        "asked_to": asked[1],
        "earliest_day": earliest,
        "checked_at": checked_at.astimezone(UTC),
    }


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
