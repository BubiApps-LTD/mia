# SPDX-License-Identifier: AGPL-3.0-only

"""Google Ads Query Language reads of C-08 (docs/connectors/google-ads.md): queries, raw schemas, parsing.

Every read is one ``googleAds:searchStream`` request: the answer is a JSON array of batches, each with
``results`` (rows with the selected fields as nested camelCase objects). Only App campaigns are read: the
campaign filter is ``advertising_channel_type = MULTI_CHANNEL`` with the App subtypes. Values are stored as
Google reports them: money in micros becomes ``DECIMAL(38,9)`` in the account currency (a unit change, V-04),
counts that Google may report fractionally (conversions under data-driven attribution) are decimals too,
and Google's labels (``performance_label``) are kept as Google's own (``vendor_computed``). The REST
encoding omits a metric whose value is zero, so a selected metric that is missing reads as 0; a missing
segment or attribute is NULL.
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

APP_SUBTYPES: Final = ("APP_CAMPAIGN", "APP_CAMPAIGN_FOR_ENGAGEMENT", "APP_CAMPAIGN_FOR_PRE_REGISTRATION")
APP_FILTER: Final = (
    "campaign.advertising_channel_type = 'MULTI_CHANNEL' AND campaign.advertising_channel_sub_type IN ("
    + ", ".join(f"'{s}'" for s in APP_SUBTYPES)
    + ")"
)
"""App campaigns only: MIA reads no Search, Display or Performance Max campaign."""

_DECIMAL: Final = pa.decimal128(38, 9)
_NANO: Final = Decimal("0.000000001")
_MICRO: Final = Decimal("0.000001")
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")

Row = dict[str, Any]


def schema_of(columns: Sequence[tuple[str, pa.DataType, bool]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in columns])


# --- reading a result row ----------------------------------------------------------------------------------


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def pick(result: Mapping[str, Any], path: str) -> Any:
    """The value of a GAQL field (``campaign.app_campaign_setting.app_id``) in a REST result row."""
    value: Any = result
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(_camel(part))
    return value


def text(result: Mapping[str, Any], path: str) -> str | None:
    value = pick(result, path)
    if value is None or value == "":
        return None
    if isinstance(value, Mapping | list):
        raise BadResponse(f"{path} is not a scalar")
    return str(value)


def required(result: Mapping[str, Any], path: str) -> str:
    value = text(result, path)
    if value is None:
        raise BadResponse(f"a result row without {path}")
    return value


def integer(result: Mapping[str, Any], path: str, *, metric: bool = False) -> int | None:
    """An int64 field (a JSON string in the REST encoding); a missing metric is 0."""
    value = pick(result, path)
    if value is None or value == "":
        return 0 if metric else None
    if isinstance(value, bool):
        raise BadResponse(f"{path} is not an integer")
    try:
        return int(str(value))
    except ValueError:
        raise BadResponse(f"{path} is not an integer") from None


def decimal(result: Mapping[str, Any], path: str, *, metric: bool = False) -> Decimal | None:
    """A double field as an exact decimal of at most 9 fraction digits; a missing metric is 0."""
    value = pick(result, path)
    if value is None or value == "":
        return Decimal(0).quantize(_NANO) if metric else None
    if isinstance(value, bool | Mapping | list):
        raise BadResponse(f"{path} is not a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse(f"{path} is not a number") from None
    if not number.is_finite():
        raise BadResponse(f"{path} is not a finite number")
    return number.quantize(_NANO)


def micros(result: Mapping[str, Any], path: str, *, metric: bool = False) -> Decimal | None:
    """A ``*_micros`` field as the amount in the account currency (a unit change, V-04)."""
    value = integer(result, path, metric=metric)
    return None if value is None else (Decimal(value) * _MICRO).quantize(_NANO)


def day(result: Mapping[str, Any], path: str = "segments.date") -> date:
    value = required(result, path)
    if not _DAY.match(value):
        raise BadResponse(f"{path} is not a YYYY-MM-DD day")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BadResponse(f"{path} is not a calendar day") from None


def last_id(resource: str | None) -> str | None:
    """``customers/1/conversionActions/789`` → ``789``."""
    return None if resource is None else resource.rsplit("/", 1)[-1]


def as_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# --- streams -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GaqlStream:
    """One raw stream read by one GAQL query: ``dated`` streams add a ``segments.date`` window."""

    name: str
    resource: str
    fields: tuple[str, ...]
    schema: pa.Schema
    parse: Callable[[Mapping[str, Any], Mapping[str, str]], list[Row]]
    """Result row and the country lookup (geo target resource → ISO code) → raw rows."""
    sort: tuple[str, ...]
    dated: bool = True
    app_only: bool = True

    def query(self, start: date | None = None, end: date | None = None) -> str:
        where = [APP_FILTER] if self.app_only else []
        if self.dated:
            if start is None or end is None:
                raise ValueError(f"{self.name} needs a window")
            where.append(f"segments.date BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'")
        text = f"SELECT {', '.join(self.fields)} FROM {self.resource}"  # noqa: S608 - GAQL of fixed fields
        return f"{text} WHERE {' AND '.join(where)}" if where else text

    def rows(self, results: Sequence[Mapping[str, Any]], countries: Mapping[str, str]) -> list[Row]:
        out = [row for result in results for row in self.parse(result, countries)]
        out.sort(key=lambda r: tuple("" if r[k] is None else str(r[k]) for k in self.sort))
        return out


def _account(result: Mapping[str, Any]) -> Row:
    return {
        "source_tz": required(result, "customer.time_zone"),
        "currency": text(result, "customer.currency_code"),
    }


_CAMPAIGN_FIELDS: Final = (
    "customer.currency_code",
    "customer.time_zone",
    "campaign.id",
    "campaign.name",
    "campaign.status",
    "campaign.advertising_channel_type",
    "campaign.advertising_channel_sub_type",
    "campaign.app_campaign_setting.app_id",
    "campaign.app_campaign_setting.app_store",
    "campaign.app_campaign_setting.bidding_strategy_goal_type",
    "campaign.bidding_strategy_type",
    "campaign.target_cpa.target_cpa_micros",
    "campaign.target_roas.target_roas",
    "campaign.maximize_conversions.target_cpa_micros",
    "campaign.maximize_conversion_value.target_roas",
    "campaign.selective_optimization.conversion_actions",
    "campaign.start_date_time",
    "campaign.end_date_time",
    "campaign_budget.amount_micros",
    "campaign_budget.explicitly_shared",
)
CAMPAIGNS_SCHEMA: Final = schema_of(
    [
        ("campaign_id", pa.string(), False),
        ("campaign_name", pa.string(), True),
        ("status", pa.string(), True),
        ("promoted_app_ref", pa.string(), True),
        ("app_store", pa.string(), True),
        ("advertising_channel_type", pa.string(), True),
        ("advertising_channel_sub_type", pa.string(), True),
        ("bidding_strategy_type", pa.string(), True),
        ("bidding_strategy_goal_type", pa.string(), True),
        ("daily_budget", _DECIMAL, True),
        ("currency", pa.string(), True),
        ("source_tz", pa.string(), True),
        ("selective_optimization_json", pa.string(), False),
        ("config_json", pa.string(), False),
    ]
)
"""The raw ``campaigns`` snapshot: one row per App campaign; ``config_json`` holds every selected field."""


def _campaign(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    actions = pick(result, "campaign.selective_optimization.conversion_actions") or []
    if not isinstance(actions, list):
        raise BadResponse("campaign.selective_optimization.conversion_actions is not a list")
    config = {k: result[k] for k in ("campaign", "campaignBudget") if k in result}
    return [
        {
            "campaign_id": required(result, "campaign.id"),
            "campaign_name": text(result, "campaign.name"),
            "status": text(result, "campaign.status"),
            "promoted_app_ref": text(result, "campaign.app_campaign_setting.app_id"),
            "app_store": text(result, "campaign.app_campaign_setting.app_store"),
            "advertising_channel_type": text(result, "campaign.advertising_channel_type"),
            "advertising_channel_sub_type": text(result, "campaign.advertising_channel_sub_type"),
            "bidding_strategy_type": text(result, "campaign.bidding_strategy_type"),
            "bidding_strategy_goal_type": text(
                result, "campaign.app_campaign_setting.bidding_strategy_goal_type"
            ),
            "daily_budget": micros(result, "campaign_budget.amount_micros"),
            "currency": text(result, "customer.currency_code"),
            "source_tz": text(result, "customer.time_zone"),
            "selective_optimization_json": as_json(sorted(str(last_id(str(a))) for a in actions)),
            "config_json": as_json(config),
        }
    ]


CAMPAIGNS: Final = GaqlStream(
    "campaigns", "campaign", _CAMPAIGN_FIELDS, CAMPAIGNS_SCHEMA, _campaign, ("campaign_id",), dated=False
)

AD_GROUPS_SCHEMA: Final = schema_of(
    [
        ("ad_group_id", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("ad_group_name", pa.string(), True),
        ("status", pa.string(), True),
        ("ad_group_type", pa.string(), True),
    ]
)


def _ad_group(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    return [
        {
            "ad_group_id": required(result, "ad_group.id"),
            "campaign_id": required(result, "campaign.id"),
            "ad_group_name": text(result, "ad_group.name"),
            "status": text(result, "ad_group.status"),
            "ad_group_type": text(result, "ad_group.type"),
        }
    ]


AD_GROUPS: Final = GaqlStream(
    "ad_groups",
    "ad_group",
    ("campaign.id", "ad_group.id", "ad_group.name", "ad_group.status", "ad_group.type"),
    AD_GROUPS_SCHEMA,
    _ad_group,
    ("ad_group_id",),
    dated=False,
)

CONVERSION_ACTIONS_SCHEMA: Final = schema_of(
    [
        ("conversion_action_id", pa.string(), False),
        ("name", pa.string(), True),
        ("status", pa.string(), True),
        ("type", pa.string(), True),
        ("category", pa.string(), True),
        ("origin", pa.string(), True),
        ("primary_for_goal", pa.bool_(), True),
        ("counting_type", pa.string(), True),
        ("click_through_lookback_window_days", pa.int64(), True),
        ("view_through_lookback_window_days", pa.int64(), True),
        ("attribution_model", pa.string(), True),
        ("default_value", _DECIMAL, True),
        ("default_currency", pa.string(), True),
        ("always_use_default_value", pa.bool_(), True),
        ("app_id", pa.string(), True),
    ]
)
"""The raw ``conversion_actions`` snapshot: every conversion action of the account and its settings."""


def _flag(result: Mapping[str, Any], path: str) -> bool | None:
    value = pick(result, path)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise BadResponse(f"{path} is not a boolean")
    return value


def _conversion_action(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    return [
        {
            "conversion_action_id": required(result, "conversion_action.id"),
            "name": text(result, "conversion_action.name"),
            "status": text(result, "conversion_action.status"),
            "type": text(result, "conversion_action.type"),
            "category": text(result, "conversion_action.category"),
            "origin": text(result, "conversion_action.origin"),
            "primary_for_goal": _flag(result, "conversion_action.primary_for_goal"),
            "counting_type": text(result, "conversion_action.counting_type"),
            "click_through_lookback_window_days": integer(
                result, "conversion_action.click_through_lookback_window_days"
            ),
            "view_through_lookback_window_days": integer(
                result, "conversion_action.view_through_lookback_window_days"
            ),
            "attribution_model": text(
                result, "conversion_action.attribution_model_settings.attribution_model"
            ),
            "default_value": decimal(result, "conversion_action.value_settings.default_value"),
            "default_currency": text(result, "conversion_action.value_settings.default_currency_code"),
            "always_use_default_value": _flag(
                result, "conversion_action.value_settings.always_use_default_value"
            ),
            "app_id": text(result, "conversion_action.app_id"),
        }
    ]


CONVERSION_ACTIONS: Final = GaqlStream(
    "conversion_actions",
    "conversion_action",
    (
        "conversion_action.id",
        "conversion_action.name",
        "conversion_action.status",
        "conversion_action.type",
        "conversion_action.category",
        "conversion_action.origin",
        "conversion_action.primary_for_goal",
        "conversion_action.counting_type",
        "conversion_action.click_through_lookback_window_days",
        "conversion_action.view_through_lookback_window_days",
        "conversion_action.attribution_model_settings.attribution_model",
        "conversion_action.value_settings.default_value",
        "conversion_action.value_settings.default_currency_code",
        "conversion_action.value_settings.always_use_default_value",
        "conversion_action.app_id",
    ),
    CONVERSION_ACTIONS_SCHEMA,
    _conversion_action,
    ("conversion_action_id",),
    dated=False,
    app_only=False,
)

PERF_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("geo_target_country", pa.string(), True),
        ("country", pa.string(), True),
        ("spend", _DECIMAL, False),
        ("currency", pa.string(), True),
        ("impressions", pa.int64(), False),
        ("clicks", pa.int64(), False),
        ("installs_reported", pa.int64(), True),
    ]
)
"""The raw ``campaign_country_daily`` pull; Google reports installs as conversions, so
``installs_reported`` is NULL here and installs are in ``conversions_daily`` by conversion action."""


def _perf(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    cid = text(result, "user_location_view.country_criterion_id")
    geo = f"geoTargetConstants/{cid}" if cid else text(result, "segments.geo_target_country")
    return [
        {
            "source_date": day(result),
            **_account(result),
            "campaign_id": required(result, "campaign.id"),
            "geo_target_country": geo,
            "country": countries.get(geo) if geo else None,
            "spend": micros(result, "metrics.cost_micros", metric=True),
            "impressions": integer(result, "metrics.impressions", metric=True),
            "clicks": integer(result, "metrics.clicks", metric=True),
            "installs_reported": None,
        }
    ]


CAMPAIGN_COUNTRY_DAILY: Final = GaqlStream(
    "campaign_country_daily",
    "user_location_view",
    (
        "customer.currency_code",
        "customer.time_zone",
        "campaign.id",
        "campaign.advertising_channel_type",
        "campaign.advertising_channel_sub_type",
        "segments.date",
        "user_location_view.country_criterion_id",
        "metrics.cost_micros",
        "metrics.impressions",
        "metrics.clicks",
    ),
    PERF_SCHEMA,
    _perf,
    ("source_date", "campaign_id", "geo_target_country"),
)

CONVERSIONS_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("measurement_product", pa.string(), False),
        ("action_type", pa.string(), False),
        ("action_name", pa.string(), True),
        ("action_category", pa.string(), True),
        ("value_count", _DECIMAL, False),
        ("value_amount", _DECIMAL, False),
        ("currency", pa.string(), True),
    ]
)
"""The raw ``conversions_daily`` pull: per campaign, day and conversion action two rows, one per Google
column family (``conversions``: the actions counted in the Conversions column; ``all_conversions``)."""


def _conversions(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    base = {
        "source_date": day(result),
        **_account(result),
        "campaign_id": required(result, "campaign.id"),
        "action_type": str(last_id(required(result, "segments.conversion_action"))),
        "action_name": text(result, "segments.conversion_action_name"),
        "action_category": text(result, "segments.conversion_action_category"),
    }
    return [
        {
            **base,
            "measurement_product": product,
            "value_count": decimal(result, f"metrics.{product}", metric=True),
            "value_amount": decimal(result, f"metrics.{product}_value", metric=True),
        }
        for product in ("conversions", "all_conversions")
    ]


CONVERSIONS_DAILY: Final = GaqlStream(
    "conversions_daily",
    "campaign",
    (
        "customer.currency_code",
        "customer.time_zone",
        "campaign.id",
        "segments.date",
        "segments.conversion_action",
        "segments.conversion_action_name",
        "segments.conversion_action_category",
        "metrics.conversions",
        "metrics.conversions_value",
        "metrics.all_conversions",
        "metrics.all_conversions_value",
    ),
    CONVERSIONS_SCHEMA,
    _conversions,
    ("source_date", "campaign_id", "action_type", "measurement_product"),
)

CONVERSION_LAG_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("action_type", pa.string(), False),
        ("conversion_lag_bucket", pa.string(), False),
        ("all_conversions", _DECIMAL, False),
    ]
)
"""The raw ``conversion_lag_daily`` pull: all conversions per action by Google's lag bucket."""


def _lag(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    return [
        {
            "source_date": day(result),
            "source_tz": required(result, "customer.time_zone"),
            "campaign_id": required(result, "campaign.id"),
            "action_type": str(last_id(required(result, "segments.conversion_action"))),
            "conversion_lag_bucket": required(result, "segments.conversion_lag_bucket"),
            "all_conversions": decimal(result, "metrics.all_conversions", metric=True),
        }
    ]


CONVERSION_LAG_DAILY: Final = GaqlStream(
    "conversion_lag_daily",
    "campaign",
    (
        "customer.time_zone",
        "campaign.id",
        "segments.date",
        "segments.conversion_action",
        "segments.conversion_lag_bucket",
        "metrics.all_conversions",
    ),
    CONVERSION_LAG_SCHEMA,
    _lag,
    ("source_date", "campaign_id", "action_type", "conversion_lag_bucket"),
)

SKAN_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("fine_conversion_value", pa.int64(), True),
        ("coarse_conversion_value", pa.string(), True),
        ("postback_sequence_index", pa.int64(), True),
        ("user_type", pa.string(), True),
        ("ad_event_type", pa.string(), True),
        ("attribution_credit", pa.string(), True),
        ("source_app_id", pa.string(), True),
        ("sk_ad_network_installs", pa.int64(), False),
        ("sk_ad_network_total_conversions", pa.int64(), False),
    ]
)
"""The raw ``skan_daily`` pull: Google's SKAdNetwork postback counts of iOS App campaigns per day and
postback segment (fine and coarse value, postback sequence, user type, ad event type, attribution credit)."""


def _skan(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    return [
        {
            "source_date": day(result),
            "source_tz": required(result, "customer.time_zone"),
            "campaign_id": required(result, "campaign.id"),
            "fine_conversion_value": integer(result, "segments.sk_ad_network_fine_conversion_value"),
            "coarse_conversion_value": text(result, "segments.sk_ad_network_coarse_conversion_value"),
            "postback_sequence_index": integer(result, "segments.sk_ad_network_postback_sequence_index"),
            "user_type": text(result, "segments.sk_ad_network_user_type"),
            "ad_event_type": text(result, "segments.sk_ad_network_ad_event_type"),
            "attribution_credit": text(result, "segments.sk_ad_network_attribution_credit"),
            "source_app_id": text(result, "segments.sk_ad_network_source_app.sk_ad_network_source_app_id"),
            "sk_ad_network_installs": integer(result, "metrics.sk_ad_network_installs", metric=True),
            "sk_ad_network_total_conversions": integer(
                result, "metrics.sk_ad_network_total_conversions", metric=True
            ),
        }
    ]


SKAN_DAILY: Final = GaqlStream(
    "skan_daily",
    "campaign",
    (
        "customer.time_zone",
        "campaign.id",
        "segments.date",
        "segments.sk_ad_network_fine_conversion_value",
        "segments.sk_ad_network_coarse_conversion_value",
        "segments.sk_ad_network_postback_sequence_index",
        "segments.sk_ad_network_user_type",
        "segments.sk_ad_network_ad_event_type",
        "segments.sk_ad_network_attribution_credit",
        "segments.sk_ad_network_source_app.sk_ad_network_source_app_id",
        "metrics.sk_ad_network_installs",
        "metrics.sk_ad_network_total_conversions",
    ),
    SKAN_SCHEMA,
    _skan,
    (
        "source_date",
        "campaign_id",
        "postback_sequence_index",
        "fine_conversion_value",
        "coarse_conversion_value",
        "user_type",
        "ad_event_type",
        "attribution_credit",
        "source_app_id",
    ),
)

ASSET_PERF_SCHEMA: Final = schema_of(
    [
        ("source_date", pa.date32(), False),
        ("source_tz", pa.string(), False),
        ("campaign_id", pa.string(), False),
        ("ad_group_id", pa.string(), False),
        ("asset_id", pa.string(), False),
        ("asset_type", pa.string(), True),
        ("asset_name", pa.string(), True),
        ("field_type", pa.string(), False),
        ("performance_label", pa.string(), True),
        ("enabled", pa.bool_(), True),
        ("impressions", pa.int64(), False),
        ("clicks", pa.int64(), False),
        ("spend", _DECIMAL, False),
        ("currency", pa.string(), True),
        ("conversions", _DECIMAL, False),
        ("conversions_value", _DECIMAL, False),
    ]
)
"""The raw ``asset_perf_daily`` pull: ``ad_group_ad_asset_view`` per ad group, asset, field type and day."""


def _asset(result: Mapping[str, Any], countries: Mapping[str, str]) -> list[Row]:
    return [
        {
            "source_date": day(result),
            **_account(result),
            "campaign_id": required(result, "campaign.id"),
            "ad_group_id": required(result, "ad_group.id"),
            "asset_id": required(result, "asset.id"),
            "asset_type": text(result, "asset.type"),
            "asset_name": text(result, "asset.name"),
            "field_type": required(result, "ad_group_ad_asset_view.field_type"),
            "performance_label": text(result, "ad_group_ad_asset_view.performance_label"),
            "enabled": _flag(result, "ad_group_ad_asset_view.enabled"),
            "impressions": integer(result, "metrics.impressions", metric=True),
            "clicks": integer(result, "metrics.clicks", metric=True),
            "spend": micros(result, "metrics.cost_micros", metric=True),
            "conversions": decimal(result, "metrics.conversions", metric=True),
            "conversions_value": decimal(result, "metrics.conversions_value", metric=True),
        }
    ]


ASSET_PERF_DAILY: Final = GaqlStream(
    "asset_perf_daily",
    "ad_group_ad_asset_view",
    (
        "customer.currency_code",
        "customer.time_zone",
        "campaign.id",
        "ad_group.id",
        "asset.id",
        "asset.type",
        "asset.name",
        "ad_group_ad_asset_view.field_type",
        "ad_group_ad_asset_view.performance_label",
        "ad_group_ad_asset_view.enabled",
        "segments.date",
        "metrics.impressions",
        "metrics.clicks",
        "metrics.cost_micros",
        "metrics.conversions",
        "metrics.conversions_value",
    ),
    ASSET_PERF_SCHEMA,
    _asset,
    ("source_date", "ad_group_id", "asset_id", "field_type"),
)

SNAPSHOT_STREAMS: Final = (CAMPAIGNS, AD_GROUPS, CONVERSION_ACTIONS)
DATED_STREAMS: Final = (
    CAMPAIGN_COUNTRY_DAILY,
    CONVERSIONS_DAILY,
    CONVERSION_LAG_DAILY,
    SKAN_DAILY,
    ASSET_PERF_DAILY,
)
STREAMS: Final = SNAPSHOT_STREAMS + DATED_STREAMS

COUNTRIES_QUERY: Final = (
    "SELECT geo_target_constant.resource_name, geo_target_constant.country_code FROM geo_target_constant "
    "WHERE geo_target_constant.target_type = 'Country'"
)
"""Google's country constants: the ``segments.geo_target_country`` resource → its ISO 3166 code."""


def country_codes(results: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for result in results:
        resource = required(result, "geo_target_constant.resource_name")
        code = text(result, "geo_target_constant.country_code")
        if code is not None:
            out[resource] = code.upper()
    return out


def stream_results(body: object, where: str) -> list[Mapping[str, Any]]:
    """The rows of a ``searchStream`` answer: a JSON array of batches, each with ``results``."""
    decoded: object = body
    if isinstance(body, bytes | bytearray | str):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise BadResponse(f"{where}: the answer is not JSON") from None
    if isinstance(decoded, Mapping):  # a single batch
        decoded = [decoded]
    if not isinstance(decoded, list):
        raise BadResponse(f"{where}: the answer is not a list of batches")
    rows: list[Mapping[str, Any]] = []
    for batch in decoded:
        if not isinstance(batch, Mapping):
            raise BadResponse(f"{where}: a batch is not an object")
        results = batch.get("results") or []
        if not isinstance(results, list) or not all(isinstance(r, Mapping) for r in results):
            raise BadResponse(f"{where}: results is not a list of objects")
        rows.extend(results)
    return rows
