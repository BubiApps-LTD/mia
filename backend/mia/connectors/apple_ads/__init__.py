# SPDX-License-Identifier: AGPL-3.0-only

"""C-10 Apple Ads: Apple Ads Platform API 1.0 reports, insights, entities and audit history
(docs/connectors/apple-ads.md)."""

from mia.connectors.apple_ads.connector import API_VERSION, RAW_SCHEMAS, AppleAdsConnector
from mia.connectors.apple_ads.reports import REPORT_STREAMS

__all__ = ["API_VERSION", "RAW_SCHEMAS", "REPORT_STREAMS", "AppleAdsConnector"]
