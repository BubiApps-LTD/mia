# SPDX-License-Identifier: AGPL-3.0-only

"""The v1 action catalog (docs/writes/action-catalog.md): which action types exist, on which platform and
entity kinds, the fixed platform constraints and the guardrail defaults (docs/writes/guardrails.md).

Everything outside this table is refused at proposal time: campaign creation, creatives, strategy type
changes, audiences. Platform constraints are fixed code, not settings. The guardrail defaults are listed for
``actions_capabilities``; ``mia.actions.guardrails`` holds the user's settings and enforces them (P9.02).
"""

from typing import Final, Literal, get_args

PLATFORMS: Final = ("google_ads", "meta_ads", "apple_ads", "tiktok_ads")

ACTION_TYPES: Final = (
    "set_status",
    "set_daily_budget",
    "set_bid_target",
    "keywords_add",
    "negative_keywords_add",
    "targeting_countries",
)

ENTITY_KINDS: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "set_status": {
        "google_ads": ("campaign", "ad_group", "ad"),
        "meta_ads": ("campaign", "adset", "ad"),
        "apple_ads": ("campaign", "adgroup", "keyword"),
        "tiktok_ads": ("campaign", "adgroup", "ad"),
    },
    "set_daily_budget": {
        "google_ads": ("campaign",),
        "meta_ads": ("campaign", "adset"),
        "apple_ads": ("campaign",),
        "tiktok_ads": ("campaign", "adgroup"),
    },
    "set_bid_target": {
        "google_ads": ("campaign",),
        "meta_ads": ("adset",),
        "apple_ads": ("adgroup", "keyword"),
        "tiktok_ads": ("adgroup",),
    },
    "keywords_add": {"apple_ads": ("adgroup",)},
    "negative_keywords_add": {"apple_ads": ("campaign", "adgroup")},
    "targeting_countries": {
        "google_ads": ("campaign",),
        "meta_ads": ("adset",),
        "apple_ads": ("campaign",),
        "tiktok_ads": ("adgroup",),
    },
}
"""action type -> platform -> entity kinds (``<kind>/<id>`` as the connector's ``live_get`` takes it)."""

ACTION_DESCRIPTIONS: Final = {
    "set_status": "Pause or start an entity (params: status = paused | active).",
    "set_daily_budget": "Set the daily budget (params: amount, currency); Google: the campaign budget.",
    "set_bid_target": (
        "Change a bid or target value within the existing strategy type (params: field, value); "
        "the strategy type never changes."
    ),
    "keywords_add": "Add keywords to an ad group (params: keywords [{text, match_type, bid?}]).",
    "negative_keywords_add": "Add negative keywords (params: keywords [{text, match_type}]).",
    "targeting_countries": "Add or remove targeted countries (params: add [ISO codes], remove [ISO codes]).",
}

PLATFORM_CONSTRAINTS: Final[dict[str, tuple[str, ...]]] = {
    "google_ads": (
        "App campaign strategy type is locked: only the tCPA/tROAS value changes.",
        "Ad group pause in App campaigns follows SP-09; legacy App campaigns are rejected.",
        "The budget is an average daily budget: daily spend can reach 2 times this amount.",
    ),
    "meta_ads": (
        "At most 4 budget changes per ad set per hour.",
        "Bids (bid_amount, roas_average_floor) change on the ad set within its bid strategy.",
        "A country change writes the ad set's entire targeting object back with only the countries changed.",
        "The budget is changed at the level that holds it (Advantage campaign budget or ad set).",
        "Advantage+ campaigns locked for API updates become manual_required.",
    ),
    "apple_ads": (
        "Ad groups on MAX_CONVERSIONS ignore keyword bids: a keyword bid change carries a warning.",
        "An ad group's default bid changes only under MANUAL_CPT; the bid strategy never changes.",
        "Keyword status in bulk: set_status with params.keywords or params.negative_keywords.",
        "Undo of an added keyword or negative keyword pauses it (no keyword delete).",
    ),
    "tiktok_ads": (
        "Budget is set on the campaign when campaign budget optimization (CBO) is on, else on the ad group.",
        "Bids (bid_price, conversion_bid_price, deep_cpa_bid, roas_bid) change on the ad group, only a "
        "field its bid strategy already uses.",
        "roas_bid must be between 0.01 and 10.",
        "A country change writes the ad group's entire location_ids list back with only the countries "
        "changed (at most 3,000 locations).",
    ),
}

GUARDRAIL_DEFAULTS: Final = (
    ("write_master_switch", "off; the user enables it explicitly"),
    ("enablement", "every platform and action type off; enabled one by one"),
    ("budget_increase_per_action", "at most 30%"),
    ("budget_decrease_per_action", "at most 50%"),
    ("daily_budget_ceiling_per_entity", "no budget increase until the user enters it"),
    ("daily_budget_increase_per_account", "defined by the user"),
    ("bid_target_change_per_action", "at most 25%"),
    ("countries_added_per_action", "at most 5"),
    ("keywords_added_per_action", "at most 50"),
    ("actions_applied_per_day", "50"),
    ("start_paused_entity", "counts as a budget increase of its daily budget"),
    ("reauthentication", "budget increase, adding countries, starting a paused campaign"),
)
"""(rule, default) as in docs/writes/guardrails.md; enforced by ``mia.actions.guardrails`` (P9.02)."""

UNDO_NOTICE: Final = "Undo does not bring back money already spent or the learning state."


def entity_kinds(action_type: str, platform: str) -> tuple[str, ...]:
    """The entity kinds ``action_type`` applies to on ``platform`` (empty = not in the catalog)."""
    return ENTITY_KINDS.get(action_type, {}).get(platform, ())


def live_kinds(platform: str) -> tuple[str, ...]:
    """The entity kinds ``live_entity_get`` reads on ``platform`` (P9.18): every kind an action applies to,
    in the catalog's order (empty = not an ad platform of the catalog)."""
    kinds = (k for by_platform in ENTITY_KINDS.values() for k in by_platform.get(platform, ()))
    return tuple(dict.fromkeys(kinds))


# P24.12 (CEO answer P9): the human picks one code when rejecting an action in the panel; the agent reads it
# with the free text from ``actions_get``. ``other`` needs text; the text has at most REJECT_TEXT_MAX chars.
RejectCode = Literal["too_large", "wrong_target", "stale_data", "not_now", "other"]
REJECT_CODES: Final[tuple[str, ...]] = get_args(RejectCode)
REJECT_CODE_OTHER: Final = "other"
REJECT_TEXT_MAX: Final = 500
REJECT_DEFAULT_DETAIL: Final = "rejected in the panel"
