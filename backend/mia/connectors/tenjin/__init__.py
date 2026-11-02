# SPDX-License-Identifier: AGPL-3.0-only

"""C-16 Tenjin: the Reporting Metrics API (``/v2/reports/spend`` and ``ad_revenue``) of the app ids one
access token connection names, with plan detection per app and stream → ``raw.tenjin__*`` →
``core.mmp_aggregate_daily``, ``core.ad_revenue_daily`` and, for Tenjin's cohort metrics
(``vendor_computed``), ``core.vendor_charts``; the SKAN reports (P6.11) →
``core.ad_apple_attribution_daily``."""

from mia.connectors.tenjin.connector import (
    CAPABILITIES,
    RAW_SCHEMAS,
    SELECTOR_TYPE,
    SOURCE,
    TenjinConnector,
)
from mia.connectors.tenjin.reports import (
    AD_REVENUE_DAILY,
    API_VERSION,
    COHORT_DAILY,
    COHORT_METRICS,
    COHORT_STRATEGY,
    HISTORY_START,
    PLAN_ACCESS,
    SKAN_STREAMS,
    SPEND_DAILY,
)

__all__ = [
    "AD_REVENUE_DAILY",
    "API_VERSION",
    "CAPABILITIES",
    "COHORT_DAILY",
    "COHORT_METRICS",
    "COHORT_STRATEGY",
    "HISTORY_START",
    "PLAN_ACCESS",
    "RAW_SCHEMAS",
    "SELECTOR_TYPE",
    "SKAN_STREAMS",
    "SOURCE",
    "SPEND_DAILY",
    "TenjinConnector",
]
