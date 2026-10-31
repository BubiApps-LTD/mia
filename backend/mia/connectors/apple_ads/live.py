# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 ``live_get`` (connector framework): the live state of one Apple Ads campaign, ad group or keyword.

It returns the fields the v1 Apple Ads actions touch (docs/writes/action-catalog.md): status; for a campaign
the daily budget and its countries or regions (``budget_level`` is always campaign); for an ad group the bid
strategy, default bid, CPA goal and Search Match, and ``keyword_bids_ignored`` when the strategy is
``MAX_CONVERSIONS`` (Apple ignores keyword bids then; the action engine warns during validation); for a
keyword its bid and match type. Amounts are ``DECIMAL(38,9)`` with their currency.
"""

import re
from collections.abc import Mapping
from typing import Any, Final

from mia.connectors.apple_ads.entities import countries_of
from mia.connectors.apple_ads.reports import money, required, text
from mia.connectors.base.live import EntityNotFoundError, LiveEntity

__all__ = ["ENTITY_PATHS", "EntityNotFoundError", "LiveEntity", "entity_fields", "parse_entity"]

ENTITY_PATHS: Final = {"campaign": "campaigns", "adgroup": "adgroups", "keyword": "keywords"}
MAX_CONVERSIONS: Final = "MAX_CONVERSIONS"
_ENTITY: Final = re.compile(r"\A(campaign|adgroup|keyword)/(\d{1,25})\Z")


def parse_entity(entity: str) -> tuple[str, str]:
    """``campaign/1``, ``adgroup/2`` or ``keyword/3`` → (type, id); ``ValueError`` otherwise."""
    match = _ENTITY.match(entity.strip())
    if match is None:
        raise ValueError(f"entity {entity!r} is not campaign/<id>, adgroup/<id> or keyword/<id>")
    return match.group(1), match.group(2)


def entity_fields(kind: str, result: Mapping[str, Any], currency: str | None) -> dict[str, Any]:
    """The live fields of one Apple Ads object of ``kind``."""
    if kind == "campaign":
        daily, daily_currency = money(result, "dailyBudgetAmount")
        return {
            "campaign_id": required(result, "id"),
            "name": text(result, "name"),
            "status": text(result, "status"),
            "serving_status": text(result, "servingStatus"),
            "daily_budget": daily,
            "currency": daily_currency or currency,
            "budget_level": "campaign",
            "countries": countries_of(result),
            "adam_id": text(result, "adamId"),
        }
    if kind == "adgroup":
        bid, bid_currency = money(result, "defaultBidAmount")
        goal, goal_currency = money(result, "cpaGoal")
        strategy = text(result, "bidStrategy")
        return {
            "adgroup_id": required(result, "id"),
            "campaign_id": required(result, "campaignId"),
            "name": text(result, "name"),
            "status": text(result, "status"),
            "serving_status": text(result, "servingStatus"),
            "bid_strategy": strategy,
            "default_bid": bid,
            "cpa_goal": goal,
            "currency": bid_currency or goal_currency or currency,
            "search_match": result.get("automatedKeywordsOptIn"),
            "keyword_bids_ignored": strategy == MAX_CONVERSIONS,
        }
    bid, bid_currency = money(result, "bidAmount")
    return {
        "keyword_id": required(result, "id"),
        "adgroup_id": required(result, "adGroupId"),
        "campaign_id": text(result, "campaignId"),
        "text": text(result, "text"),
        "match_type": text(result, "matchType"),
        "status": text(result, "status"),
        "bid": bid,
        "currency": bid_currency or currency,
    }
