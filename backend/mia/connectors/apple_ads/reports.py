# SPDX-License-Identifier: AGPL-3.0-only

"""Report and insight streams of C-10 Apple Ads (docs/connectors/apple-ads.md): request bodies, raw schemas,
parsing.

- **Reports** (``POST /v1/reports/apps/{campaigns|searchterms}/query``): daily granularity in the ad
  account's time zone (``timeZone: ORTZ``; search terms exist only in ORTZ), ``groupBy`` country or region,
  at most ``REPORT_MAX_DAYS`` (90) days per request, paged by ``selector.pagination`` (``offset``/``limit``)
  with ``pagination.totalResults``. A report row is one entity (and country) with a ``granularity`` list of
  its days; each day becomes one raw row. Spend is Apple's ``localSpend`` (``amount`` and ``currency``,
  ``DECIMAL(38,9)``, V-04); counts are Apple's, never derived (U-01): ``clicks`` is Apple's ``taps`` and
  ``installs_reported`` its ``totalInstalls`` (tap-through plus view-through), the parts in their own
  columns.
- **Impression share** (``POST /v1/insights/apps/impression-share/query``): synchronous, daily, at most 30
  days per request, UTC days. Apple's own low and high share, rank and search popularity (1-5) per app,
  country and search term (``vendor_computed``).
- **Search term popularity** (``POST /v1/insights/search-terms/popularity/query``): Apple's weekly rank and
  popularity (1-5 and 1-100) of search terms per country and genre, for keyword discovery outside the
  existing campaigns (Q-05, ``vendor_computed``).
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

REPORT_MAX_DAYS: Final = 90
IMPRESSION_SHARE_MAX_DAYS: Final = 30
PAGE_LIMIT: Final = 1000
"""Apple serves up to 5,000 rows a page; 1,000 keeps one answer small."""

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_COUNTRY: Final = re.compile(r"\A[A-Za-z]{2}\Z")

Row = dict[str, Any]


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


def as_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# --- reading Apple's values --------------------------------------------------------------------------------


def text(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, Mapping | list):
        raise BadResponse(f"Apple Ads field {key} is not a scalar")
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def required(row: Mapping[str, Any], key: str) -> str:
    value = text(row, key)
    if value is None:
        raise BadResponse(f"an Apple Ads row without {key}")
    return value


def number(value: object, what: str) -> Decimal:
    if isinstance(value, bool | Mapping | list) or value is None or value == "":
        raise BadResponse(f"{what} is not a number")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{what} is not a number") from None
    if not parsed.is_finite():
        raise BadResponse(f"{what} is not a finite number")
    return parsed.quantize(_NANO)


def count(row: Mapping[str, Any], key: str, *, absent: int | None = 0) -> int | None:
    """A whole count Apple reports; a metric Apple leaves out is ``absent``."""
    value = row.get(key)
    if value is None or value == "":
        return absent
    parsed = number(value, key)
    if parsed != parsed.to_integral_value():
        raise BadResponse(f"{key} is not a whole number")
    return int(parsed)


def money(row: Mapping[str, Any], key: str) -> tuple[Decimal | None, str | None]:
    """Apple's ``{"amount": "1.23", "currency": "USD"}`` → (amount, currency); (None, None) when absent."""
    value = row.get(key)
    if value is None:
        return None, None
    if not isinstance(value, Mapping):
        raise BadResponse(f"{key} is not an amount object")
    amount = number(value.get("amount"), f"{key}.amount")
    currency = text(value, "currency")
    return amount, currency.upper() if currency else None


def day_of(value: object, what: str) -> date:
    if not isinstance(value, str) or not _DAY.match(value):
        raise BadResponse(f"{what} is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BadResponse(f"{what} is not a calendar day") from None


def country(value: str | None) -> str | None:
    """An ISO country of Apple's ``countryOrRegion``; anything else (e.g. a missing value) is NULL."""
    return value.upper() if value is not None and _COUNTRY.match(value) else None


def items(body: Mapping[str, Any], *path: str) -> list[Mapping[str, Any]]:
    """The list at ``path`` of an answer (``data`` → … → list of objects)."""
    node: object = body
    for key in path:
        if not isinstance(node, Mapping):
            raise BadResponse(f"Apple Ads answer: {'.'.join(path)} is missing")
        node = node.get(key)
        if node is None:
            return []
    if not isinstance(node, list) or not all(isinstance(r, Mapping) for r in node):
        raise BadResponse(f"Apple Ads answer: {'.'.join(path)} is not a list of objects")
    return node


# --- the ad account ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Account:
    """The ad account facts every row carries: its time zone (``source_tz``) and currency."""

    account_id: str
    name: str | None
    currency: str | None
    time_zone: str
    roles: tuple[str, ...] = ()


# --- streams -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReportStream:
    """One raw stream read by a synchronous paged query of ``path`` per window."""

    name: str
    path: str
    schema: pa.Schema
    request: Callable[[date, date], dict[str, Any]]
    """The query's body for ``[start, end]`` without the pagination."""
    rows_of: tuple[str, ...]
    """Where an answer keeps its items, e.g. ``("data", "reportingDataResponse", "row")``."""
    parse: Callable[[Mapping[str, Any], Account], list[Row]]
    sort: tuple[str, ...]
    max_days: int
    utc: bool = False
    """Apple reports the stream's days in UTC (not in the ad account's time zone)."""

    def body(self, start: date, end: date, offset: int, limit: int = PAGE_LIMIT) -> dict[str, Any]:
        body = self.request(start, end)
        selector = dict(body.get("selector") or {})
        selector["pagination"] = {"offset": offset, "limit": limit}
        return {**body, "selector": selector}

    def rows(self, results: Sequence[Mapping[str, Any]], account: Account) -> list[Row]:
        out = [row for result in results for row in self.parse(result, account)]
        out.sort(key=lambda r: tuple("" if r[k] is None else str(r[k]) for k in self.sort))
        return out


def _report_request(group_by: Sequence[str], order: str) -> Callable[[date, date], dict[str, Any]]:
    def request(start: date, end: date) -> dict[str, Any]:
        return {
            "startTime": start.isoformat(),
            "endTime": end.isoformat(),
            "granularity": "DAILY",
            "timeZone": "ORTZ",
            "groupBy": list(group_by),
            "selector": {"orderBy": [{"field": order, "sortOrder": "ASCENDING"}]},
            "returnRowTotals": False,
            "returnGrandTotals": False,
            "returnRecordsWithNoMetrics": False,
        }

    return request


def _days(row: Mapping[str, Any]) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    metadata = row.get("metadata")
    if not isinstance(metadata, Mapping):
        raise BadResponse("an Apple Ads report row without metadata")
    days = row.get("granularity") or []
    if not isinstance(days, list) or not all(isinstance(d, Mapping) for d in days):
        raise BadResponse("an Apple Ads report row's granularity is not a list of days")
    return metadata, days


def _installs(day: Mapping[str, Any]) -> dict[str, int | None]:
    return {
        "installs_reported": count(day, "totalInstalls", absent=None),
        "tap_installs": count(day, "tapInstalls", absent=None),
        "view_installs": count(day, "viewInstalls", absent=None),
        "new_downloads": count(day, "totalNewDownloads", absent=None),
        "redownloads": count(day, "totalRedownloads", absent=None),
    }


def _spend(day: Mapping[str, Any], account: Account) -> tuple[Decimal, str | None]:
    amount, currency = money(day, "localSpend")
    return (amount if amount is not None else Decimal(0).quantize(_NANO)), currency or account.currency


PERF_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("country", pa.string(), True),
        ("country_reported", pa.string(), True),
        ("spend", _DECIMAL, False),
        ("currency", pa.string(), True),
        ("impressions", pa.int64(), False),
        ("clicks", pa.int64(), False),
        ("installs_reported", pa.int64(), True),
        ("tap_installs", pa.int64(), True),
        ("view_installs", pa.int64(), True),
        ("new_downloads", pa.int64(), True),
        ("redownloads", pa.int64(), True),
    ]
)
"""The raw ``campaign_country_daily`` pull: spend, impressions, taps (``clicks``) and Apple's installs per
campaign, day and country or region in the ad account's time zone."""


def _perf(row: Mapping[str, Any], account: Account) -> list[Row]:
    metadata, days = _days(row)
    campaign = required(metadata, "campaignId")
    reported = text(metadata, "countryOrRegion")
    out = []
    for day in days:
        spend, currency = _spend(day, account)
        out.append(
            {
                "source_date": day_of(day.get("date"), "granularity.date"),
                "source_tz": account.time_zone,
                "campaign_id": campaign,
                "country": country(reported),
                "country_reported": reported,
                "spend": spend,
                "currency": currency,
                "impressions": count(day, "impressions"),
                "clicks": count(day, "taps"),
                **_installs(day),
            }
        )
    return out


CAMPAIGN_COUNTRY_DAILY: Final = ReportStream(
    "campaign_country_daily",
    "reports/apps/campaigns/query",
    PERF_SCHEMA,
    _report_request(["countryOrRegion"], "countryOrRegion"),
    ("data", "reportingDataResponse", "row"),
    _perf,
    ("source_date", "campaign_id", "country_reported"),
    REPORT_MAX_DAYS,
)

SEARCH_TERMS_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("adgroup_id", pa.string(), False),
        ("keyword_id", pa.string(), True),
        ("keyword", pa.string(), True),
        ("match_type", pa.string(), True),
        ("search_term_text", pa.string(), True),
        ("search_term_source", pa.string(), True),
        ("country", pa.string(), True),
        ("country_reported", pa.string(), True),
        ("spend", _DECIMAL, False),
        ("currency", pa.string(), True),
        ("impressions", pa.int64(), False),
        ("taps", pa.int64(), False),
        ("installs_reported", pa.int64(), True),
        ("tap_installs", pa.int64(), True),
        ("view_installs", pa.int64(), True),
    ]
)
"""The raw ``search_terms_daily`` pull: per ad group, keyword, search term, day and country or region.
Apple hides a search term with too few impressions: ``search_term_text`` is NULL (``LOW_VOLUME``)."""


def _search_terms(row: Mapping[str, Any], account: Account) -> list[Row]:
    metadata, days = _days(row)
    reported = text(metadata, "countryOrRegion")
    base = {
        "campaign_id": required(metadata, "campaignId"),
        "adgroup_id": required(metadata, "adGroupId"),
        "keyword_id": text(metadata, "keywordId"),
        "keyword": text(metadata, "keyword"),
        "match_type": text(metadata, "matchType"),
        "search_term_text": text(metadata, "searchTermText"),
        "search_term_source": text(metadata, "searchTermSource"),
        "country": country(reported),
        "country_reported": reported,
    }
    out = []
    for day in days:
        spend, currency = _spend(day, account)
        installs = _installs(day)
        out.append(
            {
                "source_date": day_of(day.get("date"), "granularity.date"),
                "source_tz": account.time_zone,
                **base,
                "spend": spend,
                "currency": currency,
                "impressions": count(day, "impressions"),
                "taps": count(day, "taps"),
                "installs_reported": installs["installs_reported"],
                "tap_installs": installs["tap_installs"],
                "view_installs": installs["view_installs"],
            }
        )
    return out


SEARCH_TERMS_DAILY: Final = ReportStream(
    "search_terms_daily",
    "reports/apps/searchterms/query",
    SEARCH_TERMS_SCHEMA,
    _report_request(["countryOrRegion"], "countryOrRegion"),
    ("data", "reportingDataResponse", "row"),
    _search_terms,
    ("source_date", "campaign_id", "adgroup_id", "keyword_id", "search_term_text", "country_reported"),
    REPORT_MAX_DAYS,
)

IMPRESSION_SHARE_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("adam_id", pa.string(), False),
        ("app_name", pa.string(), True),
        ("country", pa.string(), True),
        ("country_reported", pa.string(), True),
        ("search_term", pa.string(), True),
        ("share_low", _DECIMAL, True),
        ("share_high", _DECIMAL, True),
        ("rank", pa.string(), True),
        ("search_popularity", pa.int64(), True),
    ]
)
"""The raw ``impression_share`` pull: Apple's impression share range, rank and search popularity (1-5) per
app, UTC day, country and search term, as Apple computes them."""


def _impression_share_request(start: date, end: date) -> dict[str, Any]:
    return {
        "startTime": start.isoformat(),
        "endTime": end.isoformat(),
        "granularity": "DAILY",
        "selector": {"orderBy": [{"field": "date", "sortOrder": "ASCENDING"}]},
    }


def _share(item: Mapping[str, Any], key: str) -> Decimal | None:
    value = item.get(key)
    return None if value is None or value == "" else number(value, key)


def _impression_share(item: Mapping[str, Any], account: Account) -> list[Row]:
    reported = text(item, "countryOrRegion")
    return [
        {
            "source_date": day_of(item.get("date"), "date"),
            "source_tz": "UTC",
            "adam_id": required(item, "adamId"),
            "app_name": text(item, "appName"),
            "country": country(reported),
            "country_reported": reported,
            "search_term": text(item, "searchTerm"),
            "share_low": _share(item, "lowImpressionShare"),
            "share_high": _share(item, "highImpressionShare"),
            "rank": text(item, "rank"),
            "search_popularity": count(item, "searchPopularity", absent=None),
        }
    ]


IMPRESSION_SHARE: Final = ReportStream(
    "impression_share",
    "insights/apps/impression-share/query",
    IMPRESSION_SHARE_SCHEMA,
    _impression_share_request,
    ("data",),
    _impression_share,
    ("source_date", "adam_id", "country_reported", "search_term"),
    IMPRESSION_SHARE_MAX_DAYS,
    utc=True,
)

POPULARITY_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("period_end", pa.date32(), True),
        ("source_tz", pa.string(), False),
        ("granularity", pa.string(), False),
        ("country", pa.string(), True),
        ("country_reported", pa.string(), True),
        ("genre", pa.string(), True),
        ("search_term", pa.string(), False),
        ("rank", pa.int64(), True),
        ("popularity_1_5", pa.int64(), True),
        ("popularity_1_100", pa.int64(), True),
    ]
)
"""The raw ``search_term_popularity`` pull: Apple's rank and popularity of a search term per country, genre
and week (``source_date`` = the week's first day, UTC)."""

POPULARITY_PATH: Final = "insights/search-terms/popularity/query"
POPULARITY_GRANULARITY: Final = "WEEKLY"


def popularity_body(country_code: str, start: date, end: date, offset: int, limit: int) -> dict[str, Any]:
    return {
        "countryOrRegion": country_code,
        "granularity": POPULARITY_GRANULARITY,
        "startTime": start.isoformat(),
        "endTime": end.isoformat(),
        "selector": {
            "orderBy": [{"field": "rank", "sortOrder": "ASCENDING"}],
            "pagination": {"offset": offset, "limit": limit},
        },
    }


def popularity_rows(results: Sequence[Mapping[str, Any]]) -> list[Row]:
    out = []
    for item in results:
        reported = text(item, "countryOrRegion")
        end = item.get("periodEnd")
        out.append(
            {
                "source_date": day_of(item.get("periodStart"), "periodStart"),
                "period_end": None if end in (None, "") else day_of(end, "periodEnd"),
                "source_tz": "UTC",
                "granularity": text(item, "granularity") or POPULARITY_GRANULARITY,
                "country": country(reported),
                "country_reported": reported,
                "genre": text(item, "genre"),
                "search_term": required(item, "searchTerm"),
                "rank": count(item, "rank", absent=None),
                "popularity_1_5": count(item, "searchPopularity1to5", absent=None),
                "popularity_1_100": count(item, "searchPopularity1to100", absent=None),
            }
        )
    out.sort(
        key=lambda r: (r["source_date"], r["country_reported"] or "", r["genre"] or "", r["search_term"])
    )
    return out


REPORT_STREAMS: Final = (CAMPAIGN_COUNTRY_DAILY, SEARCH_TERMS_DAILY, IMPRESSION_SHARE)
