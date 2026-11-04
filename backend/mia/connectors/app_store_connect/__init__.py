# SPDX-License-Identifier: AGPL-3.0-only

"""C-04 App Store Connect: Sales & Trends and Finance report files, Analytics Reports, customer reviews and
the team's apps → ``raw.app_store_connect__*`` → ``core.store_sales``, ``core.store_reviews``,
``core.store_engagement_daily``, ``core.store_installs_daily``; price schedules and builds →
``hist.product_prices``, ``hist.app_builds`` (P7.11); custom product pages and product page experiments →
``hist.custom_product_pages``, ``hist.product_page_experiments`` (P4.23)."""

from mia.connectors.app_store_connect.connector import (
    API_VERSION,
    RAW_SCHEMAS,
    AppStoreConnectConnector,
    ReviewsResult,
)
from mia.connectors.app_store_connect.reports import FINANCE, REPORT_KINDS, SALES_REPORTS, SALES_SUMMARY

__all__ = [
    "API_VERSION",
    "FINANCE",
    "RAW_SCHEMAS",
    "REPORT_KINDS",
    "SALES_REPORTS",
    "SALES_SUMMARY",
    "AppStoreConnectConnector",
    "ReviewsResult",
]
