# SPDX-License-Identifier: AGPL-3.0-only

"""C-06 Firebase / GA4 standard mode: the default Data API reports → ``raw.ga4__*`` →
``core.ga4_report_rows``; the definitions → ``meta.ga4_report_defs``."""

from mia.connectors.ga4.connector import API_VERSION, RAW_SCHEMAS, SCOPES, Ga4Connector
from mia.connectors.ga4.reports import DEFAULT_REPORTS, QuotaGuard, QuotaReserve, ReportDef

__all__ = [
    "API_VERSION",
    "DEFAULT_REPORTS",
    "RAW_SCHEMAS",
    "SCOPES",
    "Ga4Connector",
    "QuotaGuard",
    "QuotaReserve",
    "ReportDef",
]
