# SPDX-License-Identifier: AGPL-3.0-only

"""C-13 AppLovin MAX: Revenue Reporting (``maxReport``) and User-Level Ad Revenue (aggregated CSV) with the
account's Report Key → ``raw.applovin_max__revenue_daily``, ``raw.applovin_max__user_revenue_daily`` →
``core.ad_revenue_daily``, ``core.user_ad_revenue``; both APIs serve only the last 45 days (V-06)."""

from mia.connectors.applovin_max.connector import (
    API_VERSION,
    RAW_SCHEMAS,
    RETENTION_DAYS,
    REVENUE_STREAM,
    USER_STREAM,
    AppLovinMaxConnector,
)

__all__ = [
    "API_VERSION",
    "RAW_SCHEMAS",
    "RETENTION_DAYS",
    "REVENUE_STREAM",
    "USER_STREAM",
    "AppLovinMaxConnector",
]
