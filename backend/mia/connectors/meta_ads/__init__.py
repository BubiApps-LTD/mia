# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 Meta Ads insights: asynchronous Insights reports (``report_run_id`` polling) of one ad account →
``raw.meta_ads__campaign_country_daily``, ``__conversions_daily`` (attribution windows), ``__skan_daily`` →
``core.ad_perf_campaign_country_daily``, ``core.ad_conversions_daily``."""

from mia.connectors.meta_ads.connector import API_VERSION, RAW_SCHEMAS, MetaAdsConnector
from mia.connectors.meta_ads.insights import STREAMS

__all__ = ["API_VERSION", "RAW_SCHEMAS", "STREAMS", "MetaAdsConnector"]
