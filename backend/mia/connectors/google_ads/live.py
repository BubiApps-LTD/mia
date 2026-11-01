# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 ``live_get`` (connector framework): the live state of one App campaign, ad group or ad.

The approval engine reads it when an action is proposed and again right before it is executed (staleness
check, docs/writes/approval-engine.md); ``read_back`` compares with it after a write. It returns the fields
the v1 Google Ads actions touch (docs/writes/action-catalog.md): status; for a campaign also its budget
(amount and whether the budget is shared), the bidding strategy with the tCPA/tROAS value and the location
targeting (``campaign_criterion`` of type LOCATION, not removed) with the targeted countries. Every entity
carries its campaign's App subtype and bidding strategy goal type (the legacy App campaign check of the
write specs, P9.06); an ad (``ad_group_ad``) its ad group. Only App campaigns, their ad groups and their ads
are read; anything else is ``EntityNotFoundError``.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.google_ads.gaql import APP_FILTER, decimal, micros, required, text

__all__ = ["ENTITY_TYPES", "EntityNotFoundError", "LiveEntity", "parse_entity"]

ENTITY_TYPES: Final = ("campaign", "ad_group", "ad")
_ENTITY: Final = re.compile(r"\A(campaign|ad_group|ad)/(\d{1,19})\Z")
_CAMPAIGN_KIND: Final = (
    "campaign.advertising_channel_sub_type",
    "campaign.app_campaign_setting.bidding_strategy_goal_type",
)

LIVE_CAMPAIGN_FIELDS: Final = (
    "customer.currency_code",
    "campaign.id",
    "campaign.name",
    "campaign.status",
    "campaign.app_campaign_setting.app_id",
    *_CAMPAIGN_KIND,
    "campaign.bidding_strategy_type",
    "campaign.target_cpa.target_cpa_micros",
    "campaign.target_roas.target_roas",
    "campaign.maximize_conversions.target_cpa_micros",
    "campaign.maximize_conversion_value.target_roas",
    "campaign.campaign_budget",
    "campaign_budget.amount_micros",
    "campaign_budget.explicitly_shared",
)
LIVE_AD_GROUP_FIELDS: Final = (
    "campaign.id",
    *_CAMPAIGN_KIND,
    "ad_group.id",
    "ad_group.name",
    "ad_group.status",
)
LIVE_AD_FIELDS: Final = (
    "campaign.id",
    *_CAMPAIGN_KIND,
    "ad_group.id",
    "ad_group_ad.ad.id",
    "ad_group_ad.status",
)
LIVE_LOCATION_FIELDS: Final = (
    "campaign.id",
    "campaign_criterion.criterion_id",
    "campaign_criterion.location.geo_target_constant",
    "campaign_criterion.negative",
)


def parse_entity(entity: str) -> tuple[str, str]:
    """``campaign/111``, ``ad_group/5002`` or ``ad/7001`` → (type, id); ``ValueError`` otherwise."""
    match = _ENTITY.match(entity.strip())
    if match is None:
        raise ValueError(f"entity {entity!r} is not campaign/<id>, ad_group/<id> or ad/<id>")
    return match.group(1), match.group(2)


def campaign_query(campaign_id: str) -> str:
    return (
        f"SELECT {', '.join(LIVE_CAMPAIGN_FIELDS)} FROM campaign "  # noqa: S608 - GAQL of fixed fields
        f"WHERE {APP_FILTER} AND campaign.id = {int(campaign_id)}"
    )


def ad_group_query(ad_group_id: str) -> str:
    return (
        f"SELECT {', '.join(LIVE_AD_GROUP_FIELDS)} FROM ad_group "  # noqa: S608 - GAQL of fixed fields
        f"WHERE {APP_FILTER} AND ad_group.id = {int(ad_group_id)}"
    )


def ad_query(ad_id: str) -> str:
    return (
        f"SELECT {', '.join(LIVE_AD_FIELDS)} FROM ad_group_ad "  # noqa: S608 - GAQL of fixed fields
        f"WHERE {APP_FILTER} AND ad_group_ad.ad.id = {int(ad_id)} AND ad_group_ad.status != 'REMOVED'"
    )


def locations_query(campaign_id: str) -> str:
    return (
        f"SELECT {', '.join(LIVE_LOCATION_FIELDS)} FROM campaign_criterion "  # noqa: S608 - fixed fields
        f"WHERE campaign.id = {int(campaign_id)} AND campaign_criterion.type = 'LOCATION' "
        "AND campaign_criterion.status != 'REMOVED'"
    )


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def _kind_fields(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "advertising_channel_sub_type": text(result, "campaign.advertising_channel_sub_type"),
        "bidding_strategy_goal_type": text(
            result, "campaign.app_campaign_setting.bidding_strategy_goal_type"
        ),
    }


def campaign_fields(
    result: Mapping[str, Any], locations: Sequence[Mapping[str, Any]], countries: Mapping[str, str]
) -> dict[str, Any]:
    targets = sorted(
        (
            {
                "geo_target_constant": required(r, "campaign_criterion.location.geo_target_constant"),
                "country": countries.get(required(r, "campaign_criterion.location.geo_target_constant")),
                "negative": bool((r.get("campaignCriterion") or {}).get("negative")),
            }
            for r in locations
        ),
        key=lambda t: (t["negative"], t["geo_target_constant"]),
    )
    return {
        "campaign_id": required(result, "campaign.id"),
        "name": text(result, "campaign.name"),
        "status": text(result, "campaign.status"),
        "app_id": text(result, "campaign.app_campaign_setting.app_id"),
        **_kind_fields(result),
        "bidding_strategy_type": text(result, "campaign.bidding_strategy_type"),
        "target_cpa": _first(
            micros(result, "campaign.target_cpa.target_cpa_micros"),
            micros(result, "campaign.maximize_conversions.target_cpa_micros"),
        ),
        "target_roas": _first(
            decimal(result, "campaign.target_roas.target_roas"),
            decimal(result, "campaign.maximize_conversion_value.target_roas"),
        ),
        "budget_resource": text(result, "campaign.campaign_budget"),
        "daily_budget": micros(result, "campaign_budget.amount_micros"),
        "budget_explicitly_shared": bool((result.get("campaignBudget") or {}).get("explicitlyShared")),
        "currency": text(result, "customer.currency_code"),
        "locations": targets,
        "countries": sorted({t["country"] for t in targets if t["country"] and not t["negative"]}),
    }


def ad_group_fields(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ad_group_id": required(result, "ad_group.id"),
        "campaign_id": required(result, "campaign.id"),
        "name": text(result, "ad_group.name"),
        "status": text(result, "ad_group.status"),
        **_kind_fields(result),
    }


def ad_fields(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ad_id": required(result, "ad_group_ad.ad.id"),
        "ad_group_id": required(result, "ad_group.id"),
        "campaign_id": required(result, "campaign.id"),
        "status": text(result, "ad_group_ad.status"),
        **_kind_fields(result),
    }
