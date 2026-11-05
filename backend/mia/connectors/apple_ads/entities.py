# SPDX-License-Identifier: AGPL-3.0-only

"""Entities and change history of C-10 Apple Ads (docs/connectors/apple-ads.md).

- **Snapshots** (``campaigns``, ``adgroups``, ``keywords``): the paged ``POST /v1/<entity>/query`` lists of
  the ad account (``X-AP-Context``; ``GET /v1/campaigns`` is HTTP 404 on the real Platform API, P11.20),
  keywords one query per ad group (an ``adGroupId`` filter), one full snapshot a day and after every write
  (``keyed_upsert``) with the fields the write actions touch: status, budgets, countries or regions, bid
  strategy, default bid, CPA goal, Search Match, keyword bids. Amounts are Apple's ``{amount, currency}``
  objects as ``DECIMAL(38,9)`` with their currency (V-04). ``config_json`` keeps every field as Apple
  returned it. ``promoted_app_ref`` is the campaign's ``adamId`` (V-07).
- **Audit history** (``audit_history``): Apple's change history of the ad account (kept for 6 months),
  read by day windows in the ad account's time zone. One raw row per change and changed field (a change
  without listed fields is one row with ``field`` NULL); a value that is not a string is kept as compact
  JSON. ``effective_at`` is UTC, ``source_date`` its day in the ad account's time zone.

**Entity queries** (P11.20, the shape of the owner's real account): the body carries ``filters`` (``{field,
operator, values}``), ``sorting`` (``{field, sortOrder}``) and ``pagination: {offset, pageSize,
fetchTotalCount}``; the answer is wrapped in ``result`` (the page's objects) with ``pagination`` (the total in
``totalCount``). ``query_page`` also takes the objects under ``result.data``/``result.items`` and the total
under ``totalResults`` or inside ``result``: the exact page keys were not in the probe.
"""

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from mia.connectors.apple_ads.reports import (
    Account,
    as_json,
    country,
    money,
    required,
    schema_of,
    text,
)
from mia.connectors.base import BadResponse

_DECIMAL: Final = pa.decimal128(38, 9)
TS: Final = pa.timestamp("us", tz="UTC")
AUDIT_STREAM: Final = "audit_history"
AUDIT_PATH: Final = "audit/changes/query"
QUERY: Final = "query"
QUERY_PAGE: Final = 1000
"""Objects asked per entity query page."""
EQUALS: Final = "EQUALS"
NEGATIVES_ENTITY: Final = "negative-keywords"

Row = dict[str, Any]


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise BadResponse(f"the ad account time zone {name!r} is not an IANA time zone") from None


def apple_time(value: object, what: str) -> datetime | None:
    """Apple's ISO 8601 time (``2026-01-05T18:15:00.000``, UTC when it has no offset) → UTC."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise BadResponse(f"{what} is not a time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise BadResponse(f"{what} {value!r} is not an ISO 8601 time") from None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def _flag(row: Mapping[str, Any], key: str) -> bool | None:
    value = row.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise BadResponse(f"{key} is not true or false")
    return value


def countries_of(row: Mapping[str, Any], key: str = "countriesOrRegions") -> list[str]:
    values = row.get(key) or []
    if not isinstance(values, list) or not all(isinstance(c, str) for c in values):
        raise BadResponse(f"{key} is not a list of country codes")
    return sorted({c for c in (country(v) for v in values) if c is not None})


# --- entity queries ------------------------------------------------------------------------------------

Filter = tuple[str, str, Sequence[object]]
"""``(field, operator, values)`` of an entity query: ``("adGroupId", "EQUALS", [1200000001])``."""


def query_path(entity: str) -> str:
    """``campaigns`` → ``campaigns/query`` (``POST /v1/<entity>/query``)."""
    return f"{entity}/{QUERY}"


def id_value(value: str) -> int | str:
    """An Apple ID as Apple sends it: a number when it is all digits."""
    return int(value) if value.isdigit() else value


def query_body(
    offset: int, page_size: int, filters: Sequence[Filter] = (), sort: str = "id"
) -> dict[str, Any]:
    """One page of an entity query: filters, a stable ascending sort and the page."""
    return {
        "filters": [{"field": f, "operator": op, "values": list(values)} for f, op, values in filters],
        "sorting": [{"field": sort, "sortOrder": "ASCENDING"}],
        "pagination": {"offset": offset, "pageSize": page_size, "fetchTotalCount": True},
    }


def _total(node: object) -> int | None:
    if not isinstance(node, Mapping):
        return None
    for key in ("totalCount", "totalResults"):
        value = node.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def query_page(answer: Mapping[str, Any], what: str) -> tuple[list[Mapping[str, Any]], int | None]:
    """The objects of one entity query answer (``result``) and the total Apple reports, if any."""
    if "result" not in answer:
        raise BadResponse(f"Apple Ads answer of {what}: no result")
    result = answer.get("result")
    total = _total(answer.get("pagination"))
    if result is None:
        found: object = []
    elif isinstance(result, Mapping):
        found = next((result[k] for k in ("data", "items") if k in result), None)
        for node in (result.get("pagination"), result):
            total = _total(node) if total is None else total
    else:
        found = result
    if found is None:
        found = []
    if not isinstance(found, list) or not all(isinstance(r, Mapping) for r in found):
        raise BadResponse(f"Apple Ads answer of {what}: result is not a list of objects")
    return list(found), total


# --- snapshot streams -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EntityStream:
    """One entity list of the ad account read as a full snapshot (``keyed_upsert`` on ``key``); ``entity``
    is the query's ``POST /v1/<entity>/query``, ``per_adgroup`` queries it once per ad group."""

    name: str
    entity: str
    schema: pa.Schema
    parse: Callable[[Mapping[str, Any], Account], Row]
    key: str
    per_adgroup: bool = False

    @property
    def path(self) -> str:
        return query_path(self.entity)

    def rows(self, results: Sequence[Mapping[str, Any]], account: Account) -> list[Row]:
        out: dict[str, Row] = {}
        for result in results:
            row = self.parse(result, account)
            out[row[self.key]] = row  # a page boundary that moved repeats an entity: keep it once
        return [out[k] for k in sorted(out)]


def _common(result: Mapping[str, Any]) -> Row:
    return {
        "status": text(result, "status"),
        "deleted": _flag(result, "deleted"),
        "modified_at": apple_time(result.get("modificationTime"), "modificationTime"),
        "config_json": as_json(result),
    }


CAMPAIGNS_SCHEMA: Final = schema_of(
    [
        ("campaign_id", pa.string(), False),
        ("campaign_name", pa.string(), True),
        ("status", pa.string(), True),
        ("serving_status", pa.string(), True),
        ("display_status", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("lifetime_budget", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("countries_json", pa.string(), False),
        ("ad_channel_type", pa.string(), True),
        ("supply_sources_json", pa.string(), True),
        ("billing_event", pa.string(), True),
        ("payment_model", pa.string(), True),
        ("start_time", TS, True),
        ("end_time", TS, True),
        ("deleted", pa.bool_(), True),
        ("modified_at", TS, True),
        ("config_json", pa.string(), False),
    ]
)


def _campaign(result: Mapping[str, Any], account: Account) -> Row:
    daily, daily_currency = money(result, "dailyBudgetAmount")
    total, total_currency = money(result, "budgetAmount")
    sources = result.get("supplySources")
    return {
        "campaign_id": required(result, "id"),
        "campaign_name": text(result, "name"),
        "serving_status": text(result, "servingStatus"),
        "display_status": text(result, "displayStatus"),
        "promoted_app_ref": text(result, "adamId"),
        "daily_budget": daily,
        "lifetime_budget": total,
        "currency": daily_currency or total_currency or account.currency,
        "countries_json": as_json(countries_of(result)),
        "ad_channel_type": text(result, "adChannelType"),
        "supply_sources_json": None if sources is None else as_json(sources),
        "billing_event": text(result, "billingEvent"),
        "payment_model": text(result, "paymentModel"),
        "start_time": apple_time(result.get("startTime"), "startTime"),
        "end_time": apple_time(result.get("endTime"), "endTime"),
        **_common(result),
    }


ADGROUPS_SCHEMA: Final = schema_of(
    [
        ("adgroup_id", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("adgroup_name", pa.string(), True),
        ("status", pa.string(), True),
        ("serving_status", pa.string(), True),
        ("display_status", pa.string(), True),
        ("bid_strategy", pa.string(), True),
        ("default_bid", _DECIMAL, True),
        ("cpa_goal", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("search_match", pa.bool_(), True),
        ("pricing_model", pa.string(), True),
        ("targeting_json", pa.string(), True),
        ("start_time", TS, True),
        ("end_time", TS, True),
        ("deleted", pa.bool_(), True),
        ("modified_at", TS, True),
        ("config_json", pa.string(), False),
    ]
)


def _adgroup(result: Mapping[str, Any], account: Account) -> Row:
    bid, bid_currency = money(result, "defaultBidAmount")
    goal, goal_currency = money(result, "cpaGoal")
    targeting = result.get("targetingDimensions")
    return {
        "adgroup_id": required(result, "id"),
        "campaign_id": required(result, "campaignId"),
        "adgroup_name": text(result, "name"),
        "serving_status": text(result, "servingStatus"),
        "display_status": text(result, "displayStatus"),
        "bid_strategy": text(result, "bidStrategy"),
        "default_bid": bid,
        "cpa_goal": goal,
        "currency": bid_currency or goal_currency or account.currency,
        "search_match": _flag(result, "automatedKeywordsOptIn"),
        "pricing_model": text(result, "pricingModel"),
        "targeting_json": None if targeting is None else as_json(targeting),
        "start_time": apple_time(result.get("startTime"), "startTime"),
        "end_time": apple_time(result.get("endTime"), "endTime"),
        **_common(result),
    }


KEYWORDS_SCHEMA: Final = schema_of(
    [
        ("keyword_id", pa.string(), False),
        ("adgroup_id", pa.string(), False),
        ("campaign_id", pa.string(), True),
        ("text", pa.string(), True),
        ("match_type", pa.string(), True),
        ("status", pa.string(), True),
        ("bid", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("deleted", pa.bool_(), True),
        ("modified_at", TS, True),
        ("config_json", pa.string(), False),
    ]
)


def _keyword(result: Mapping[str, Any], account: Account) -> Row:
    bid, currency = money(result, "bidAmount")
    return {
        "keyword_id": required(result, "id"),
        "adgroup_id": required(result, "adGroupId"),
        "campaign_id": text(result, "campaignId"),
        "text": text(result, "text"),
        "match_type": text(result, "matchType"),
        "bid": bid,
        "currency": currency or (account.currency if bid is not None else None),
        **_common(result),
    }


CAMPAIGNS: Final = EntityStream("campaigns", "campaigns", CAMPAIGNS_SCHEMA, _campaign, "campaign_id")
ADGROUPS: Final = EntityStream("adgroups", "adgroups", ADGROUPS_SCHEMA, _adgroup, "adgroup_id")
KEYWORDS: Final = EntityStream(
    "keywords", "keywords", KEYWORDS_SCHEMA, _keyword, "keyword_id", per_adgroup=True
)
ENTITY_STREAMS: Final = (CAMPAIGNS, ADGROUPS, KEYWORDS)


# --- audit history ----------------------------------------------------------------------------------------

AUDIT_SCHEMA: Final = schema_of(
    [
        ("change_id", pa.string(), False),
        ("effective_at", TS, False),
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("actor", pa.string(), True),
        ("actor_source", pa.string(), True),
        ("object_type", pa.string(), True),
        ("object_id", pa.string(), True),
        ("campaign_id", pa.string(), True),
        ("adgroup_id", pa.string(), True),
        ("operation", pa.string(), True),
        ("field", pa.string(), True),
        ("old_value", pa.string(), True),
        ("new_value", pa.string(), True),
    ]
)
"""The raw ``audit_history`` pull: one row per change and changed field of the ad account."""


def audit_body(since: datetime, until: datetime, offset: int, limit: int) -> dict[str, Any]:
    """The audit query of ``[since, until)`` (UTC instants)."""
    stamp = "%Y-%m-%dT%H:%M:%S.000Z"
    return {
        "startTime": since.astimezone(UTC).strftime(stamp),
        "endTime": until.astimezone(UTC).strftime(stamp),
        "selector": {
            "orderBy": [{"field": "eventTime", "sortOrder": "ASCENDING"}],
            "pagination": {"offset": offset, "limit": limit},
        },
    }


def _value(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else as_json(value)


def audit_rows(results: Sequence[Mapping[str, Any]], account: Account, start: date, end: date) -> list[Row]:
    """Raw rows of the changes whose account-time-zone day is in ``[start, end]``, each change once."""
    tz = zone(account.time_zone)
    out: dict[tuple[str, str], Row] = {}
    for item in results:
        effective = apple_time(item.get("eventTime"), "eventTime")
        if effective is None:
            raise BadResponse("an Apple Ads change without eventTime")
        day = effective.astimezone(tz).date()
        if not start <= day <= end:
            continue
        change_id = text(item, "id") or hashlib.sha256(as_json(item).encode()).hexdigest()[:32]
        changes = item.get("changes") or []
        if not isinstance(changes, list) or not all(isinstance(c, Mapping) for c in changes):
            raise BadResponse("an Apple Ads change's changes is not a list of objects")
        base = {
            "change_id": change_id,
            "effective_at": effective,
            "source_date": day,
            "source_tz": account.time_zone,
            "actor": text(item, "userEmail") or text(item, "userName"),
            "actor_source": text(item, "source"),
            "object_type": text(item, "objectType"),
            "object_id": text(item, "objectId"),
            "campaign_id": text(item, "campaignId"),
            "adgroup_id": text(item, "adGroupId"),
            "operation": text(item, "action"),
        }
        for change in changes or [{}]:
            field = text(change, "field") if change else None
            out[(change_id, field or "")] = {
                **base,
                "field": field,
                "old_value": _value(change.get("oldValue")) if change else None,
                "new_value": _value(change.get("newValue")) if change else None,
            }
    return sorted(out.values(), key=lambda r: (r["effective_at"], r["change_id"], r["field"] or ""))
