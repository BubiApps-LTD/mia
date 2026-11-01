# SPDX-License-Identifier: AGPL-3.0-only

"""The connectors MIA ships: one factory per connector, in a fixed order.

``connector:contract`` runs every entry against its fake API (pagination, window split, idempotency,
error kinds, egress refusal); ``mia dev record <id>`` records fixtures from any entry. Source connectors
join with their phases (P4 onwards); a connector's ``contract_api`` names the fake API the contract drives.
"""

from collections.abc import Callable, Mapping, Sequence

import pyarrow as pa

from mia.connectors.adapty import AdaptyConnector
from mia.connectors.adjust import AdjustConnector
from mia.connectors.admob import AdMobConnector
from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.apple_ads import AppleAdsConnector
from mia.connectors.applovin_max import AppLovinMaxConnector
from mia.connectors.appsflyer import AppsFlyerConnector
from mia.connectors.base.recorder import RecordableConnector
from mia.connectors.bigquery_bridge import BigQueryBridgeConnector
from mia.connectors.ecb_fx import EcbFxConnector
from mia.connectors.ga4 import Ga4Connector
from mia.connectors.google_ads import GoogleAdsConnector
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.meta_ads import MetaAdsConnector
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.superwall import SuperwallConnector
from mia.connectors.tenjin import TenjinConnector
from mia.connectors.tiktok_ads import TikTokAdsConnector

ConnectorFactory = Callable[[], RecordableConnector]

CONNECTORS: Sequence[ConnectorFactory] = (
    EcbFxConnector,
    RevenueCatConnector,
    AppStoreConnectConnector,
    GooglePlayConnector,
    GoogleAdsConnector,
    MetaAdsConnector,
    AppleAdsConnector,
    Ga4Connector,
    BigQueryBridgeConnector,
    AdMobConnector,
    AppLovinMaxConnector,
    AdaptyConnector,
    SuperwallConnector,
    TikTokAdsConnector,
    AppsFlyerConnector,
    AdjustConnector,
    TenjinConnector,
)


def connector_by_id(
    connector_id: str, connectors: Sequence[ConnectorFactory] = CONNECTORS
) -> RecordableConnector:
    """A fresh instance of the connector ``connector_id``; ``KeyError`` when none has that id."""
    for factory in connectors:
        connector = factory()
        if connector.id == connector_id:
            return connector
    known = ", ".join(sorted(f().id for f in connectors)) or "none yet"
    raise KeyError(f"unknown connector {connector_id!r} (known: {known})")


def raw_schemas(connectors: Sequence[ConnectorFactory] = CONNECTORS) -> dict[str, pa.Schema]:
    """``<source>__<stream>`` → raw Arrow schema of every stream a connector declares in ``RAW_SCHEMAS``.

    The warehouse stands in an empty view for such a stream until its first pull (``mia.warehouse.raw``).
    """
    out: dict[str, pa.Schema] = {}
    for factory in connectors:
        connector = factory()
        declared: Mapping[str, pa.Schema] = getattr(connector, "RAW_SCHEMAS", {})
        for stream, schema in declared.items():
            out[f"{connector.id}__{stream}"] = schema
    return out
