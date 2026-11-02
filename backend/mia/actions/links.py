# SPDX-License-Identifier: AGPL-3.0-only

"""Direct links into the ad platforms' own UIs for the manual application step (P9.10).

docs/writes/approval-engine.md#as-built-p910. When a platform does not allow a change over its API the action
becomes ``manual_required``: the panel shows the change and a link that opens the entity in the platform UI,
the user applies it there and MIA verifies it with a read-back. A link is built from fixed hosts, the
connection's account ID and the entity and campaign IDs only; it is a link the user's browser opens, not an
outbound call of MIA (U-05). An ID that is not a plain platform ID gives the platform's start page instead.
"""

import re
from typing import Final
from urllib.parse import urlencode

__all__ = ["HOMES", "platform_link"]

HOMES: Final[dict[str, str]] = {
    "google_ads": "https://ads.google.com/aw/overview",
    "meta_ads": "https://adsmanager.facebook.com/adsmanager/manage/campaigns",
    "apple_ads": "https://app-ads.apple.com/cm/app",
    "tiktok_ads": "https://ads.tiktok.com/i18n/manage/campaign",
}
"""The start page of each platform's ads UI."""

_ID: Final = re.compile(r"^[0-9A-Za-z_-]{1,64}$")


def _ok(*values: str) -> bool:
    return all(_ID.fullmatch(v) for v in values)


def platform_link(source: str, account_id: str, entity: str, campaign_id: str) -> str | None:
    """The URL that opens ``entity`` (``<kind>/<id>``) of ``campaign_id`` in the platform's UI.

    ``None`` for a source without a UI link; the platform's start page when an ID is not a plain ID."""
    home = HOMES.get(source)
    if home is None:
        return None
    kind, _, entity_id = entity.partition("/")
    if not _ok(account_id, entity_id, campaign_id):
        return home
    if source == "google_ads":
        page = {"campaign": "campaigns", "ad_group": "adgroups", "ad": "ads"}.get(kind)
        if page is None:
            return home
        query = {"__e": account_id, "campaignId": campaign_id}
        if kind == "ad_group":
            query["adGroupId"] = entity_id
        return f"https://ads.google.com/aw/{page}?{urlencode(query)}"
    if source == "meta_ads":
        page = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}.get(kind)
        if page is None:
            return home
        query = {"act": account_id, "selected_campaign_ids": campaign_id}
        if kind != "campaign":
            query[f"selected_{kind}_ids"] = entity_id
        return f"https://adsmanager.facebook.com/adsmanager/manage/{page}?{urlencode(query)}"
    if source == "apple_ads":
        base = f"https://app-ads.apple.com/cm/app/{account_id}/campaign/{campaign_id}"
        if kind == "adgroup":
            return f"{base}/adgroup/{entity_id}"
        return base if kind in ("campaign", "keyword") else home
    page = {"campaign": "campaign", "adgroup": "adgroup", "ad": "ad"}.get(kind)
    if page is None:
        return home
    query = {"aadvid": account_id, "keyword": entity_id}
    return f"https://ads.tiktok.com/i18n/manage/{page}?{urlencode(query)}"
