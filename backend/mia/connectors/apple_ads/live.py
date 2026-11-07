# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 ``live_get`` (connector framework): the live state of one Apple Ads campaign, ad group or keyword.

It returns the fields the v1 Apple Ads actions touch (docs/writes/action-catalog.md): status; for a campaign
the daily budget and its countries or regions (``budget_level`` is always campaign); for an ad group the bid
strategy, default bid, CPA goal and Search Match, and ``keyword_bids_ignored`` when the strategy is
``MAX_CONVERSIONS`` (Apple ignores keyword bids then; the action engine warns during validation); for a
keyword its bid and match type. Amounts are ``DECIMAL(38,9)`` with their currency. The fields are read on
the probed shape the snapshots read (P11.25, ``entities``): ``dailyBudget.value``,
``targeting.countryOrRegion``, ``promotedObjectId``, ``bidStrategy.bidStrategyType``/``bid`` and a keyword's
``bid``.

Keywords (P9.08): an ad group also carries one field per keyword and per negative keyword it holds, a
campaign one per campaign-level negative keyword: ``keyword:<MATCH TYPE>:<text>`` → ``{"status", "bid"}``
and ``negative_keyword:<MATCH TYPE>:<text>`` → its status (the text lower case with single spaces; deleted
ones are left out). A keyword action touches only the fields of its own keywords, so another keyword's change
is not staleness, and a read-back where only some of the keywords hold is ``partially_applied``. A keyword
carries its ad group's bid strategy (``adgroup_bid_strategy``, ``keyword_bids_ignored``).
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from mia.connectors.apple_ads.entities import (
    bid_strategy,
    countries_of,
    cpa_goal,
    daily_budget,
    default_bid,
    keyword_bid,
    promoted_app,
)
from mia.connectors.apple_ads.reports import required, text
from mia.connectors.base.live import EntityNotFoundError, LiveEntity

__all__ = [
    "ENTITY_PATHS",
    "EntityNotFoundError",
    "LiveEntity",
    "LiveObject",
    "entity_fields",
    "keyword_key",
    "negative_key",
    "parse_entity",
]

ENTITY_PATHS: Final = {"campaign": "campaigns", "adgroup": "adgroups", "keyword": "keywords"}
MAX_CONVERSIONS: Final = "MAX_CONVERSIONS"
_ENTITY: Final = re.compile(r"\A(campaign|adgroup|keyword)/(\d{1,25})\Z")
KEYWORD_PREFIX: Final = "keyword:"
NEGATIVE_PREFIX: Final = "negative_keyword:"


@dataclass(frozen=True)
class LiveObject:
    """One Apple Ads object as read: the object, its keywords and negative keywords (an ad group), its
    campaign-level negative keywords (a campaign) or its ad group (a keyword)."""

    result: Mapping[str, Any]
    keywords: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    negatives: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    adgroup: Mapping[str, Any] | None = None


def _norm(value: str) -> str:
    return " ".join(value.lower().split())


def keyword_key(match_type: str, value: str) -> str:
    """The live field of a keyword: ``keyword:EXACT:weather app``."""
    return f"{KEYWORD_PREFIX}{match_type.upper()}:{_norm(value)}"


def negative_key(match_type: str, value: str) -> str:
    """The live field of a negative keyword: ``negative_keyword:EXACT:free weather``."""
    return f"{NEGATIVE_PREFIX}{match_type.upper()}:{_norm(value)}"


def _alive(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in rows if r.get("deleted") is not True and str(r.get("status") or "") != "DELETED"]


def keyword_fields(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for row in _alive(rows):
        bid, _ = keyword_bid(row)
        out[keyword_key(str(row.get("matchType") or ""), str(row.get("text") or ""))] = {
            "status": text(row, "status"),
            "bid": bid,
        }
    return out


def negative_fields(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        negative_key(str(row.get("matchType") or ""), str(row.get("text") or "")): text(row, "status")
        for row in _alive(rows)
    }


def parse_entity(entity: str) -> tuple[str, str]:
    """``campaign/1``, ``adgroup/2`` or ``keyword/3`` → (type, id); ``ValueError`` otherwise."""
    match = _ENTITY.match(entity.strip())
    if match is None:
        raise ValueError(f"entity {entity!r} is not campaign/<id>, adgroup/<id> or keyword/<id>")
    return match.group(1), match.group(2)


def entity_fields(
    kind: str, result: Mapping[str, Any], currency: str | None, live: LiveObject | None = None
) -> dict[str, Any]:
    """The live fields of one Apple Ads object of ``kind``; ``live`` adds its keywords (P9.08)."""
    live = live or LiveObject(result)
    if kind == "campaign":
        daily, daily_currency = daily_budget(result)
        return {
            "campaign_id": required(result, "id"),
            "name": text(result, "name"),
            "status": text(result, "status"),
            "serving_status": text(result, "servingStatus"),
            "daily_budget": daily,
            "currency": daily_currency or currency,
            "budget_level": "campaign",
            "countries": countries_of(result),
            "adam_id": promoted_app(result),
            **negative_fields(live.negatives),
        }
    if kind == "adgroup":
        bid, bid_currency = default_bid(result)
        goal, goal_currency = cpa_goal(result)
        strategy = bid_strategy(result)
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
            **keyword_fields(live.keywords),
            **negative_fields(live.negatives),
        }
    bid, bid_currency = keyword_bid(result)
    adgroup_strategy = bid_strategy(live.adgroup)
    return {
        "keyword_id": required(result, "id"),
        "adgroup_id": required(result, "adGroupId"),
        "campaign_id": text(result, "campaignId"),
        "text": text(result, "text"),
        "match_type": text(result, "matchType"),
        "status": text(result, "status"),
        "bid": bid,
        "currency": bid_currency or currency,
        "adgroup_bid_strategy": adgroup_strategy,
        "keyword_bids_ignored": adgroup_strategy == MAX_CONVERSIONS,
    }
