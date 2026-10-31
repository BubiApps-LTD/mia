# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat, REST path: a nightly full project scan of customers, subscriptions, purchases,
attributes and products."""

from mia.connectors.revenuecat.connector import API_VERSION, SCHEMAS, SOURCE, STREAMS, RevenueCatConnector

__all__ = ["API_VERSION", "SCHEMAS", "SOURCE", "STREAMS", "RevenueCatConnector"]
