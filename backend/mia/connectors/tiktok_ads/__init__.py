# SPDX-License-Identifier: AGPL-3.0-only

"""C-11 TikTok Ads: the integrated report (synchronous pages or an asynchronous report task) of one
advertiser → ``raw.tiktok_ads__campaign_country_daily``, ``__adgroup_country_daily``, ``__ad_country_daily``
→ ``core.ad_perf_campaign_country_daily``; campaign and ad group snapshots → ``core.ad_campaigns``,
``core.ad_sets``; ``live_get``; advertiser authorization → permanent access token."""

from mia.connectors.tiktok_ads.connector import API_VERSION, RAW_SCHEMAS, TikTokAdsConnector
from mia.connectors.tiktok_ads.reports import STREAMS

__all__ = ["API_VERSION", "RAW_SCHEMAS", "STREAMS", "TikTokAdsConnector"]
