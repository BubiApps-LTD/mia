# SPDX-License-Identifier: AGPL-3.0-only

"""Report and insight streams of C-10 Apple Ads (docs/connectors/apple-ads.md): request bodies, raw schemas,
parsing, on the shape the owner's real account answered (P11.21).

- **Reports** (``POST /v1/reports/apps/{campaigns|searchterms}/query``): the body is ``timeRange`` (``start``,
  ``end``, ``timeZone: ORTZ``, ``granularity: DAILY``; search terms exist only in ORTZ), ``groupBy``
  country or region, ``filters``, ``sorting`` and ``pagination: {offset, pageSize}``, at most
  ``REPORT_MAX_DAYS`` (90) days per request. The answer is ``result.rows`` (``result`` is ``{}`` when no row
  matches) with ``pagination.totalCount``. A report row is one entity (and country) with its ``metadata``
  and ``granularMetrics``, one entry per day of the window; a day Apple reports nothing for carries only its
  ``date`` and is not a raw row. A search term report needs one ``campaignId`` filter (``EQUALS``, one
  campaign per query) and takes no ``id`` sort. Spend is Apple's ``localSpend`` (``amount`` and
  ``currency``, ``DECIMAL(38,9)``, V-04); counts are Apple's, never derived (U-01): ``clicks`` is Apple's
  ``taps`` and ``installs_reported`` its ``totalInstalls`` (tap-through plus view-through), the parts in
  their own columns.
- **Impression share** (``POST /v1/insights/apps/impression-share/query``): synchronous, daily, at most 30
  days per request, UTC days, one ``promotedObjectId`` filter (``IN``) naming the apps. Apple's own low and
  high share (``FIRST_SLOT``), rank and search popularity (1-5) per app, day, country and search term
  (``vendor_computed``).
- **Search term popularity** (``POST /v1/insights/apps/search-term-popularity/query``): Apple's weekly
  (``WEEKLY_SUN_SAT``) rank in genre and popularity (1-5 and 1-100) of search terms per country and genre,
  for keyword discovery outside the existing campaigns (Q-05, ``vendor_computed``). One query per country
  and week (sorted by genre and rank in genre); the answer names no total, so paging stops at a short page.
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse

REPORT_MAX_DAYS: Final = 90
IMPRESSION_SHARE_MAX_DAYS: Final = 30
PAGE_LIMIT: Final = 1000
"""Rows asked per report or impression share page (Apple serves up to 5,000 and 10,000); 1,000 keeps one
answer of 90 daily entries per row small."""
POPULARITY_PAGE: Final = 5000
"""Rows asked per search term popularity page: Apple's cap (up to 500 terms per genre, 15 genres a week)."""
ASC: Final = "ASC"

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


def condition(field: str, operator: str, values: Sequence[str]) -> dict[str, Any]:
    """One report or insight filter: ``{field, operator, value: [...]}`` (``value``, not the entity queries'
    ``values``)."""
    return {"field": field, "operator": operator, "value": list(values)}


def report_page(answer: Mapping[str, Any], what: str) -> tuple[list[Mapping[str, Any]], int | None]:
    """The rows of one report or insight answer (``result.rows``; ``result`` is ``{}`` when nothing matches)
    and Apple's ``pagination.totalCount``, if it names one."""
    if "result" not in answer:
        raise BadResponse(f"Apple Ads answer of {what}: no result")
    result = answer.get("result")
    if result is not None and not isinstance(result, Mapping):
        raise BadResponse(f"Apple Ads answer of {what}: result is not an object")
    rows = (result or {}).get("rows") or []
    if not isinstance(rows, list) or not all(isinstance(r, Mapping) for r in rows):
        raise BadResponse(f"Apple Ads answer of {what}: result.rows is not a list of objects")
    pagination = answer.get("pagination")
    total = pagination.get("totalCount") if isinstance(pagination, Mapping) else None
    if not isinstance(total, int) or isinstance(total, bool):
        total = None
    return list(rows), total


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
    """One raw stream read by a synchronous paged query of ``path`` per window (``result.rows``)."""

    name: str
    path: str
    schema: pa.Schema
    request: Callable[[date, date], dict[str, Any]]
    """The query's body for ``[start, end]`` without filters and pagination."""
    parse: Callable[[Mapping[str, Any], Account], list[Row]]
    sort: tuple[str, ...]
    max_days: int
    per: str | None = None
    """``campaign``: one query per campaign (a ``campaignId`` filter); ``app``: one query for the apps the
    campaigns promote (a ``promotedObjectId`` filter); None: one query for the ad account."""
    utc: bool = False
    """Apple reports the stream's days in UTC (not in the ad account's time zone)."""

    def body(
        self,
        start: date,
        end: date,
        offset: int,
        page_size: int = PAGE_LIMIT,
        filters: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        body = self.request(start, end)
        if filters:
            body["filters"] = [dict(f) for f in filters]
        body["pagination"] = {"offset": offset, "pageSize": page_size}
        return body

    def rows(self, results: Sequence[Mapping[str, Any]], account: Account) -> list[Row]:
        out = [row for result in results for row in self.parse(result, account)]
        out.sort(key=lambda r: tuple("" if r[k] is None else str(r[k]) for k in self.sort))
        return out


def time_range(start: date, end: date, zone: str, granularity: str | None = "DAILY") -> dict[str, str]:
    out = {"start": start.isoformat(), "end": end.isoformat(), "timeZone": zone}
    if granularity is not None:
        out["granularity"] = granularity
    return out


def _report_request(sort: Sequence[str]) -> Callable[[date, date], dict[str, Any]]:
    def request(start: date, end: date) -> dict[str, Any]:
        body: dict[str, Any] = {
            "timeRange": time_range(start, end, "ORTZ"),
            "groupBy": ["countryOrRegion"],
        }
        if sort:
            body["sorting"] = [{"field": f, "order": ASC} for f in sort]
        return body

    return request


def campaigns_request(start: date, end: date, zone: str) -> dict[str, Any]:
    """The campaign report of ``[start, end]`` without days or countries: one row per campaign with metrics in
    the window (its ``id`` and ``promotedObjectId``, which the search term and impression share queries
    need)."""
    return {"timeRange": time_range(start, end, zone, None), "sorting": [{"field": "id", "order": ASC}]}


def _days(row: Mapping[str, Any]) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    """A report row's metadata and its days with metrics: an entry with only its ``date`` is a day Apple
    reports nothing for, not a raw row."""
    metadata = row.get("metadata")
    if not isinstance(metadata, Mapping):
        raise BadResponse("an Apple Ads report row without metadata")
    days = row.get("granularMetrics") or []
    if not isinstance(days, list) or not all(isinstance(d, Mapping) for d in days):
        raise BadResponse("an Apple Ads report row's granularMetrics is not a list of days")
    return metadata, [d for d in days if set(d) - {"date"}]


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
    campaign = required(metadata, "id")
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
    _report_request(["id"]),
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
    keyword = metadata.get("keyword") or {}
    if not isinstance(keyword, Mapping):
        raise BadResponse("an Apple Ads search term row's keyword is not an object")
    base = {
        "campaign_id": required(metadata, "campaignId"),
        "adgroup_id": required(metadata, "adGroupId"),
        "keyword_id": text(keyword, "id"),
        "keyword": text(keyword, "text"),
        "match_type": text(keyword, "matchType"),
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
    _report_request(()),  # Apple refuses an ``id`` sort on search terms
    _search_terms,
    ("source_date", "campaign_id", "adgroup_id", "keyword_id", "search_term_text", "country_reported"),
    REPORT_MAX_DAYS,
    per="campaign",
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


IMPRESSION_SHARE_TYPE: Final = "FIRST_SLOT"
"""Apple's default: the share of the first ad position (``ALL_SLOTS`` would aggregate every position)."""


def _impression_share_request(start: date, end: date) -> dict[str, Any]:
    return {
        "timeRange": time_range(start, end, "UTC"),
        "sorting": [{"field": "day", "order": ASC}, {"field": "searchTerm", "order": ASC}],
        "options": {"impressionShareReportType": IMPRESSION_SHARE_TYPE},
    }


def _share(item: Mapping[str, Any], key: str) -> Decimal | None:
    value = item.get(key)
    return None if value is None or value == "" else number(value, key)


def _impression_share(item: Mapping[str, Any], account: Account) -> list[Row]:
    reported = text(item, "countryOrRegion")
    return [
        {
            "source_date": day_of(item.get("day"), "day"),
            "source_tz": "UTC",
            "adam_id": required(item, "promotedObjectId"),
            "app_name": text(item, "appName"),
            "country": country(reported),
            "country_reported": reported,
            "search_term": text(item, "searchTerm"),
            "share_low": _share(item, "lowImpressionShare"),
            "share_high": _share(item, "highImpressionShare"),
            "rank": text(item, "rank"),
            "search_popularity": count(item, "searchPopularity1to5", absent=None),
        }
    ]


IMPRESSION_SHARE: Final = ReportStream(
    "impression_share",
    "insights/apps/impression-share/query",
    IMPRESSION_SHARE_SCHEMA,
    _impression_share_request,
    _impression_share,
    ("source_date", "adam_id", "country_reported", "search_term"),
    IMPRESSION_SHARE_MAX_DAYS,
    per="app",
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
"""The raw ``search_term_popularity`` pull: Apple's rank in genre (``rank``) and popularity of a search term
per country, genre and week (``source_date`` = the week's first day, a Sunday, and ``period_end`` its
Saturday, UTC)."""

POPULARITY_PATH: Final = "insights/apps/search-term-popularity/query"
POPULARITY_GRANULARITY: Final = "WEEKLY_SUN_SAT"
POPULARITY_FIELDS: Final = ("rankInGenre", "searchPopularity1to100", "searchPopularity1to5")
"""The optional fields asked for (Apple answers only the dimensions without them)."""


def popularity_weeks(start: date, end: date) -> list[date]:
    """The Sundays of ``[start, end]``: Apple labels a week by its first day, a Sunday (the owner's account
    answered the week of 2026-10-25 on 2026-11-05, so the label is the start, not the Sunday after it)."""
    first = start + timedelta(days=(6 - start.weekday()) % 7)
    return [first + timedelta(weeks=n) for n in range(((end - first).days // 7) + 1)] if first <= end else []


def popularity_body(country_code: str, week: date, offset: int, page_size: int) -> dict[str, Any]:
    """One country's week (``timeRange`` Sunday to Saturday), sorted by genre and rank in genre."""
    return {
        "fields": list(POPULARITY_FIELDS),
        "filters": [condition("countryOrRegion", "EQUALS", [country_code])],
        "timeRange": time_range(week, week + timedelta(days=6), "UTC", POPULARITY_GRANULARITY),
        "sorting": [{"field": "genre", "order": ASC}, {"field": "rankInGenre", "order": ASC}],
        "pagination": {"offset": offset, "pageSize": page_size},
    }


def popularity_rows(results: Sequence[Mapping[str, Any]]) -> list[Row]:
    out = []
    for item in results:
        reported = text(item, "countryOrRegion")
        week = day_of(item.get("week"), "week")
        out.append(
            {
                "source_date": week,
                "period_end": week + timedelta(days=6),
                "source_tz": "UTC",
                "granularity": POPULARITY_GRANULARITY,
                "country": country(reported),
                "country_reported": reported,
                "genre": text(item, "genre"),
                "search_term": required(item, "searchTerm"),
                "rank": count(item, "rankInGenre", absent=None),
                "popularity_1_5": count(item, "searchPopularity1to5", absent=None),
                "popularity_1_100": count(item, "searchPopularity1to100", absent=None),
            }
        )
    out.sort(
        key=lambda r: (r["source_date"], r["country_reported"] or "", r["genre"] or "", r["search_term"])
    )
    return out


REPORT_STREAMS: Final = (CAMPAIGN_COUNTRY_DAILY, SEARCH_TERMS_DAILY, IMPRESSION_SHARE)
