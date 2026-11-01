# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 ``live_get`` (connector framework): the live state of one Meta campaign, ad set or ad.

It returns the fields the v1 Meta actions touch (docs/writes/action-catalog.md): status; budgets as amounts
in the account currency and as Meta's integers in the currency's smallest unit (what a write sends back);
for a campaign the budget level (Advantage campaign budget) and the Advantage+ facts; for an ad set the bid
(``bid_amount``, ``roas_average_floor``), the countries and the **entire** ``targeting`` object (a country
change writes the whole object back with only the country field changed); an ad set or ad also its
campaign's Advantage+ facts (P9.07: legacy Advantage+ campaigns are closed for API updates). An object of
another ad account, or one the token cannot read, is ``EntityNotFoundError``.
"""

import re
from collections.abc import Mapping
from typing import Any, Final

from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.meta_ads.entities import (
    AD_FIELDS,
    ADSET_FIELDS,
    CAMPAIGN_FIELDS,
    countries,
    minor_amount,
)
from mia.connectors.meta_ads.insights import required, text

__all__ = [
    "CAMPAIGN_FACTS",
    "ENTITY_TYPES",
    "EntityNotFoundError",
    "LiveEntity",
    "entity_fields",
    "fields_for",
    "parse_entity",
]

ENTITY_TYPES: Final = ("campaign", "adset", "ad")
_ENTITY: Final = re.compile(r"\A(campaign|adset|ad)/(\d{1,25})\Z")


def parse_entity(entity: str) -> tuple[str, str]:
    """``campaign/1``, ``adset/2`` or ``ad/3`` → (type, id); ``ValueError`` otherwise."""
    match = _ENTITY.match(entity.strip())
    if match is None:
        raise ValueError(f"entity {entity!r} is not campaign/<id>, adset/<id> or ad/<id>")
    return match.group(1), match.group(2)


def fields_for(kind: str) -> tuple[str, ...]:
    return {"campaign": CAMPAIGN_FIELDS, "adset": ADSET_FIELDS, "ad": AD_FIELDS}[kind]


def _minor(result: Mapping[str, Any], key: str) -> str | None:
    value = result.get(key)
    return None if value is None or value == "" else str(value)


def _budgets(result: Mapping[str, Any], currency: str | None) -> dict[str, Any]:
    return {
        "daily_budget": minor_amount(result, "daily_budget", currency),
        "daily_budget_minor": _minor(result, "daily_budget"),
        "lifetime_budget": minor_amount(result, "lifetime_budget", currency),
        "lifetime_budget_minor": _minor(result, "lifetime_budget"),
    }


CAMPAIGN_FACTS: Final = ("id", "account_id", "smart_promotion_type", "advantage_state_info")
"""What an ad set or ad carries of its campaign: the Advantage+ facts the write rules depend on (P9.07)."""


def _advantage(result: Mapping[str, Any]) -> str | None:
    advantage = result.get("advantage_state_info")
    if isinstance(advantage, Mapping) and advantage.get("advantage_state") is not None:
        return str(advantage.get("advantage_state"))
    return None


def entity_fields(
    kind: str,
    result: Mapping[str, Any],
    currency: str | None,
    campaign: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The live fields of one Graph object of ``kind``; an ad set or ad also carries its ``campaign``'s
    ``smart_promotion_type`` and ``advantage_state`` (read with ``CAMPAIGN_FACTS``)."""
    facts = {
        "smart_promotion_type": text(campaign or {}, "smart_promotion_type"),
        "advantage_state": _advantage(campaign or {}),
    }
    base = {
        "name": text(result, "name"),
        "status": text(result, "status"),
        "effective_status": text(result, "effective_status"),
        "currency": currency,
    }
    if kind == "campaign":
        budgets = _budgets(result, currency)
        return {
            "campaign_id": required(result, "id"),
            **base,
            "objective": text(result, "objective"),
            "bid_strategy": text(result, "bid_strategy"),
            **budgets,
            "budget_level": (
                "campaign"
                if budgets["daily_budget"] is not None or budgets["lifetime_budget"] is not None
                else "adset"
            ),
            "smart_promotion_type": text(result, "smart_promotion_type"),
            "advantage_state": _advantage(result),
        }
    if kind == "adset":
        targeting = result.get("targeting")
        targeting = targeting if isinstance(targeting, Mapping) else {}
        constraints = result.get("bid_constraints")
        floor = constraints.get("roas_average_floor") if isinstance(constraints, Mapping) else None
        return {
            "adset_id": required(result, "id"),
            "campaign_id": required(result, "campaign_id"),
            **base,
            **_budgets(result, currency),
            "bid_strategy": text(result, "bid_strategy"),
            "bid_amount": minor_amount(result, "bid_amount", currency),
            "bid_amount_minor": _minor(result, "bid_amount"),
            "roas_average_floor": None if floor is None else str(floor),
            "optimization_goal": text(result, "optimization_goal"),
            "countries": countries(targeting),
            "targeting": dict(targeting),
            **facts,
        }
    return {
        "ad_id": required(result, "id"),
        "adset_id": required(result, "adset_id"),
        "campaign_id": required(result, "campaign_id"),
        **base,
        **facts,
    }
