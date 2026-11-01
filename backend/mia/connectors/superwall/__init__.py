# SPDX-License-Identifier: AGPL-3.0-only

"""C-03 Superwall: the Query API (read-only ClickHouse SQL) of one organization's applications: raw SDK
events, revenue events, Superwall's hourly summaries (vendor computed) and the measured history start."""

from mia.connectors.superwall.connector import (
    CAPABILITIES,
    RAW_SCHEMAS,
    SELECTOR_TYPE,
    SOURCE,
    SuperwallConnector,
)
from mia.connectors.superwall.query import (
    API_VERSION,
    EVENTS,
    HISTORY_START,
    HOURLY_SUMMARY,
    TABLES,
    TRANSACTIONS,
    SchemaDrift,
)

__all__ = [
    "API_VERSION",
    "CAPABILITIES",
    "EVENTS",
    "HISTORY_START",
    "HOURLY_SUMMARY",
    "RAW_SCHEMAS",
    "SELECTOR_TYPE",
    "SOURCE",
    "TABLES",
    "TRANSACTIONS",
    "SchemaDrift",
    "SuperwallConnector",
]
