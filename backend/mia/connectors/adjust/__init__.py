# SPDX-License-Identifier: AGPL-3.0-only

"""C-15 Adjust: the Report Service (``parquet_report``) of the app tokens one API token connection names,
with plan detection per app, its ``skad_*`` SKAN counts (``core.ad_apple_attribution_daily``), and the
raw CSV files of the cloud storage upload in the user's own bucket →
``raw.adjust__*`` → ``core.mmp_aggregate_daily``, ``core.mmp_installs``, ``core.mmp_events``."""

from mia.connectors.adjust.activities import ACTIVITY_SCHEMA
from mia.connectors.adjust.connector import (
    CAPABILITIES,
    RAW_SCHEMAS,
    SELECTOR_TYPE,
    SOURCE,
    AdjustConnector,
    UploadResult,
)
from mia.connectors.adjust.reports import (
    API_VERSION,
    ATTRIBUTION_SOURCE,
    COHORT_MATURITY,
    HISTORY_START,
    PLAN_ACCESS,
    RAW_ACTIVITIES,
    REPORT_DAILY,
    SKAD_DAILY,
)

__all__ = [
    "ACTIVITY_SCHEMA",
    "API_VERSION",
    "ATTRIBUTION_SOURCE",
    "CAPABILITIES",
    "COHORT_MATURITY",
    "HISTORY_START",
    "PLAN_ACCESS",
    "RAW_ACTIVITIES",
    "RAW_SCHEMAS",
    "REPORT_DAILY",
    "SELECTOR_TYPE",
    "SKAD_DAILY",
    "SOURCE",
    "AdjustConnector",
    "UploadResult",
]
