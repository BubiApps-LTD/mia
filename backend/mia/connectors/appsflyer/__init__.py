# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer: the Aggregate and Raw Data Pull APIs (v5) of the apps one V2 API token connection names,
with plan detection per app and stream → ``raw.appsflyer__*`` → ``core.mmp_aggregate_daily``,
``core.mmp_installs``, ``core.mmp_events``; the SKAN aggregated performance report (v3) of iOS apps →
``core.ad_apple_attribution_daily``."""

from mia.connectors.appsflyer.connector import (
    CAPABILITIES,
    RAW_SCHEMAS,
    SELECTOR_TYPE,
    SOURCE,
    AppsFlyerConnector,
)
from mia.connectors.appsflyer.reports import (
    AD_REVENUE,
    AGG_GEO,
    AGG_PARTNERS,
    API_VERSION,
    DATA_STREAMS,
    IN_APP_EVENTS,
    INSTALLS,
    MAX_ROWS,
    ORGANIC_IN_APP_EVENTS,
    ORGANIC_INSTALLS,
    PLAN_ACCESS,
    SKAN_DAILY,
    UNINSTALLS,
)

__all__ = [
    "AD_REVENUE",
    "AGG_GEO",
    "AGG_PARTNERS",
    "API_VERSION",
    "CAPABILITIES",
    "DATA_STREAMS",
    "INSTALLS",
    "IN_APP_EVENTS",
    "MAX_ROWS",
    "ORGANIC_INSTALLS",
    "ORGANIC_IN_APP_EVENTS",
    "PLAN_ACCESS",
    "RAW_SCHEMAS",
    "SELECTOR_TYPE",
    "SKAN_DAILY",
    "SOURCE",
    "UNINSTALLS",
    "AppsFlyerConnector",
]
