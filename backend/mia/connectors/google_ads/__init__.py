# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads read: App campaigns, conversions by action, SKAN and asset performance through GAQL
``searchStream`` → ``raw.google_ads__*`` → ``core.ad_campaigns``, ``core.ad_perf_campaign_country_daily``,
``core.ad_conversions_daily``, ``core.conversion_actions``, ``core.google_asset_perf_daily``; history (P4.09):
``change_event`` → ``core.ad_change_events``, attribution lookback, deep reconciliation, ``live_get``."""

from mia.connectors.google_ads.connector import API_VERSION, RAW_SCHEMAS, GoogleAdsConnector
from mia.connectors.google_ads.gaql import DATED_STREAMS, SNAPSHOT_STREAMS, STREAMS
from mia.connectors.google_ads.history import CHANGE_EVENTS_STREAM
from mia.connectors.google_ads.live import EntityNotFoundError, LiveEntity

__all__ = [
    "API_VERSION",
    "CHANGE_EVENTS_STREAM",
    "DATED_STREAMS",
    "RAW_SCHEMAS",
    "SNAPSHOT_STREAMS",
    "STREAMS",
    "EntityNotFoundError",
    "GoogleAdsConnector",
    "LiveEntity",
]
