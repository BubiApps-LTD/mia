# SPDX-License-Identifier: AGPL-3.0-only

"""Entities of C-11 TikTok Ads (docs/connectors/tiktok-ads.md): campaign, ad group and app snapshots, live
state.

- **Snapshots** (``campaigns``, ``adgroups``): every page of ``campaign/get/`` and ``adgroup/get/`` of the
  advertiser, one full snapshot a day (``keyed_upsert``). ``apps`` (P7.01): every page of ``app/list/``, the
  advertiser's apps with TikTok's ``app_id`` and the store keys TikTok reports for it (package name,
  download URL), so ``link.campaign_app`` can resolve a campaign's ``app_id`` to a registered app (V-07).
  ``config_json`` keeps every field TikTok returned, as returned; ``core.ad_campaigns`` and ``core.ad_sets``
  keep the newest snapshot.
- **Money:** TikTok gives budgets and bids as amounts in the advertiser currency (not in minor units):
  stored as ``DECIMAL(38,9)`` with the advertiser currency (V-04). ``budget_mode`` says what the budget is:
  ``BUDGET_MODE_DAY`` (and the dynamic daily mode) a daily budget, ``BUDGET_MODE_TOTAL`` a lifetime budget,
  ``BUDGET_MODE_INFINITE`` none (the budget is on the ad groups, or there is no limit).
- **Promoted app** (V-07): the ``app_id`` TikTok reports on the ad group; a campaign carries the one
  ``app_id`` of its ad groups (or its own when TikTok reports one), never a guess when they differ.
- **Times:** ``create_time``/``modify_time`` are UTC ``YYYY-MM-DD HH:MM:SS``.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.tiktok_ads.reports import (
    Advertiser,
    as_json,
    optional_number,
    required,
    schema_of,
    text,
)

_DECIMAL: Final = pa.decimal128(38, 9)
TS: Final = pa.timestamp("us", tz="UTC")
DAILY_MODES: Final = frozenset({"BUDGET_MODE_DAY", "BUDGET_MODE_DYNAMIC_DAILY_BUDGET"})
TOTAL_MODES: Final = frozenset({"BUDGET_MODE_TOTAL"})
_TIME: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\Z")

CAMPAIGN_FIELDS: Final = (
    "campaign_id", "campaign_name", "advertiser_id", "objective_type", "campaign_type",
    "app_promotion_type", "budget_mode", "budget", "budget_optimize_on", "operation_status",
    "secondary_status", "is_smart_performance_campaign", "app_id", "create_time", "modify_time",
)  # fmt: skip
ADGROUP_FIELDS: Final = (
    "adgroup_id", "adgroup_name", "campaign_id", "advertiser_id", "operation_status", "secondary_status",
    "budget_mode", "budget", "bid_type", "bid_price", "conversion_bid_price", "deep_cpa_bid", "roas_bid",
    "optimization_goal", "optimization_event", "billing_event", "app_id", "location_ids",
    "placement_type", "create_time", "modify_time",
)  # fmt: skip
APP_FIELDS: Final = ("app_id", "app_name", "platform", "package_name", "download_url")
AD_FIELDS: Final = (
    "ad_id", "ad_name", "adgroup_id", "campaign_id", "advertiser_id", "operation_status",
    "secondary_status", "create_time", "modify_time",
)  # fmt: skip

Row = dict[str, Any]


def tiktok_time(value: object, what: str) -> datetime | None:
    """``2026-01-05 10:00:00`` (UTC) → an aware UTC time; None when absent."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _TIME.match(value):
        raise BadResponse(f"{what} {value!r} is not a YYYY-MM-DD HH:MM:SS time")
    try:
        return datetime.fromisoformat(value.replace(" ", "T")).replace(tzinfo=UTC)
    except ValueError:
        raise BadResponse(f"{what} {value!r} is not a calendar time") from None


def budgets(row: Mapping[str, Any]) -> tuple[Decimal | None, Decimal | None]:
    """(daily budget, lifetime budget) by ``budget_mode``; an unlimited mode has neither."""
    mode = text(row, "budget_mode")
    amount = optional_number(row, "budget")
    if amount is None or mode is None:
        return None, None
    if mode in DAILY_MODES:
        return amount, None
    if mode in TOTAL_MODES:
        return None, amount
    return None, None


def _flag(row: Mapping[str, Any], key: str) -> bool | None:
    value = row.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.upper() in ("ON", "TRUE", "OFF", "FALSE"):
        return value.upper() in ("ON", "TRUE")
    raise BadResponse(f"{key} is not a flag")


def location_ids(row: Mapping[str, Any]) -> list[str]:
    value = row.get("location_ids")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str | int) for v in value):
        raise BadResponse("location_ids is not a list of ids")
    return sorted({str(v) for v in value})


CAMPAIGNS_SCHEMA: Final = schema_of(
    [
        ("campaign_id", pa.string(), False),
        ("campaign_name", pa.string(), True),
        ("status", pa.string(), True),
        ("secondary_status", pa.string(), True),
        ("objective", pa.string(), True),
        ("app_promotion_type", pa.string(), True),
        ("budget_mode", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("lifetime_budget", _DECIMAL, True),
        ("budget_optimize_on", pa.bool_(), True),
        ("currency", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("created_at", TS, True),
        ("modified_at", TS, True),
        ("config_json", pa.string(), False),
    ]
)
ADGROUPS_SCHEMA: Final = schema_of(
    [
        ("adgroup_id", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("adgroup_name", pa.string(), True),
        ("status", pa.string(), True),
        ("secondary_status", pa.string(), True),
        ("budget_mode", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("lifetime_budget", _DECIMAL, True),
        ("bid_type", pa.string(), True),
        ("bid_amount", _DECIMAL, True),
        ("conversion_bid_price", _DECIMAL, True),
        ("deep_cpa_bid", _DECIMAL, True),
        ("roas_bid", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("optimization_goal", pa.string(), True),
        ("optimization_event", pa.string(), True),
        ("billing_event", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("location_ids_json", pa.string(), False),
        ("created_at", TS, True),
        ("modified_at", TS, True),
        ("config_json", pa.string(), False),
    ]
)


APPS_SCHEMA: Final = schema_of(
    [
        ("tiktok_app_id", pa.string(), False),
        ("app_name", pa.string(), True),
        ("platform", pa.string(), True),
        ("package_name", pa.string(), True),
        ("download_url", pa.string(), True),
        ("config_json", pa.string(), False),
    ]
)


def app_row(row: Mapping[str, Any], advertiser: Advertiser) -> Row:
    """One app of the advertiser as TikTok reports it; the store keys stay as reported (V-07)."""
    del advertiser  # an app has no money and no time zone
    return {
        "tiktok_app_id": required(row, "app_id"),
        "app_name": text(row, "app_name"),
        "platform": text(row, "platform"),
        "package_name": text(row, "package_name"),
        "download_url": text(row, "download_url"),
        "config_json": as_json(dict(row)),
    }


def _times(row: Mapping[str, Any]) -> Row:
    return {
        "created_at": tiktok_time(row.get("create_time"), "create_time"),
        "modified_at": tiktok_time(row.get("modify_time"), "modify_time"),
    }


def adgroup_row(row: Mapping[str, Any], advertiser: Advertiser) -> Row:
    daily, lifetime = budgets(row)
    return {
        "adgroup_id": required(row, "adgroup_id"),
        "campaign_id": required(row, "campaign_id"),
        "adgroup_name": text(row, "adgroup_name"),
        "status": text(row, "operation_status"),
        "secondary_status": text(row, "secondary_status"),
        "budget_mode": text(row, "budget_mode"),
        "daily_budget": daily,
        "lifetime_budget": lifetime,
        "bid_type": text(row, "bid_type"),
        "bid_amount": optional_number(row, "bid_price"),
        "conversion_bid_price": optional_number(row, "conversion_bid_price"),
        "deep_cpa_bid": optional_number(row, "deep_cpa_bid"),
        "roas_bid": optional_number(row, "roas_bid"),
        "currency": advertiser.currency,
        "optimization_goal": text(row, "optimization_goal"),
        "optimization_event": text(row, "optimization_event"),
        "billing_event": text(row, "billing_event"),
        "promoted_app_ref": text(row, "app_id"),
        "location_ids_json": as_json(location_ids(row)),
        **_times(row),
        "config_json": as_json(dict(row)),
    }


def campaign_apps(adgroups: Sequence[Mapping[str, Any]]) -> dict[str, set[str]]:
    """Campaign id → the ``app_id`` values its ad groups report."""
    out: dict[str, set[str]] = {}
    for group in adgroups:
        app = text(group, "app_id")
        out.setdefault(required(group, "campaign_id"), set())
        if app is not None:
            out[required(group, "campaign_id")].add(app)
    return out


def campaign_row(row: Mapping[str, Any], advertiser: Advertiser, apps: Mapping[str, set[str]]) -> Row:
    campaign_id = required(row, "campaign_id")
    daily, lifetime = budgets(row)
    own = text(row, "app_id")
    seen = apps.get(campaign_id, set())
    return {
        "campaign_id": campaign_id,
        "campaign_name": text(row, "campaign_name"),
        "status": text(row, "operation_status"),
        "secondary_status": text(row, "secondary_status"),
        "objective": text(row, "objective_type"),
        "app_promotion_type": text(row, "app_promotion_type"),
        "budget_mode": text(row, "budget_mode"),
        "daily_budget": daily,
        "lifetime_budget": lifetime,
        "budget_optimize_on": _flag(row, "budget_optimize_on"),
        "currency": advertiser.currency,
        "promoted_app_ref": own if own is not None else (next(iter(seen)) if len(seen) == 1 else None),
        **_times(row),
        "config_json": as_json(dict(row)),
    }


@dataclass(frozen=True, slots=True)
class EntityStream:
    """One daily full snapshot of an entity list of the advertiser."""

    name: str
    path: str
    fields: tuple[str, ...]
    key: str
    schema: pa.Schema


CAMPAIGNS: Final = EntityStream(
    "campaigns", "campaign/get/", CAMPAIGN_FIELDS, "campaign_id", CAMPAIGNS_SCHEMA
)
ADGROUPS: Final = EntityStream("adgroups", "adgroup/get/", ADGROUP_FIELDS, "adgroup_id", ADGROUPS_SCHEMA)
APPS: Final = EntityStream("apps", "app/list/", APP_FIELDS, "tiktok_app_id", APPS_SCHEMA)
ENTITY_STREAMS: Final = (CAMPAIGNS, ADGROUPS, APPS)

# --- live state ---------------------------------------------------------------------------------------------

ENTITY_TYPES: Final = ("campaign", "adgroup", "ad")
_ENTITY: Final = re.compile(r"\A(campaign|adgroup|ad)/(\d{1,25})\Z")
LIVE_READ: Final = {
    "campaign": ("campaign/get/", CAMPAIGN_FIELDS, "campaign_ids"),
    "adgroup": ("adgroup/get/", ADGROUP_FIELDS, "adgroup_ids"),
    "ad": ("ad/get/", AD_FIELDS, "ad_ids"),
}
"""Entity type → (list path, fields, filtering key)."""


def parse_entity(entity: str) -> tuple[str, str]:
    """``campaign/1``, ``adgroup/2`` or ``ad/3`` → (type, id); ``ValueError`` otherwise."""
    match = _ENTITY.match(entity.strip())
    if match is None:
        raise ValueError(f"entity {entity!r} is not campaign/<id>, adgroup/<id> or ad/<id>")
    return match.group(1), match.group(2)


COUNTRY_LEVEL: Final = "COUNTRY"
_ISO: Final = re.compile(r"\A[A-Z]{2}\Z")
CAMPAIGN_FACTS: Final = ("campaign_id", "budget_optimize_on", "objective_type")
"""What an ad group's live state carries of its campaign: the CBO flag (where the budget is) and the
objective (which countries ``tool/region/`` offers)."""


def country_locations(regions: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """ISO country code → TikTok ``location_id`` of the country-level rows of ``tool/region/``."""
    out: dict[str, str] = {}
    for region in regions:
        code = str(region.get("region_code") or "").strip().upper()
        location = region.get("location_id")
        if region.get("level") != COUNTRY_LEVEL or not _ISO.match(code) or location in (None, ""):
            continue
        if isinstance(location, bool) or not isinstance(location, str | int):
            raise BadResponse("tool/region/: location_id is not an id")
        out[code] = str(location)
    return dict(sorted(out.items()))


def entity_fields(
    kind: str,
    row: Mapping[str, Any],
    currency: str | None,
    campaign: Mapping[str, Any] | None = None,
    countries: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The live fields the TikTok write actions touch (status, budgets, bids, locations; P9.09). An ad group
    also carries its ``campaign``'s CBO flag (``campaign_budget_optimize_on``) and, from ``countries`` (ISO →
    location id, ``country_locations``), the ISO ``countries`` among its ``location_ids`` and the countries
    TikTok offers it (``country_locations``)."""
    base = {
        "status": text(row, "operation_status"),
        "secondary_status": text(row, "secondary_status"),
        "currency": currency,
    }
    if kind == "ad":
        return {
            "ad_id": required(row, "ad_id"),
            "adgroup_id": required(row, "adgroup_id"),
            "campaign_id": required(row, "campaign_id"),
            "name": text(row, "ad_name"),
            **base,
        }
    daily, lifetime = budgets(row)
    money = {"budget_mode": text(row, "budget_mode"), "daily_budget": daily, "lifetime_budget": lifetime}
    if kind == "campaign":
        return {
            "campaign_id": required(row, "campaign_id"),
            "name": text(row, "campaign_name"),
            **base,
            "objective": text(row, "objective_type"),
            **money,
            "budget_optimize_on": _flag(row, "budget_optimize_on"),
        }
    locations = location_ids(row)
    offered = dict(countries or {})
    return {
        "adgroup_id": required(row, "adgroup_id"),
        "campaign_id": required(row, "campaign_id"),
        "name": text(row, "adgroup_name"),
        **base,
        **money,
        "bid_type": text(row, "bid_type"),
        "bid_price": optional_number(row, "bid_price"),
        "conversion_bid_price": optional_number(row, "conversion_bid_price"),
        "deep_cpa_bid": optional_number(row, "deep_cpa_bid"),
        "roas_bid": optional_number(row, "roas_bid"),
        "location_ids": locations,
        "countries": sorted(code for code, location in offered.items() if location in set(locations)),
        "country_locations": offered,
        "campaign_budget_optimize_on": _flag(campaign or {}, "budget_optimize_on"),
    }
