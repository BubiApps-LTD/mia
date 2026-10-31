# SPDX-License-Identifier: AGPL-3.0-only

"""C-07 Firebase / BigQuery bridge (deep mode): the GA4 export's daily tables →
``raw.bigquery_bridge__events`` → ``core.firebase_events``."""

from mia.connectors.bigquery_bridge.connector import (
    API_VERSION,
    EXTRACT_SCOPES,
    RAW_SCHEMAS,
    READ_SCOPES,
    BigQueryBridgeConnector,
    Dataset,
    dataset_of,
)
from mia.connectors.bigquery_bridge.events import EVENTS_SCHEMA

__all__ = [
    "API_VERSION",
    "EVENTS_SCHEMA",
    "EXTRACT_SCOPES",
    "RAW_SCHEMAS",
    "READ_SCOPES",
    "BigQueryBridgeConnector",
    "Dataset",
    "dataset_of",
]
