# SPDX-License-Identifier: AGPL-3.0-only

"""Integrated report streams of C-11 TikTok Ads (docs/connectors/tiktok-ads.md): parameters, raw schemas,
parsing.

Every stream is the integrated report (``GET report/integrated/get/``) of one advertiser with the
``stat_time_day`` and ``country_code`` dimensions (``report_type=AUDIENCE``) at one ``data_level``
(``AUCTION_CAMPAIGN``, ``AUCTION_ADGROUP``, ``AUCTION_AD``), so each result row is one entity day and country
in the advertiser's time zone. Values are stored as TikTok reports them: ``spend`` is a decimal string in
the advertiser currency (``DECIMAL(38,9)``, V-04), counts are whole numbers, and a metric TikTok leaves empty
or reports as ``-`` is NULL, never a zero (U-01). The same rows come from the asynchronous report task
(``report/task/*``) as a CSV file with the dimension and metric names as columns.
"""

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

REPORT_TYPE: Final = "AUDIENCE"
"""``country_code`` is an audience dimension: the integrated report gives it with ``report_type=AUDIENCE``."""
METRICS: Final = ("spend", "impressions", "clicks", "app_install", "conversion")
PAGE_SIZE: Final = 1000
"""TikTok's largest page of the integrated report."""

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")
_DAY: Final = re.compile(r"\A(\d{4}-\d{2}-\d{2})(?:[ T]00:00:00)?\Z")
_COUNTRY: Final = re.compile(r"\A[A-Za-z]{2}\Z")
_EMPTY: Final = frozenset({"", "-", "N/A"})

Row = dict[str, Any]


def as_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


# --- reading a value ----------------------------------------------------------------------------------------


def text(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, Mapping | list):
        raise BadResponse(f"TikTok field {key} is not a scalar")
    return str(value)


def required(row: Mapping[str, Any], key: str) -> str:
    value = text(row, key)
    if value is None:
        raise BadResponse(f"a TikTok row without {key}")
    return value


def number(value: object, what: str) -> Decimal:
    """A TikTok number (decimal string or JSON number) as an exact decimal of at most 9 fraction digits."""
    if isinstance(value, bool | Mapping | list) or value is None or value == "":
        raise BadResponse(f"{what} is not a number")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{what} is not a number") from None
    if not parsed.is_finite():
        raise BadResponse(f"{what} is not a finite number")
    return parsed.quantize(_NANO)


def optional_number(row: Mapping[str, Any], key: str) -> Decimal | None:
    """A metric or amount; empty, ``-`` or absent is NULL (TikTok did not report it)."""
    value = row.get(key)
    if value is None or (isinstance(value, str) and value.strip() in _EMPTY):
        return None
    return number(value, key)


def optional_count(row: Mapping[str, Any], key: str) -> int | None:
    value = optional_number(row, key)
    if value is None:
        return None
    if value != value.to_integral_value():
        raise BadResponse(f"{key} is not a whole number")
    return int(value)


def day(row: Mapping[str, Any]) -> date:
    """``stat_time_day`` (``2026-01-05 00:00:00``, a day of the advertiser's time zone) → the day."""
    match = _DAY.match(required(row, "stat_time_day"))
    if match is None:
        raise BadResponse("stat_time_day is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        raise BadResponse("stat_time_day is not a calendar day") from None


def country(reported: str | None) -> str | None:
    """The ISO country of ``country_code``; anything else (TikTok's ``None``, ``OTHERS``) is NULL."""
    return reported.upper() if reported is not None and _COUNTRY.match(reported) else None


# --- streams ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Advertiser:
    """The advertiser facts every row carries: its time zone (``source_tz``) and currency."""

    advertiser_id: str
    name: str | None
    currency: str | None
    time_zone: str


@dataclass(frozen=True, slots=True)
class ReportStream:
    """One raw stream read by one integrated report per window: daily rows per entity and country."""

    name: str
    data_level: str
    ids: tuple[str, ...]
    """The entity id dimensions: the report's first dimension, then the parents each result row carries."""
    schema: pa.Schema

    @property
    def dimensions(self) -> tuple[str, ...]:
        return (self.ids[0], "stat_time_day", "country_code")

    def query(self, advertiser_id: str, start: date, end: date) -> dict[str, Any]:
        """The report definition of ``[start, end]`` (the same for the synchronous call and the task)."""
        return {
            "advertiser_id": advertiser_id,
            "report_type": REPORT_TYPE,
            "data_level": self.data_level,
            "dimensions": list(self.dimensions),
            "metrics": [*self.ids[1:], *METRICS],
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        }

    def params(self, advertiser_id: str, start: date, end: date, page: int) -> dict[str, str]:
        """The query string of one page of the synchronous report (lists as JSON, as TikTok expects)."""
        return {
            k: as_json(v) if isinstance(v, list) else str(v)
            for k, v in {
                **self.query(advertiser_id, start, end),
                "page": page,
                "page_size": PAGE_SIZE,
            }.items()
        }

    def row(self, flat: Mapping[str, Any], advertiser: Advertiser) -> Row:
        reported = text(flat, "country_code")
        return {
            "source_date": day(flat),
            "source_tz": advertiser.time_zone,
            **{key: required(flat, key) for key in self.ids},
            "country": country(reported),
            "country_reported": reported,
            "spend": optional_number(flat, "spend") or Decimal(0).quantize(_NANO),
            "currency": text(flat, "currency") or advertiser.currency,
            "impressions": optional_count(flat, "impressions") or 0,
            "clicks": optional_count(flat, "clicks") or 0,
            "installs_reported": optional_count(flat, "app_install"),
            "conversions_reported": optional_count(flat, "conversion"),
        }

    def rows(self, flats: Sequence[Mapping[str, Any]], advertiser: Advertiser) -> list[Row]:
        out = [self.row(f, advertiser) for f in flats]
        keys = ("source_date", *reversed(self.ids), "country_reported")
        out.sort(key=lambda r: tuple("" if r[k] is None else str(r[k]) for k in keys))
        return out


def flatten(item: Mapping[str, Any]) -> dict[str, Any]:
    """One synchronous result row (``{"dimensions": {...}, "metrics": {...}}``) as one flat mapping."""
    dims, metrics = item.get("dimensions"), item.get("metrics")
    if not isinstance(dims, Mapping) or not isinstance(metrics, Mapping):
        raise BadResponse("a TikTok report row without its dimensions and metrics objects")
    return {**metrics, **dims}


def csv_rows(body: bytes | str) -> list[Mapping[str, Any]]:
    """The rows of a downloaded report task file (CSV with a header of dimension and metric names)."""
    content = body.decode("utf-8-sig") if isinstance(body, bytes | bytearray) else body.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames or "stat_time_day" not in reader.fieldnames:
        raise BadResponse("the TikTok report file has no stat_time_day column")
    return [dict(r) for r in reader]


def _perf_schema(ids: Sequence[str]) -> pa.Schema:
    return schema_of(
        [
            ("source_date", pa.date32(), False),
            ("source_tz", pa.string(), False),
            *((key, pa.string(), False) for key in reversed(ids)),
            ("country", pa.string(), True),
            ("country_reported", pa.string(), True),
            ("spend", _DECIMAL, False),
            ("currency", pa.string(), True),
            ("impressions", pa.int64(), False),
            ("clicks", pa.int64(), False),
            ("installs_reported", pa.int64(), True),
            ("conversions_reported", pa.int64(), True),
        ]
    )


CAMPAIGN_COUNTRY_DAILY: Final = ReportStream(
    "campaign_country_daily", "AUCTION_CAMPAIGN", ("campaign_id",), _perf_schema(("campaign_id",))
)
"""Spend, impressions, clicks, TikTok's install claim (``app_install``) and its optimization-event
conversions (``conversion``) per campaign, day and country → ``core.ad_perf_campaign_country_daily``."""
ADGROUP_COUNTRY_DAILY: Final = ReportStream(
    "adgroup_country_daily",
    "AUCTION_ADGROUP",
    ("adgroup_id", "campaign_id"),
    _perf_schema(("adgroup_id", "campaign_id")),
)
AD_COUNTRY_DAILY: Final = ReportStream(
    "ad_country_daily",
    "AUCTION_AD",
    ("ad_id", "adgroup_id", "campaign_id"),
    _perf_schema(("ad_id", "adgroup_id", "campaign_id")),
)
STREAMS: Final = (CAMPAIGN_COUNTRY_DAILY, ADGROUP_COUNTRY_DAILY, AD_COUNTRY_DAILY)
