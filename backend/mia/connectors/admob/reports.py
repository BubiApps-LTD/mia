# SPDX-License-Identifier: AGPL-3.0-only

"""C-12 AdMob reports (docs/connectors/admob.md): the network and the mediation report.

Both are ``accounts.{networkReport,mediationReport}:generate`` requests of one date range, answered as a
JSON array of messages: one ``header`` (date range, localization settings with the reporting currency), the
``row`` messages and one ``footer`` (``matchingRowCount``, ``warnings``). A row carries its dimension
values (``value``, ``displayLabel``) and metric values (``integerValue``, ``microsValue``) keyed by name.

- ``network_daily``: AdMob Network results per day, app, ad unit, country, format and platform.
- ``mediation_daily``: the same plus ``AD_SOURCE``: every ad source of the mediation groups, AdMob Network
  included, so the two reports overlap and are never added.

``ESTIMATED_EARNINGS`` is in micros of the reporting currency; it becomes the amount (a unit change, V-04).
Rates such as ``IMPRESSION_RPM``, ``MATCH_RATE`` or ``OBSERVED_ECPM`` are not asked for: MIA keeps the counts
and the earnings the source reports and computes nothing (U-01). AdMob reports have no user, campaign or
install cohort dimension (``CAPABILITIES``).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

Row = dict[str, Any]

MAX_REPORT_ROWS: Final = 100_000
"""AdMob answers at most 100,000 rows per report request."""
_MICRO: Final = Decimal("0.000001")
_NANO: Final = Decimal("0.000000001")
_DECIMAL: Final = pa.decimal128(38, 9)
NETWORK_SOURCE_NAME: Final = "AdMob Network"
"""The ad source of every network report row (the mediation report names it the same way)."""

COMMON_DIMENSIONS: Final = ("DATE", "APP", "AD_UNIT", "COUNTRY", "FORMAT", "PLATFORM")
METRICS: Final = ("ESTIMATED_EARNINGS", "IMPRESSIONS", "CLICKS", "AD_REQUESTS", "MATCHED_REQUESTS")


@dataclass(frozen=True, slots=True)
class AdMobReport:
    """One AdMob report the connector reads as one lake stream."""

    stream: str
    endpoint: str  # networkReport or mediationReport
    dimensions: tuple[str, ...]
    metrics: tuple[str, ...] = METRICS

    @property
    def report(self) -> str:
        return "network" if self.endpoint == "networkReport" else "mediation"


NETWORK_DAILY: Final = AdMobReport("network_daily", "networkReport", COMMON_DIMENSIONS)
MEDIATION_DAILY: Final = AdMobReport("mediation_daily", "mediationReport", (*COMMON_DIMENSIONS, "AD_SOURCE"))
REPORTS: Final = (NETWORK_DAILY, MEDIATION_DAILY)

_FIELDS: "Final[list[pa.Field[Any]]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("source_tz", pa.string(), nullable=False),
    pa.field("app_id", pa.string(), nullable=True),
    pa.field("app_name", pa.string(), nullable=True),
    pa.field("ad_unit_id", pa.string(), nullable=True),
    pa.field("ad_unit_name", pa.string(), nullable=True),
    pa.field("ad_source_id", pa.string(), nullable=True),
    pa.field("ad_source_name", pa.string(), nullable=True),
    pa.field("country", pa.string(), nullable=True),
    pa.field("ad_format", pa.string(), nullable=True),
    pa.field("platform", pa.string(), nullable=True),
    pa.field("estimated_earnings", _DECIMAL, nullable=True),
    pa.field("currency", pa.string(), nullable=False),
    pa.field("impressions", pa.int64(), nullable=True),
    pa.field("clicks", pa.int64(), nullable=True),
    pa.field("ad_requests", pa.int64(), nullable=True),
    pa.field("matched_requests", pa.int64(), nullable=True),
    pa.field("warnings", pa.string(), nullable=True),
]
REPORT_SCHEMA: Final[pa.Schema] = pa.schema(_FIELDS)
"""The raw row of both report streams (one row per report row; the stream says which report)."""

CAPABILITIES: Final = (
    {
        "question_type": "campaign_cohort_ad_revenue",
        "status": "unavailable",
        "reason": (
            "AdMob reports have no user, campaign or install cohort dimension: ad revenue by campaign or "
            "install cohort does not come from this source. Firebase ad_impression events (BigQuery "
            "bridge), MAX user-level data or MMP ad revenue streams can fill the gap."
        ),
        "evidence": "https://developers.google.com/admob/api/v1/reference/rest/v1/accounts.networkReport/generate",
    },
)
"""The capability entries of C-12 for ``meta.capabilities`` (P5.06 builds the matrix from them)."""


def _ymd(day: date) -> dict[str, int]:
    return {"year": day.year, "month": day.month, "day": day.day}


def request_body(report: AdMobReport, start: date, end: date) -> dict[str, Any]:
    """The ``reportSpec`` of ``report`` for the account days ``[start, end]`` in the account currency."""
    return {
        "reportSpec": {
            "dateRange": {"startDate": _ymd(start), "endDate": _ymd(end)},
            "dimensions": list(report.dimensions),
            "metrics": list(report.metrics),
            "sortConditions": [{"dimension": d, "order": "ASCENDING"} for d in report.dimensions],
            "maxReportRows": MAX_REPORT_ROWS,
        }
    }


@dataclass(frozen=True, slots=True)
class ReportAnswer:
    rows: list[Row]
    matching_rows: int
    """The footer's ``matchingRowCount``: more than ``len(rows)`` means the answer was cut."""


def _messages(body: object, where: str) -> list[Mapping[str, Any]]:
    decoded: object = body
    if isinstance(body, bytes | bytearray | str):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise BadResponse(f"{where}: the answer is not JSON") from None
    if isinstance(decoded, Mapping):
        decoded = [decoded]
    if not isinstance(decoded, list) or not all(isinstance(m, Mapping) for m in decoded):
        raise BadResponse(f"{where}: the answer is not a list of messages")
    return list(decoded)


def _dimension(row: Mapping[str, Any], name: str) -> tuple[str | None, str | None]:
    values = row.get("dimensionValues") or {}
    entry = values.get(name) if isinstance(values, Mapping) else None
    if entry is None:
        return None, None
    if not isinstance(entry, Mapping):
        raise BadResponse(f"dimension {name} is not an object")
    value, label = entry.get("value"), entry.get("displayLabel")
    return (str(value) if value not in (None, "") else None, str(label) if label not in (None, "") else None)


def _metric(row: Mapping[str, Any], name: str, where: str) -> int | None:
    values = row.get("metricValues") or {}
    entry = values.get(name) if isinstance(values, Mapping) else None
    if entry is None:
        return None
    if not isinstance(entry, Mapping):
        raise BadResponse(f"{where}: metric {name} is not an object")
    raw = entry.get("microsValue", entry.get("integerValue"))
    if raw is None:
        if "doubleValue" in entry:
            raise BadResponse(f"{where}: metric {name} answered a double, not a count or micros")
        return None
    if isinstance(raw, bool):
        raise BadResponse(f"{where}: metric {name} is not an integer")
    try:
        return int(str(raw))
    except ValueError:
        raise BadResponse(f"{where}: metric {name} is not an integer") from None


def _day(text: str | None, where: str) -> date:
    if text is None or len(text) != 8 or not text.isdigit():
        raise BadResponse(f"{where}: DATE is not a YYYYMMDD day")
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        raise BadResponse(f"{where}: DATE is not a calendar day") from None


def report_rows(
    report: AdMobReport, body: object, *, time_zone: str, account_currency: str | None
) -> ReportAnswer:
    """The raw rows of one ``generate`` answer; days are the account's reporting time zone days."""
    where = f"AdMob {report.endpoint}"
    messages = _messages(body, where)
    header: Mapping[str, Any] = next(
        (m["header"] for m in messages if isinstance(m.get("header"), Mapping)), {}
    )
    footer = next((m["footer"] for m in messages if isinstance(m.get("footer"), Mapping)), None)
    if footer is None:
        raise BadResponse(f"{where}: the answer has no footer (cut off)")
    settings = header.get("localizationSettings") or {}
    currency = (
        (settings.get("currencyCode") if isinstance(settings, Mapping) else None)
        or header.get("reportingCurrency")
        or account_currency
    )
    if not isinstance(currency, str) or len(currency) != 3:
        raise BadResponse(f"{where}: no reporting currency")
    warnings = footer.get("warnings") or []
    if not isinstance(warnings, list):
        raise BadResponse(f"{where}: warnings is not a list")
    warning_types = sorted({str(w.get("type")) for w in warnings if isinstance(w, Mapping) and w.get("type")})
    warning_text = ",".join(warning_types) or None
    rows: list[Row] = []
    for message in messages:
        row = message.get("row")
        if row is None:
            continue
        if not isinstance(row, Mapping):
            raise BadResponse(f"{where}: a row is not an object")
        app_id, app_name = _dimension(row, "APP")
        unit_id, unit_name = _dimension(row, "AD_UNIT")
        country, _ = _dimension(row, "COUNTRY")
        ad_format, _ = _dimension(row, "FORMAT")
        platform, _ = _dimension(row, "PLATFORM")
        if report is MEDIATION_DAILY:
            source_id, source_name = _dimension(row, "AD_SOURCE")
        else:
            source_id, source_name = None, NETWORK_SOURCE_NAME
        earnings = _metric(row, "ESTIMATED_EARNINGS", where)
        rows.append(
            {
                "source_date": _day(_dimension(row, "DATE")[0], where),
                "source_tz": time_zone,
                "app_id": app_id,
                "app_name": app_name,
                "ad_unit_id": unit_id,
                "ad_unit_name": unit_name,
                "ad_source_id": source_id,
                "ad_source_name": source_name,
                "country": country,
                "ad_format": ad_format,
                "platform": platform,
                "estimated_earnings": None
                if earnings is None
                else (Decimal(earnings) * _MICRO).quantize(_NANO),
                "currency": currency,
                "impressions": _metric(row, "IMPRESSIONS", where),
                "clicks": _metric(row, "CLICKS", where),
                "ad_requests": _metric(row, "AD_REQUESTS", where),
                "matched_requests": _metric(row, "MATCHED_REQUESTS", where),
                "warnings": warning_text,
            }
        )
    count = footer.get("matchingRowCount", len(rows))
    if isinstance(count, bool):
        raise BadResponse(f"{where}: matchingRowCount is not a number")
    try:
        matching = int(str(count))
    except ValueError:
        raise BadResponse(f"{where}: matchingRowCount is not a number") from None
    return ReportAnswer(rows, matching)


def sort_key(row: Row) -> tuple[Any, ...]:
    return tuple(
        "" if row[k] is None else row[k]
        for k in ("source_date", "app_id", "ad_unit_id", "ad_source_id", "country", "ad_format", "platform")
    )


def to_batch(rows: Sequence[Row]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(list(rows), schema=REPORT_SCHEMA)
