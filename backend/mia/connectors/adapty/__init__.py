# SPDX-License-Identifier: AGPL-3.0-only

"""C-02 Adapty: the daily S3/GCS cloud export of one app (events and paywall visits, manual range exports
included, duplicates dropped by the models) and the optional Analytics Export API (vendor charts)."""

from mia.connectors.adapty.analytics import API_VERSION, CHARTS
from mia.connectors.adapty.connector import (
    ANALYTICS_STREAM,
    CAPABILITIES,
    RAW_SCHEMAS,
    SELECTOR_TYPE,
    SOURCE,
    AdaptyConnector,
)
from mia.connectors.adapty.export import EVENTS, PAYWALL_VISITS

__all__ = [
    "ANALYTICS_STREAM",
    "API_VERSION",
    "CAPABILITIES",
    "CHARTS",
    "EVENTS",
    "PAYWALL_VISITS",
    "RAW_SCHEMAS",
    "SELECTOR_TYPE",
    "SOURCE",
    "AdaptyConnector",
]
