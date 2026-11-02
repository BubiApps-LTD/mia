# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer Pull API (docs/connectors/appsflyer.md): the URLs MIA asks and the raw rows it keeps.

Both APIs answer CSV to ``GET https://hq1.appsflyer.com/api/...`` with the V2 token as a bearer token:

- **Aggregate Pull API** (``agg-data/export/app/{app_id}/{report}/v5?from&to``): ``geo_by_date_report``
  and ``partners_by_date_report``, one line per day, (country,) agency, media source and campaign. Days are
  UTC and money is USD (the API's defaults; MIA sends neither ``timezone`` nor ``currency``). The counts,
  revenue and cost are kept as reported; AppsFlyer's own ratios (CTR, conversion rate, ROI, ARPU, average
  eCPI, loyal users per install) and the per-event columns stay in ``extra_columns`` (U-01).
- **Raw Data Pull API** (``raw-data/export/app/{app_id}/{report}/v5?from&to&timezone=UTC&maximum_rows``):
  one line per install, in-app event, uninstall or ad revenue event. ``maximum_rows`` is at most 1,000,000;
  an answer with exactly that many lines may be cut, so the pull asks the day again hour by hour (V-06,
  ``connector.py``). Columns are matched by name; the ones MIA names are pinned, every other column is kept
  in ``extra_columns``, and a missing ``Event Time`` or ``AppsFlyer ID`` stops the stream (schema drift).
- **Plan access** (ADR-0030): one row per app and stream with the answer of its test call.
"""

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import quote, urlencode

import pyarrow as pa

from mia.connectors.base import BadResponse

Row = dict[str, Any]

HOST: Final = "hq1.appsflyer.com"
API_VERSION: Final = "v5"
"""The Pull API version in every report path (``.../{report}/v5``; T-08, docs/deprecations.yaml)."""
SOURCE_TZ: Final = "UTC"
CURRENCY: Final = "USD"
MAX_ROWS: Final = 1_000_000
"""The largest ``maximum_rows`` the Raw Data Pull API accepts."""
APP_ID: Final = re.compile(r"(id\d{1,15}|[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+)")
"""An AppsFlyer app ID: ``id`` + the App Store ID (iOS) or the package name (Android)."""
_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)
_TS: Final = pa.timestamp("us", tz="UTC")

AGG_GEO: Final = "agg_geo_by_date"
AGG_PARTNERS: Final = "agg_partners_by_date"
INSTALLS: Final = "installs"
ORGANIC_INSTALLS: Final = "organic_installs"
IN_APP_EVENTS: Final = "in_app_events"
ORGANIC_IN_APP_EVENTS: Final = "organic_in_app_events"
UNINSTALLS: Final = "uninstalls"
AD_REVENUE: Final = "ad_revenue"
SKAN_DAILY: Final = "skan_daily"
CV_SCHEMA_STREAM: Final = "cv_schema"
PLAN_ACCESS: Final = "plan_access"
SKAN_REPORT: Final = "skadnetworks_v3"
"""The report name of ``skan_daily`` (the SKAN aggregated performance report, ``skan.py``)."""

AGGREGATE_REPORTS: Final[Mapping[str, str]] = {
    AGG_GEO: "geo_by_date_report",
    AGG_PARTNERS: "partners_by_date_report",
}
"""Stream → Aggregate Pull API report."""
RAW_REPORTS: Final[Mapping[str, str]] = {
    INSTALLS: "installs_report",
    ORGANIC_INSTALLS: "organic_installs_report",
    IN_APP_EVENTS: "in_app_events_report",
    ORGANIC_IN_APP_EVENTS: "organic_in_app_events_report",
    UNINSTALLS: "uninstall_events_report",
    AD_REVENUE: "ad_revenue_raw",
}
"""Stream → Raw Data Pull API report."""
DATA_STREAMS: Final = (*AGGREGATE_REPORTS, *RAW_REPORTS, SKAN_DAILY)
ADDITIONAL_FIELDS: Final = ("match_type", "conversion_type", "campaign_type", "store_reinstall", "is_lat")
"""Raw fields AppsFlyer sends only when asked (``additional_fields``)."""

ACCESS_AVAILABLE: Final = "available"
ACCESS_DENIED: Final = "plan_or_permission"


def report_of(stream: str) -> str:
    if stream in AGGREGATE_REPORTS:
        return AGGREGATE_REPORTS[stream]
    if stream in RAW_REPORTS:
        return RAW_REPORTS[stream]
    if stream == SKAN_DAILY:
        return SKAN_REPORT
    if stream == CV_SCHEMA_STREAM:
        return CV_SCHEMA_STREAM  # the CV schema API (cv_schema.py) has no report name of its own
    raise KeyError(f"appsflyer has no data stream {stream!r}")


def _clock(moment: date | datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M") if isinstance(moment, datetime) else moment.isoformat()


def aggregate_url(app_id: str, stream: str, first: date, last: date) -> str:
    """One Aggregate Pull API request of the UTC days ``[first, last]``."""
    path = f"/api/agg-data/export/app/{quote(app_id, safe='')}/{report_of(stream)}/{API_VERSION}"
    return f"https://{HOST}{path}?{urlencode({'from': first.isoformat(), 'to': last.isoformat()})}"


def raw_url(
    app_id: str, stream: str, start: date | datetime, end: date | datetime, maximum_rows: int = MAX_ROWS
) -> str:
    """One Raw Data Pull API request: whole UTC days (``date``) or ``yyyy-mm-dd hh:mm`` bounds."""
    path = f"/api/raw-data/export/app/{quote(app_id, safe='')}/{report_of(stream)}/{API_VERSION}"
    params = {
        "from": _clock(start),
        "to": _clock(end),
        "timezone": SOURCE_TZ,
        "maximum_rows": str(maximum_rows),
        "additional_fields": ",".join(ADDITIONAL_FIELDS),
    }
    return f"https://{HOST}{path}?{urlencode(params)}"


# --- values ------------------------------------------------------------------------------------------------

_EMPTY: Final = frozenset({"", "n/a", "null", "none"})


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _EMPTY else text


def _amount(value: object, where: str, name: str) -> Decimal | None:
    text = _text(value)
    if text is None:
        return None
    try:
        amount = Decimal(text.replace(",", ""))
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


def _time(value: object, where: str, name: str) -> datetime | None:
    text = _text(value)
    if text is None:
        return None
    for layout in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, layout).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise BadResponse(f"{where}: {name} {text!r} is not a yyyy-mm-dd hh:mm:ss time")


def _day(value: object, where: str) -> date:
    text = _text(value)
    try:
        return date.fromisoformat(text or "")
    except ValueError:
        raise BadResponse(f"{where}: Date {value!r} is not a YYYY-MM-DD day") from None


def norm(name: str) -> str:
    """A CSV header as a lower-case identifier (``Media Source (pid)`` → ``media_source_pid``)."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def read_csv(body: object, where: str) -> tuple[list[str], list[list[str]]]:
    """The header and lines of one CSV answer (an empty body is no line)."""
    if isinstance(body, bytes | bytearray):
        try:
            text = bytes(body).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise BadResponse(f"{where}: the answer is not UTF-8 text") from None
    elif isinstance(body, str):
        text = body
    else:
        raise BadResponse(f"{where}: the answer is not CSV text")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None:
        return [], []
    lines = []
    for line in reader:
        if not any(cell.strip() for cell in line):
            continue
        if len(line) != len(header):
            raise BadResponse(f"{where}: a line has {len(line)} fields, the header {len(header)}")
        lines.append(line)
    return header, lines


def _extra(header: Sequence[str], line: Sequence[str], pinned: frozenset[str]) -> str | None:
    extra = {h: c for h, c in zip(header, line, strict=True) if norm(h) not in pinned and c.strip()}
    return json.dumps(extra, sort_keys=True) if extra else None


# --- aggregate rows ----------------------------------------------------------------------------------------

_AGG_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("report", pa.string(), nullable=False),
    pa.field("country", pa.string()),
    pa.field("agency", pa.string()),
    pa.field("media_source", pa.string()),
    pa.field("campaign", pa.string()),
    pa.field("impressions", pa.int64()),
    pa.field("clicks", pa.int64()),
    pa.field("installs", pa.int64()),
    pa.field("sessions", pa.int64()),
    pa.field("loyal_users", pa.int64()),
    pa.field("total_revenue", _DECIMAL),
    pa.field("total_cost", _DECIMAL),
    pa.field("currency", pa.string(), nullable=False),
    pa.field("extra_columns", pa.string()),
]
AGGREGATE_SCHEMA: Final[pa.Schema] = pa.schema(_AGG_FIELDS)
"""The raw row of both aggregate streams (one row per CSV line)."""

_AGG_DIMENSIONS: Final = {
    "date": "date",
    "country": "country",
    "agency_pmd_af_prt": "agency",
    "media_source_pid": "media_source",
    "campaign_c": "campaign",
}
_AGG_COUNTS: Final = ("impressions", "clicks", "installs", "sessions", "loyal_users")
_AGG_MONEY: Final = ("total_revenue", "total_cost")
_AGG_PINNED: Final = frozenset({*_AGG_DIMENSIONS, *_AGG_COUNTS, *_AGG_MONEY})


def aggregate_rows(body: object, app_id: str, stream: str) -> list[Row]:
    """The raw rows of one Aggregate Pull API CSV (columns by name, any order)."""
    where = f"AppsFlyer {report_of(stream)}"
    header, lines = read_csv(body, where)
    if not header:
        return []
    names = [norm(h) for h in header]
    for required in ("date", "media_source_pid"):
        if required not in names:
            raise BadResponse(f"{where}: no {required} column (schema drift)")
    rows: list[Row] = []
    for line in lines:
        cells = dict(zip(names, line, strict=True))
        rows.append(
            {
                "source_date": _day(cells.get("date"), where),
                "source_tz": SOURCE_TZ,
                "app_id": app_id,
                "report": report_of(stream),
                "country": _text(cells.get("country")),
                "agency": _text(cells.get("agency_pmd_af_prt")),
                "media_source": _text(cells.get("media_source_pid")),
                "campaign": _text(cells.get("campaign_c")),
                **{k: _count(cells.get(k), where, k) for k in _AGG_COUNTS},
                **{k: _amount(cells.get(k), where, k) for k in _AGG_MONEY},
                "currency": CURRENCY,
                "extra_columns": _extra(header, line, _AGG_PINNED),
            }
        )
    return sorted(rows, key=aggregate_key)


def aggregate_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k]
        for k in ("source_date", "country", "agency", "media_source", "campaign")
    )


# --- raw data rows -----------------------------------------------------------------------------------------

_RAW_TEXT: Final = (
    "attributed_touch_type",
    "event_name",
    "event_value",
    "event_revenue_currency",
    "event_source",
    "partner",
    "media_source",
    "channel",
    "keywords",
    "campaign",
    "campaign_id",
    "adset",
    "adset_id",
    "ad",
    "ad_id",
    "ad_type",
    "site_id",
    "sub_site_id",
    "cost_model",
    "cost_currency",
    "region",
    "country_code",
    "state",
    "city",
    "postal_code",
    "ip",
    "language",
    "appsflyer_id",
    "advertising_id",
    "idfa",
    "idfv",
    "android_id",
    "customer_user_id",
    "platform",
    "device_type",
    "os_version",
    "app_version",
    "sdk_version",
    "bundle_id",
    "is_retargeting",
    "retargeting_conversion_type",
    "attribution_lookback",
    "reengagement_window",
    "is_primary_attribution",
    "match_type",
    "conversion_type",
    "campaign_type",
    "store_reinstall",
    "is_lat",
    "user_agent",
)
_RAW_TIMES: Final = ("attributed_touch_time", "install_time", "event_time")
_RAW_MONEY: Final = ("event_revenue", "event_revenue_usd", "cost_value")
_RAW_PINNED: Final = frozenset({*_RAW_TEXT, *_RAW_TIMES, *_RAW_MONEY})
RAW_REQUIRED: Final = ("event_time", "appsflyer_id")
"""Raw columns without which a line means nothing: their absence is schema drift."""

_RAW_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("report", pa.string(), nullable=False),
    *(pa.field(n, _TS) for n in _RAW_TIMES),
    *(pa.field(n, _DECIMAL) for n in _RAW_MONEY),
    *(pa.field(n, pa.string()) for n in _RAW_TEXT),
    pa.field("extra_columns", pa.string()),
]
RAW_SCHEMA: Final[pa.Schema] = pa.schema(_RAW_FIELDS)
"""The raw row of every Raw Data Pull API stream (one row per CSV line)."""


@dataclass(frozen=True, slots=True)
class RawAnswer:
    rows: list[Row]
    lines: int
    """The CSV lines AppsFlyer sent: equal to ``maximum_rows`` means the answer may be cut."""


def raw_rows(body: object, app_id: str, stream: str) -> RawAnswer:
    """The raw rows of one Raw Data Pull API CSV; ``source_date`` is the UTC day of ``Event Time``."""
    where = f"AppsFlyer {report_of(stream)}"
    header, lines = read_csv(body, where)
    if not header:
        return RawAnswer([], 0)
    names = [norm(h) for h in header]
    missing = [r for r in RAW_REQUIRED if r not in names]
    if missing:
        raise BadResponse(f"{where}: no {', '.join(missing)} column (schema drift)")
    rows: list[Row] = []
    for line in lines:
        cells = dict(zip(names, line, strict=True))
        times = {n: _time(cells.get(n), where, n) for n in _RAW_TIMES}
        event_time = times["event_time"]
        if event_time is None:
            raise BadResponse(f"{where}: a line has no Event Time")
        rows.append(
            {
                "source_date": event_time.date(),
                "source_tz": SOURCE_TZ,
                "app_id": app_id,
                "report": report_of(stream),
                **times,
                **{n: _amount(cells.get(n), where, n) for n in _RAW_MONEY},
                **{n: _text(cells.get(n)) for n in _RAW_TEXT},
                "extra_columns": _extra(header, line, _RAW_PINNED),
            }
        )
    return RawAnswer(rows, len(lines))


def raw_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k]
        for k in ("event_time", "appsflyer_id", "event_name", "install_time", "media_source", "extra_columns")
    )


def hour_bounds(day: date, hour: int) -> tuple[datetime, datetime]:
    """The request bounds of one UTC hour: ``hh:00`` to the next ``hh:00`` (the rows are filtered to the hour
    afterwards, so a line on the closing minute is never lost or kept twice)."""
    start = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return start, start + timedelta(hours=1)


# --- plan access -------------------------------------------------------------------------------------------

_ACCESS_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("app_id", pa.string(), nullable=False),
    pa.field("checked_stream", pa.string(), nullable=False),
    pa.field("report", pa.string(), nullable=False),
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
        "report": report_of(stream),
        "access": ACCESS_AVAILABLE if 200 <= status < 300 else ACCESS_DENIED,
        "http_status": status,
        "detail": detail,
        "checked_at": checked_at,
    }


def to_batch(rows: Sequence[Row], schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=schema)
