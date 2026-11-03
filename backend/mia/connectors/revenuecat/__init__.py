# SPDX-License-Identifier: AGPL-3.0-only

"""C-01 RevenueCat: a nightly full project scan of customers, subscriptions, purchases, attributes and
products (REST), the Scheduled Data Exports Transactions files of the user's bucket, optional Charts and
optional webhooks; the daily offerings snapshot → ``hist.offerings`` (P7.13)."""

from mia.connectors.revenuecat.connector import API_VERSION, SCHEMAS, SOURCE, STREAMS, RevenueCatConnector

__all__ = ["API_VERSION", "SCHEMAS", "SOURCE", "STREAMS", "RevenueCatConnector"]
