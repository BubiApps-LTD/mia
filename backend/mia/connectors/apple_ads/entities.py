# SPDX-License-Identifier: AGPL-3.0-only

"""Entities and change history of C-10 Apple Ads (docs/connectors/apple-ads.md).

- **Snapshots** (``campaigns``, ``adgroups``, ``keywords``): the paged ``POST /v1/<entity>/query`` lists of
  the ad account (``X-AP-Context``; ``GET /v1/campaigns`` is HTTP 404 on the real Platform API, P11.20),
  keywords one query per ad group (an ``adGroupId`` filter), one full snapshot a day and after every write
  (``keyed_upsert``) with the fields the write actions touch: status, budgets, countries or regions, bid
  strategy, default bid, CPA goal, Search Match, keyword bids. Amounts are Apple's ``{amount, currency}``
  objects as ``DECIMAL(38,9)`` with their currency (V-04). ``config_json`` keeps every field as Apple
  returned it. ``promoted_app_ref`` is the campaign's ``promotedObjectId`` (V-07). The fields are read on
  the shape the owner's real account answered (P11.25): a campaign's ``promotedObjectId``, ``dailyBudget``
  (``{value: {amount, currency}}``) and ``targeting.countryOrRegion`` (its ``include`` list), an ad group's
  ``bidStrategy`` object (``bidStrategyType``, ``bidStrategyGoal``, ``bid``), a keyword's ``bid``; the
  legacy ``adamId``, ``dailyBudgetAmount``, ``countriesOrRegions``, ``defaultBidAmount`` and ``bidAmount``
  are read only when the new field is absent.
- **Audit history** (``audit_history``, P11.22 the shape the owner's real account answered): Apple's change
  history of the ad account, read by day windows in the ad account's time zone. ``POST
  /v1/change-history/query`` takes an ``eventTime`` ``BETWEEN`` filter (UTC instants, both ends inclusive, at
  most 183 days back) and an ``entityType`` filter (required; the types of one domain only, so MIA asks the
  campaign domain: ``AUDIT_ENTITY_TYPES``) and answers one event per transaction and entity type in
  ``result`` (``eventTime`` UTC without an offset, ``eventType``, ``userType``, ``modifiedBy`` — a user ID,
  no e-mail —, ``metas[]`` with each changed object's ``detailId`` and current ``meta``) with
  ``pagination.totalCount``. The changed fields come only from ``GET /v1/change-history/<detailId>``
  (``result[].details[].changes[]``: ``field``, ``oldValues``, ``newValues``). One raw row per changed object
  and field (an object without listed fields is one row with ``field`` NULL); a single value is kept as
  Apple wrote it, several as a compact JSON list. ``effective_at`` is UTC, ``source_date`` its day in the ad
  account's time zone.

**Entity queries** (P11.20, keys corrected by the P11.24 real-account probe): the body carries
``filters`` (``{field, operator, value: [...]}``; ``IS_NULL`` without a value), ``sorting`` (``{field, order:
ASC}``; Apple refuses ``sortOrder`` and ``values`` with HTTP 400 ``REQUEST_UNRECOGNIZED_PROPERTY``) and
``pagination: {offset, pageSize, fetchTotalCount}``; ``negative-keywords/query`` needs an ``adGroupId``
condition. The answer is wrapped in ``result`` (the page's objects) with ``pagination`` (the total in
``totalCount``). ``query_page`` also takes the objects under ``result.data``/``result.items`` and the total
under ``totalResults`` or inside ``result``: the exact page keys were not in the probe.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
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
AUDIT_PATH: Final = "change-history/query"
AUDIT_DETAIL_PATH: Final = "change-history"
AUDIT_ENTITY_TYPES: Final = (
    "CAMPAIGN", "ADGROUP", "KEYWORD", "NEGATIVEKEYWORD", "AD", "CREATIVE", "PRODUCTPAGE", "ADACCOUNT"
)  # fmt: skip
"""The campaign domain's change types: Apple refuses a filter whose types cross domains (budget orders,
users and the organization are other domains, outside the ad account's change history)."""
AUDIT_LOOKBACK_DAYS: Final = 183
"""Apple refuses an ``eventTime`` start further back than this (HTTP 400)."""
_DETAIL_ID: Final = re.compile(r"\A[A-Za-z]+\.[0-9]+\.[A-Za-z0-9-]+\Z")
QUERY: Final = "query"
QUERY_PAGE: Final = 1000
"""Objects asked per entity query page."""
EQUALS: Final = "EQUALS"
IS_NULL: Final = "IS_NULL"
"""A condition without a value: ``("adGroupId", IS_NULL, ())`` asks for campaign-level negative keywords."""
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


def _codes(values: object, what: str) -> list[str]:
    values = values or []
    if not isinstance(values, list) or not all(isinstance(c, str) for c in values):
        raise BadResponse(f"{what} is not a list of country codes")
    return sorted({c for c in (country(v) for v in values) if c is not None})


def countries_of(row: Mapping[str, Any]) -> list[str]:
    """A campaign's countries or regions: ``targeting.countryOrRegion`` (the P11.24 probe; its ``include``
    list, or the list itself), else the legacy ``countriesOrRegions``."""
    targeting = row.get("targeting")
    if targeting is not None:
        if not isinstance(targeting, Mapping):
            raise BadResponse("targeting is not an object")
        found = targeting.get("countryOrRegion")
        if isinstance(found, Mapping):
            key = next((k for k in ("include", "included") if k in found), "include")
            return _codes(found.get(key), f"targeting.countryOrRegion.{key}")
        if found is not None:
            return _codes(found, "targeting.countryOrRegion")
    return _codes(row.get("countriesOrRegions"), "countriesOrRegions")


def amount_of(row: Mapping[str, Any], key: str) -> tuple[Decimal | None, str | None]:
    """An amount Apple nests as ``{amount, currency}`` or ``{value: {amount, currency}}`` (a campaign's
    ``dailyBudget``); (None, None) when absent."""
    node = row.get(key)
    if isinstance(node, Mapping) and "amount" not in node and "value" in node:
        value = node.get("value")
        if value is not None and not isinstance(value, Mapping):
            raise BadResponse(f"{key}.value is not an amount object")
        return money({key: value}, key)
    return money(row, key)


def _first_amount(row: Mapping[str, Any], *keys: str) -> tuple[Decimal | None, str | None]:
    for key in keys:
        if row.get(key) is not None:
            return amount_of(row, key)
    return None, None


def promoted_app(result: Mapping[str, Any]) -> str | None:
    """The app a campaign promotes: ``promotedObjectId`` (the probed shape), else the legacy ``adamId``."""
    return text(result, "promotedObjectId") or text(result, "adamId")


def daily_budget(result: Mapping[str, Any]) -> tuple[Decimal | None, str | None]:
    """A campaign's daily budget: ``dailyBudget`` (``.value``), else the legacy ``dailyBudgetAmount``."""
    return _first_amount(result, "dailyBudget", "dailyBudgetAmount")


def _strategy(result: Mapping[str, Any]) -> Mapping[str, Any]:
    node = result.get("bidStrategy")
    return node if isinstance(node, Mapping) else {}


def bid_strategy(result: Mapping[str, Any] | None) -> str | None:
    """An ad group's bid strategy: ``bidStrategy.bidStrategyType``, or ``bidStrategy`` when it is a name."""
    if result is None:
        return None
    if isinstance(result.get("bidStrategy"), Mapping):
        return text(_strategy(result), "bidStrategyType")
    return text(result, "bidStrategy")


def default_bid(result: Mapping[str, Any]) -> tuple[Decimal | None, str | None]:
    """An ad group's default bid: ``bidStrategy.bid``, else the legacy ``defaultBidAmount``."""
    strategy = _strategy(result)
    if strategy.get("bid") is not None:
        try:
            return amount_of(strategy, "bid")
        except BadResponse:
            raise BadResponse("bidStrategy.bid is not an amount object") from None
    return amount_of(result, "defaultBidAmount")


def cpa_goal(result: Mapping[str, Any]) -> tuple[Decimal | None, str | None]:
    """An ad group's CPA goal: ``bidStrategy.bidStrategyGoal`` when it is an amount, else ``cpaGoal``."""
    goal = _strategy(result).get("bidStrategyGoal")
    if isinstance(goal, Mapping) and ("amount" in goal or isinstance(goal.get("value"), Mapping)):
        return amount_of(_strategy(result), "bidStrategyGoal")
    return amount_of(result, "cpaGoal")


def keyword_bid(result: Mapping[str, Any]) -> tuple[Decimal | None, str | None]:
    """A keyword's own bid: ``bid`` (the probed shape), else the legacy ``bidAmount``."""
    return _first_amount(result, "bid", "bidAmount")


# --- entity queries ------------------------------------------------------------------------------------

Filter = tuple[str, str, Sequence[object]]
"""``(field, operator, values)`` of an entity query: ``("adGroupId", "EQUALS", [1200000001])``."""


def condition(field: str, operator: str, values: Sequence[object]) -> dict[str, Any]:
    """One entity query filter ``{field, operator, value: [...]}``; ``IS_NULL`` carries no value."""
    found: dict[str, Any] = {"field": field, "operator": operator}
    if operator != IS_NULL:
        found["value"] = list(values)
    return found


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
        "filters": [condition(f, op, values) for f, op, values in filters],
        "sorting": [{"field": sort, "order": "ASC"}],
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
    daily, daily_currency = daily_budget(result)
    total, total_currency = money(result, "budgetAmount")
    sources = result.get("supplySources")
    return {
        "campaign_id": required(result, "id"),
        "campaign_name": text(result, "name"),
        "serving_status": text(result, "servingStatus"),
        "display_status": text(result, "displayStatus"),
        "promoted_app_ref": promoted_app(result),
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
    bid, bid_currency = default_bid(result)
    goal, goal_currency = cpa_goal(result)
    targeting = result.get("targetingDimensions")
    return {
        "adgroup_id": required(result, "id"),
        "campaign_id": required(result, "campaignId"),
        "adgroup_name": text(result, "name"),
        "serving_status": text(result, "servingStatus"),
        "display_status": text(result, "displayStatus"),
        "bid_strategy": bid_strategy(result),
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
    bid, currency = keyword_bid(result)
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


def audit_body(since: datetime, until: datetime, offset: int, size: int) -> dict[str, Any]:
    """The change history query of ``[since, until)`` (UTC instants; Apple's ``BETWEEN`` includes both ends,
    so the last millisecond before ``until`` closes it), oldest change first."""
    last = until.astimezone(UTC) - timedelta(milliseconds=1)
    return {
        "filters": [
            {"field": "eventTime", "operator": "BETWEEN", "value": [_stamp(since), _stamp(last)]},
            {"field": "entityType", "operator": "IN", "value": list(AUDIT_ENTITY_TYPES)},
        ],
        "sorting": [{"field": "eventTime", "order": "ASC"}],
        "pagination": {"offset": offset, "pageSize": size},
    }


def _stamp(moment: datetime) -> str:
    utc = moment.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def detail_path(detail_id: str) -> str:
    """``GET /v1/change-history/<detailId>``: the ID comes from Apple's answer, so only its documented form
    (``<EntityType>.<id>.<transaction>``) is put into the path."""
    if not _DETAIL_ID.match(detail_id):
        raise BadResponse(f"an Apple Ads change with an unexpected detailId {detail_id[:80]!r}")
    return f"{AUDIT_DETAIL_PATH}/{detail_id}"


@dataclass(frozen=True, slots=True)
class AuditObject:
    """One changed object of a change history event: the event, its ``metas`` entry and its detail."""

    event: Mapping[str, Any]
    entry: Mapping[str, Any]
    detail: Mapping[str, Any]


def event_time(event: Mapping[str, Any]) -> datetime:
    effective = apple_time(event.get("eventTime"), "eventTime")
    if effective is None:
        raise BadResponse("an Apple Ads change without eventTime")
    return effective


def event_objects(event: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The ``metas`` entries of an event, each with its ``detailId``."""
    metas = event.get("metas") or []
    if not isinstance(metas, list) or not all(isinstance(m, Mapping) for m in metas):
        raise BadResponse("an Apple Ads change's metas is not a list of objects")
    for entry in metas:
        required(entry, "detailId")
    return metas


def change_detail(answer: Mapping[str, Any], detail_id: str) -> Mapping[str, Any]:
    """The detail of ``detail_id`` in a ``GET /v1/change-history/<detailId>`` answer (``result`` list)."""
    found, _ = query_page(answer, f"GET /{AUDIT_DETAIL_PATH}/{detail_id}")
    return next((d for d in found if text(d, "detailId") in (None, detail_id)), {})


def _values(value: object) -> str | None:
    """Apple's ``oldValues``/``newValues`` list: none → NULL, one → as written, several → a JSON list."""
    if value is None:
        return None
    if not isinstance(value, list):
        return value if isinstance(value, str) else as_json(value)
    if not value:
        return None
    if len(value) == 1:
        return value[0] if isinstance(value[0], str) else as_json(value[0])
    return as_json(value)


def _changes(detail: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    details = detail.get("details") or []
    if not isinstance(details, list) or not all(isinstance(d, Mapping) for d in details):
        raise BadResponse("an Apple Ads change detail's details is not a list of objects")
    for part in details:
        changes = part.get("changes") or []
        if not isinstance(changes, list) or not all(isinstance(c, Mapping) for c in changes):
            raise BadResponse("an Apple Ads change detail's changes is not a list of objects")
        out += changes
    return out


def _parent(meta: Mapping[str, Any], key: str) -> str | None:
    """A parent ID of the changed object; Apple writes ``adGroupId: "0"`` for a campaign-level object."""
    value = text(meta, key)
    return None if value in (None, "0") else value


def audit_rows(objects: Sequence[AuditObject], account: Account, start: date, end: date) -> list[Row]:
    """Raw rows of the changed objects whose account-time-zone day is in ``[start, end]``, one per changed
    field (each object of each transaction once); an object of another ad account is left out (U-09)."""
    tz = zone(account.time_zone)
    out: dict[tuple[str, str], Row] = {}
    for found in objects:
        effective = event_time(found.event)
        day = effective.astimezone(tz).date()
        if not start <= day <= end:
            continue
        meta = found.entry.get("meta")
        meta = meta if isinstance(meta, Mapping) else {}
        listed = found.detail.get("entityMetaData")
        listed = listed if isinstance(listed, Mapping) else {}
        owner = text(meta, "adAccountId") or text(listed, "adAccountId")
        if owner not in (None, account.account_id):
            continue
        entity_type = text(found.event, "entityType") or text(found.detail, "entityType")
        object_id = text(found.detail, "entityId") or (
            text(found.entry, entity_type) if entity_type else None
        )
        campaign = _parent(meta, "campaignId") or _parent(listed, "campaignId")
        adgroup = _parent(meta, "adGroupId") or _parent(listed, "adGroupId")
        kind = (entity_type or "").casefold()
        base = {
            "change_id": required(found.entry, "detailId"),
            "effective_at": effective,
            "source_date": day,
            "source_tz": account.time_zone,
            "actor": text(found.event, "modifiedBy"),
            "actor_source": text(found.event, "userType"),
            "object_type": entity_type,
            "object_id": object_id,
            "campaign_id": campaign or (object_id if kind == "campaign" else None),
            "adgroup_id": adgroup or (object_id if kind == "adgroup" else None),
            "operation": text(found.event, "eventType"),
        }
        for change in _changes(found.detail) or [{}]:
            field = text(change, "field") if change else None
            out[(str(base["change_id"]), field or "")] = {
                **base,
                "field": field,
                "old_value": _values(change.get("oldValues")) if change else None,
                "new_value": _values(change.get("newValues")) if change else None,
            }
    return sorted(out.values(), key=lambda r: (r["effective_at"], r["change_id"], r["field"] or ""))
