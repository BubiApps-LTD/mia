# SPDX-License-Identifier: AGPL-3.0-only

"""Entities and change history of C-09 Meta Ads (docs/connectors/meta-ads.md, P4.11).

- **Snapshots** (``campaigns``, ``adsets``, ``ads``): the paged ``act_<id>/campaigns|adsets|ads`` edges with
  the fields the write actions touch and the Advantage+ facts (``smart_promotion_type``,
  ``advantage_state_info``), one full snapshot a day (``keyed_upsert``). ``hist.ad_entity_changes`` (P7.05)
  diffs them; ``core.ad_campaigns`` and ``core.ad_sets`` keep the newest. ``config_json`` keeps every field
  Meta returned, as returned.
- **Money:** Meta gives budgets and bids as integer strings in the currency's smallest unit ("offset"): the
  amount is that value divided by the currency's offset (``CURRENCY_OFFSETS``: 1 for currencies without
  minor units, else 100), stored as ``DECIMAL(38,9)`` with the account currency (V-04); the value as Meta
  sent it stays in ``config_json``. ``bid_constraints`` (e.g. the minimum ROAS floor) stays Meta's object,
  unscaled.
- **Activities** (``activities``): ``act_<id>/activities`` between two Unix times, paged. Meta gives an
  activity no id: ``activity_id`` is a hash of the activity as returned, so a re-read activity is the same
  row. ``event_time`` is UTC (``effective_at``); ``source_date`` is its day in the ad account's time zone.
  ``extra_data`` (a JSON string) carries ``old_value``/``new_value`` for most changes: a string as is,
  anything else as compact JSON; NULL when Meta names none.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from mia.connectors.base import BadResponse
from mia.connectors.meta_ads.insights import Account, as_json, number, required, schema_of, text

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")
TS: Final = pa.timestamp("us", tz="UTC")

CURRENCY_OFFSETS: Final = {
    c: 1 for c in ("CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND")
}
"""Meta's currencies without minor units (docs/marketing-api/currencies); every other one has 100."""
DEFAULT_OFFSET: Final = 100
ENTITY_PAGE_LIMIT: Final = 200
ACTIVITIES_STREAM: Final = "activities"

Row = dict[str, Any]


def offset(currency: str | None) -> int:
    return CURRENCY_OFFSETS.get((currency or "").upper(), DEFAULT_OFFSET)


def minor_amount(row: Mapping[str, Any], key: str, currency: str | None) -> Decimal | None:
    """A Meta budget or bid (an integer in the currency's smallest unit) as an amount in the currency."""
    value = row.get(key)
    if value is None or value == "":
        return None
    minor = number(value, key)
    if minor != minor.to_integral_value():
        raise BadResponse(f"{key} is not a whole number of the currency's smallest unit")
    return (minor / offset(currency)).quantize(_NANO)


def meta_time(value: object, what: str) -> datetime | None:
    """``2026-01-05T09:30:00-0800`` (Meta's ISO 8601 with offset) → UTC; None when absent."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise BadResponse(f"{what} is not a time")
    for pattern in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(value, pattern).astimezone(UTC)
        except ValueError:
            continue
    raise BadResponse(f"{what} {value!r} is not an ISO 8601 time with offset")


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise BadResponse(f"the ad account time zone {name!r} is not an IANA time zone") from None


def _object(row: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = row.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise BadResponse(f"{key} is not an object")
    return value


def _scalar(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, Mapping | list):
        raise BadResponse("a scalar field is an object")
    return str(value)


def promoted_app(row: Mapping[str, Any]) -> str | None:
    """The store URL Meta reports for the promoted app (``promoted_object.object_store_url``; V-07)."""
    return _scalar(_object(row, "promoted_object").get("object_store_url"))


def countries(targeting: Mapping[str, Any]) -> list[str]:
    geo = targeting.get("geo_locations")
    if geo is None:
        return []
    if not isinstance(geo, Mapping):
        raise BadResponse("targeting.geo_locations is not an object")
    values = geo.get("countries") or []
    if not isinstance(values, list) or not all(isinstance(c, str) for c in values):
        raise BadResponse("targeting.geo_locations.countries is not a list of country codes")
    return sorted({c.upper() for c in values})


# --- snapshot streams -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EntityStream:
    """One entity edge of the ad account read as a full snapshot (``keyed_upsert`` on ``key``)."""

    name: str
    edge: str
    fields: tuple[str, ...]
    schema: pa.Schema
    parse: Callable[[Mapping[str, Any], Account], Row]
    key: str

    def params(self) -> dict[str, str]:
        return {"fields": ",".join(self.fields), "limit": str(ENTITY_PAGE_LIMIT)}

    def rows(self, results: Sequence[Mapping[str, Any]], account: Account) -> list[Row]:
        out = {}
        for result in results:
            row = self.parse(result, account)
            out[row[self.key]] = row
        return [out[k] for k in sorted(out)]


def _common(result: Mapping[str, Any], account: Account) -> Row:
    return {
        "status": text(result, "status"),
        "effective_status": text(result, "effective_status"),
        "currency": account.currency,
        "source_tz": account.time_zone,
        "created_time": meta_time(result.get("created_time"), "created_time"),
        "updated_time": meta_time(result.get("updated_time"), "updated_time"),
        "config_json": as_json(dict(result)),
    }


CAMPAIGN_FIELDS: Final = (
    "id", "name", "account_id", "status", "effective_status", "configured_status", "objective",
    "buying_type", "bid_strategy", "daily_budget", "lifetime_budget", "spend_cap", "smart_promotion_type",
    "advantage_state_info", "promoted_object", "special_ad_categories", "is_skadnetwork_attribution",
    "start_time", "stop_time", "created_time", "updated_time",
)  # fmt: skip
CAMPAIGNS_SCHEMA: Final = schema_of(
    [
        ("campaign_id", pa.string(), False),
        ("campaign_name", pa.string(), True),
        ("status", pa.string(), True),
        ("effective_status", pa.string(), True),
        ("objective", pa.string(), True),
        ("buying_type", pa.string(), True),
        ("bid_strategy", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("lifetime_budget", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("smart_promotion_type", pa.string(), True),
        ("advantage_state", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("source_tz", pa.string(), True),
        ("created_time", TS, True),
        ("updated_time", TS, True),
        ("config_json", pa.string(), False),
    ]
)
"""The raw ``campaigns`` snapshot: one row per campaign of the ad account."""


def _campaign(result: Mapping[str, Any], account: Account) -> Row:
    return {
        "campaign_id": required(result, "id"),
        "campaign_name": text(result, "name"),
        "objective": text(result, "objective"),
        "buying_type": text(result, "buying_type"),
        "bid_strategy": text(result, "bid_strategy"),
        "daily_budget": minor_amount(result, "daily_budget", account.currency),
        "lifetime_budget": minor_amount(result, "lifetime_budget", account.currency),
        "smart_promotion_type": text(result, "smart_promotion_type"),
        "advantage_state": _scalar(_object(result, "advantage_state_info").get("advantage_state")),
        "promoted_app_ref": promoted_app(result),
        **_common(result, account),
    }


ADSET_FIELDS: Final = (
    "id", "name", "account_id", "campaign_id", "status", "effective_status", "configured_status",
    "daily_budget", "lifetime_budget", "bid_amount", "bid_strategy", "bid_constraints", "billing_event",
    "optimization_goal", "promoted_object", "attribution_spec", "targeting", "learning_stage_info",
    "start_time", "end_time", "created_time", "updated_time",
)  # fmt: skip
ADSETS_SCHEMA: Final = schema_of(
    [
        ("adset_id", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("adset_name", pa.string(), True),
        ("status", pa.string(), True),
        ("effective_status", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("lifetime_budget", _DECIMAL, True),
        ("bid_amount", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("bid_strategy", pa.string(), True),
        ("bid_constraints_json", pa.string(), True),
        ("billing_event", pa.string(), True),
        ("optimization_goal", pa.string(), True),
        ("optimization_event", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("application_id", pa.string(), True),
        ("countries_json", pa.string(), False),
        ("advantage_audience", pa.int64(), True),
        ("attribution_spec_json", pa.string(), True),
        ("learning_stage", pa.string(), True),
        ("targeting_json", pa.string(), True),
        ("source_tz", pa.string(), True),
        ("created_time", TS, True),
        ("updated_time", TS, True),
        ("config_json", pa.string(), False),
    ]
)
"""The raw ``adsets`` snapshot: one row per ad set with its budget, bid, targeting and optimization."""


def _int(value: object, what: str) -> int | None:
    if value is None or value == "":
        return None
    parsed = number(value, what)
    if parsed != parsed.to_integral_value():
        raise BadResponse(f"{what} is not a whole number")
    return int(parsed)


def _adset(result: Mapping[str, Any], account: Account) -> Row:
    targeting = _object(result, "targeting")
    promoted = _object(result, "promoted_object")
    automation = targeting.get("targeting_automation")
    attribution = result.get("attribution_spec")
    constraints = _object(result, "bid_constraints")
    return {
        "adset_id": required(result, "id"),
        "campaign_id": required(result, "campaign_id"),
        "adset_name": text(result, "name"),
        "daily_budget": minor_amount(result, "daily_budget", account.currency),
        "lifetime_budget": minor_amount(result, "lifetime_budget", account.currency),
        "bid_amount": minor_amount(result, "bid_amount", account.currency),
        "bid_strategy": text(result, "bid_strategy"),
        "bid_constraints_json": as_json(dict(constraints)) if constraints else None,
        "billing_event": text(result, "billing_event"),
        "optimization_goal": text(result, "optimization_goal"),
        "optimization_event": _scalar(promoted.get("custom_event_type")),
        "promoted_app_ref": promoted_app(result),
        "application_id": _scalar(promoted.get("application_id")),
        "countries_json": as_json(countries(targeting)),
        "advantage_audience": _int(
            automation.get("advantage_audience") if isinstance(automation, Mapping) else None,
            "advantage_audience",
        ),
        "attribution_spec_json": as_json(attribution) if attribution is not None else None,
        "learning_stage": _scalar(_object(result, "learning_stage_info").get("status")),
        "targeting_json": as_json(dict(targeting)) if targeting else None,
        **_common(result, account),
    }


AD_FIELDS: Final = (
    "id", "name", "account_id", "campaign_id", "adset_id", "status", "effective_status",
    "configured_status", "creative", "created_time", "updated_time",
)  # fmt: skip
ADS_SCHEMA: Final = schema_of(
    [
        ("ad_id", pa.string(), False),
        ("adset_id", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("ad_name", pa.string(), True),
        ("status", pa.string(), True),
        ("effective_status", pa.string(), True),
        ("creative_id", pa.string(), True),
        ("currency", pa.string(), True),
        ("source_tz", pa.string(), True),
        ("created_time", TS, True),
        ("updated_time", TS, True),
        ("config_json", pa.string(), False),
    ]
)
"""The raw ``ads`` snapshot: one row per ad with its creative reference."""


def _ad(result: Mapping[str, Any], account: Account) -> Row:
    return {
        "ad_id": required(result, "id"),
        "adset_id": required(result, "adset_id"),
        "campaign_id": required(result, "campaign_id"),
        "ad_name": text(result, "name"),
        "creative_id": _scalar(_object(result, "creative").get("id")),
        **_common(result, account),
    }


CAMPAIGNS: Final = EntityStream("campaigns", "campaigns", CAMPAIGN_FIELDS, CAMPAIGNS_SCHEMA, _campaign,
                                "campaign_id")  # fmt: skip
ADSETS: Final = EntityStream("adsets", "adsets", ADSET_FIELDS, ADSETS_SCHEMA, _adset, "adset_id")
ADS: Final = EntityStream("ads", "ads", AD_FIELDS, ADS_SCHEMA, _ad, "ad_id")
ENTITY_STREAMS: Final = (CAMPAIGNS, ADSETS, ADS)


# --- activities -------------------------------------------------------------------------------------------

ACTIVITY_FIELDS: Final = (
    "actor_id", "actor_name", "application_id", "application_name", "date_time_in_timezone",
    "event_time", "event_type", "extra_data", "object_id", "object_name", "object_type",
    "translated_event_type",
)  # fmt: skip
ACTIVITIES_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("activity_id", pa.string(), False),
        ("event_time", pa.string(), False),
        ("effective_at", TS, False),
        ("event_type", pa.string(), True),
        ("translated_event_type", pa.string(), True),
        ("object_type", pa.string(), True),
        ("object_id", pa.string(), True),
        ("object_name", pa.string(), True),
        ("actor_id", pa.string(), True),
        ("actor_name", pa.string(), True),
        ("application_id", pa.string(), True),
        ("application_name", pa.string(), True),
        ("old_value", pa.string(), True),
        ("new_value", pa.string(), True),
        ("extra_data", pa.string(), True),
    ]
)
"""The raw ``activities`` pull: one row per activity of the ad account (Meta's change log)."""


def activity_id(result: Mapping[str, Any]) -> str:
    """A stable id of an activity: Meta gives none, so the hash of the activity as returned."""
    return hashlib.sha256(as_json(dict(result)).encode("utf-8")).hexdigest()[:32]


def _value(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else as_json(value)


def extra_values(extra: object) -> tuple[str | None, str | None, str | None]:
    """``extra_data`` (a JSON string, sometimes an object) → (old value, new value, the raw text)."""
    if extra is None or extra == "":
        return None, None, None
    raw = extra if isinstance(extra, str) else as_json(extra)
    decoded: object = extra
    if isinstance(extra, str):
        try:
            decoded = json.loads(extra)
        except ValueError:
            return None, None, raw
    if not isinstance(decoded, Mapping):
        return None, None, raw
    return _value(decoded.get("old_value")), _value(decoded.get("new_value")), raw


def activity_row(result: Mapping[str, Any], account: Account) -> Row:
    when = required(result, "event_time")
    effective = meta_time(when, "event_time")
    if effective is None:  # pragma: no cover - required() refuses an empty time
        raise BadResponse("an activity without event_time")
    old, new, raw = extra_values(result.get("extra_data"))
    return {
        "source_date": effective.astimezone(zone(account.time_zone)).date(),
        "source_tz": account.time_zone,
        "activity_id": activity_id(result),
        "event_time": when,
        "effective_at": effective,
        "event_type": text(result, "event_type"),
        "translated_event_type": text(result, "translated_event_type"),
        "object_type": text(result, "object_type"),
        "object_id": text(result, "object_id"),
        "object_name": text(result, "object_name"),
        "actor_id": text(result, "actor_id"),
        "actor_name": text(result, "actor_name"),
        "application_id": text(result, "application_id"),
        "application_name": text(result, "application_name"),
        "old_value": old,
        "new_value": new,
        "extra_data": raw,
    }


def activity_rows(
    results: Sequence[Mapping[str, Any]], account: Account, first: date, last: date
) -> list[Row]:
    """The window's activities, each once (by ``activity_id``), only those of its ad account days."""
    out: dict[str, Row] = {}
    for result in results:
        row = activity_row(result, account)
        if first <= row["source_date"] <= last:
            out.setdefault(row["activity_id"], row)
    return sorted(out.values(), key=lambda r: (r["effective_at"], r["activity_id"]))
