# SPDX-License-Identifier: AGPL-3.0-only

"""C-14 AppsFlyer: the Aggregate and Raw Data Pull APIs (v5) of the apps one V2 API token connection names,
with plan detection per app and stream → ``raw.appsflyer__*`` → ``core.mmp_aggregate_daily``,
``core.mmp_installs``, ``core.mmp_events``."""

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
    "SOURCE",
    "UNINSTALLS",
    "AppsFlyerConnector",
]
