# SPDX-License-Identifier: AGPL-3.0-only

"""Insights streams of C-09 Meta Ads (docs/connectors/meta-ads.md): request parameters, raw schemas, parsing.

Every stream is one asynchronous Insights report of the ad account (``POST act_<id>/insights`` →
``report_run_id`` → poll → paged results) at campaign level with ``time_increment=1``, so each result row is
one campaign day in the ad account's time zone. Values are stored as Meta reports them: ``spend`` is a
decimal string in the account currency (``DECIMAL(38,9)``, V-04), counts in ``actions`` are decimal strings
(kept as decimals: Meta may model them), and an attribution window that Meta leaves out of an action is no
row, never a zero (U-01).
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

ATTRIBUTION_WINDOWS: Final = ("1d_click", "7d_click", "28d_click", "1d_ev", "1d_view")
"""The windows Meta still serves (``7d_view`` and ``28d_view`` were removed on 2026-01-12)."""
DEFAULT_PRODUCT: Final = "default"
"""The ``value`` of an action: Meta's count under the ad account's own attribution setting."""
INSTALL_ACTION: Final = "mobile_app_install"

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_COUNTRY: Final = re.compile(r"\A[A-Za-z]{2}\Z")

Row = dict[str, Any]


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


# --- reading a result row ----------------------------------------------------------------------------------


def text(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, Mapping | list):
        raise BadResponse(f"insights field {key} is not a scalar")
    return str(value)


def required(row: Mapping[str, Any], key: str) -> str:
    value = text(row, key)
    if value is None:
        raise BadResponse(f"an insights row without {key}")
    return value


def number(value: object, what: str) -> Decimal:
    """A Meta number (a decimal string) as an exact decimal of at most 9 fraction digits."""
    if isinstance(value, bool | Mapping | list) or value is None or value == "":
        raise BadResponse(f"{what} is not a number")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{what} is not a number") from None
    if not parsed.is_finite():
        raise BadResponse(f"{what} is not a finite number")
    return parsed.quantize(_NANO)


def metric(row: Mapping[str, Any], key: str) -> Decimal:
    """A selected metric; Meta leaves a metric without activity out of the row, which reads as 0."""
    value = row.get(key)
    return Decimal(0).quantize(_NANO) if value is None or value == "" else number(value, key)


def count(row: Mapping[str, Any], key: str) -> int:
    value = metric(row, key)
    if value != value.to_integral_value():
        raise BadResponse(f"{key} is not a whole number")
    return int(value)


def day(row: Mapping[str, Any]) -> date:
    """The row's day: ``date_start`` and ``date_stop`` are the same day under ``time_increment=1``."""
    start, stop = required(row, "date_start"), required(row, "date_stop")
    if start != stop:
        raise BadResponse(f"an insights row spans {start}..{stop}, not one day")
    if not _DAY.match(start):
        raise BadResponse("date_start is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(start)
    except ValueError:
        raise BadResponse("date_start is not a calendar day") from None


def actions(row: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = row.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(a, Mapping) for a in value):
        raise BadResponse(f"insights field {key} is not a list of actions")
    return value


def country(row: Mapping[str, Any]) -> str | None:
    """The ISO country of a ``country`` breakdown; Meta's ``unknown`` is NULL."""
    value = text(row, "country")
    return value.upper() if value is not None and _COUNTRY.match(value) else None


def as_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# --- streams -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Account:
    """The ad account facts every row carries: its time zone (``source_tz``) and currency."""

    account_id: str
    name: str | None
    currency: str | None
    time_zone: str


@dataclass(frozen=True, slots=True)
class InsightsStream:
    """One raw stream read by one asynchronous Insights report per window (campaign level, daily rows)."""

    name: str
    fields: tuple[str, ...]
    schema: pa.Schema
    parse: Callable[[Mapping[str, Any], Account], list[Row]]
    """Result row and the ad account → raw rows."""
    sort: tuple[str, ...]
    breakdowns: tuple[str, ...] = ()
    action_breakdowns: tuple[str, ...] = ()
    attribution_windows: tuple[str, ...] = ()

    def params(self, start: date, end: date, campaigns: Sequence[str] | None = None) -> dict[str, str]:
        """The report's parameters: one row per campaign day of ``[start, end]`` (of ``campaigns`` only)."""
        out = {
            "level": "campaign",
            "fields": ",".join(self.fields),
            "time_range": as_json({"since": start.isoformat(), "until": end.isoformat()}),
            "time_increment": "1",
        }
        if self.breakdowns:
            out["breakdowns"] = as_json(list(self.breakdowns))
        if self.action_breakdowns:
            out["action_breakdowns"] = as_json(list(self.action_breakdowns))
        if self.attribution_windows:
            out["action_attribution_windows"] = as_json(list(self.attribution_windows))
        if campaigns is not None:
            out["filtering"] = as_json([{"field": "campaign.id", "operator": "IN", "value": list(campaigns)}])
        return out

    def rows(self, results: Sequence[Mapping[str, Any]], account: Account) -> list[Row]:
        out = [row for result in results for row in self.parse(result, account)]
        out.sort(key=lambda r: tuple("" if r[k] is None else str(r[k]) for k in self.sort))
        return out


def _base(result: Mapping[str, Any], account: Account) -> Row:
    return {
        "source_date": day(result),
        "source_tz": account.time_zone,
        "campaign_id": required(result, "campaign_id"),
    }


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
    ]
)
"""The raw ``campaign_country_daily`` pull: spend, impressions, clicks and Meta's install claim
(``mobile_app_install`` under the account's attribution setting) per campaign, day and country."""


def _installs(result: Mapping[str, Any]) -> int | None:
    for action in actions(result, "actions"):
        if action.get("action_type") == INSTALL_ACTION:
            value = number(action.get("value"), f"{INSTALL_ACTION} value")
            if value != value.to_integral_value():
                raise BadResponse(f"{INSTALL_ACTION} is not a whole number")
            return int(value)
    return None


def _perf(result: Mapping[str, Any], account: Account) -> list[Row]:
    return [
        {
            **_base(result, account),
            "country": country(result),
            "country_reported": text(result, "country"),
            "spend": metric(result, "spend"),
            "currency": text(result, "account_currency") or account.currency,
            "impressions": count(result, "impressions"),
            "clicks": count(result, "clicks"),
            "installs_reported": _installs(result),
        }
    ]


CAMPAIGN_COUNTRY_DAILY: Final = InsightsStream(
    "campaign_country_daily",
    (
        "campaign_id",
        "date_start",
        "date_stop",
        "account_currency",
        "spend",
        "impressions",
        "clicks",
        "actions",
    ),
    PERF_SCHEMA,
    _perf,
    ("source_date", "campaign_id", "country_reported"),
    breakdowns=("country",),
)

CONVERSIONS_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("measurement_product", pa.string(), False),
        ("action_type", pa.string(), False),
        ("value_count", _DECIMAL, True),
        ("value_amount", _DECIMAL, True),
        ("currency", pa.string(), True),
    ]
)
"""The raw ``conversions_daily`` pull: per campaign, day, action type and attribution window (and the
account's own setting as ``default``) Meta's count (``actions``) and value (``action_values``)."""


def _by_window(items: list[Mapping[str, Any]], what: str) -> dict[tuple[str, str], Decimal]:
    out: dict[tuple[str, str], Decimal] = {}
    for item in items:
        action_type = item.get("action_type")
        if not isinstance(action_type, str) or not action_type:
            raise BadResponse(f"an {what} entry without action_type")
        for product, key in ((DEFAULT_PRODUCT, "value"), *((w, w) for w in ATTRIBUTION_WINDOWS)):
            if item.get(key) not in (None, ""):
                out[(action_type, product)] = number(item[key], f"{what} {action_type} {key}")
    return out


def _conversions(result: Mapping[str, Any], account: Account) -> list[Row]:
    base = _base(result, account)
    counts = _by_window(actions(result, "actions"), "actions")
    values = _by_window(actions(result, "action_values"), "action_values")
    currency = text(result, "account_currency") or account.currency
    return [
        {
            **base,
            "measurement_product": product,
            "action_type": action_type,
            "value_count": counts.get((action_type, product)),
            "value_amount": values.get((action_type, product)),
            "currency": currency if (action_type, product) in values else None,
        }
        for action_type, product in sorted(counts.keys() | values.keys())
    ]


CONVERSIONS_DAILY: Final = InsightsStream(
    "conversions_daily",
    ("campaign_id", "date_start", "date_stop", "account_currency", "actions", "action_values"),
    CONVERSIONS_SCHEMA,
    _conversions,
    ("source_date", "campaign_id", "action_type", "measurement_product"),
    action_breakdowns=("action_type",),
    attribution_windows=ATTRIBUTION_WINDOWS,
)

SKAN_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("skan_campaign_id", pa.string(), True),
        ("skan_conversion_id", pa.string(), True),
        ("action_type", pa.string(), False),
        ("value_count", _DECIMAL, False),
    ]
)
"""The raw ``skan_daily`` pull: SKAdNetwork postbacks of iOS campaigns as Meta reports them, per campaign,
day, SKAN campaign id and conversion value, one row per action type."""


def _skan(result: Mapping[str, Any], account: Account) -> list[Row]:
    base = {
        **_base(result, account),
        "skan_campaign_id": text(result, "skan_campaign_id"),
        "skan_conversion_id": text(result, "skan_conversion_id"),
    }
    return [
        {**base, "action_type": action_type, "value_count": value}
        for (action_type, product), value in sorted(_by_window(actions(result, "actions"), "actions").items())
        if product == DEFAULT_PRODUCT
    ]


SKAN_DAILY: Final = InsightsStream(
    "skan_daily",
    ("campaign_id", "date_start", "date_stop", "actions"),
    SKAN_SCHEMA,
    _skan,
    ("source_date", "campaign_id", "skan_campaign_id", "skan_conversion_id", "action_type"),
    breakdowns=("skan_campaign_id", "skan_conversion_id"),
)

CAMPAIGN_IDS: Final = InsightsStream(
    "campaign_ids",
    ("campaign_id", "date_start", "date_stop"),
    schema_of([("campaign_id", pa.string(), False)]),
    lambda result, account: [{"campaign_id": required(result, "campaign_id")}],
    ("campaign_id",),
)
"""Not a stream: the campaigns with delivery in a window, read to split a report Meta finds too large."""

STREAMS: Final = (CAMPAIGN_COUNTRY_DAILY, CONVERSIONS_DAILY, SKAN_DAILY)
