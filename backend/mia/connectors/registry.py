# SPDX-License-Identifier: AGPL-3.0-only

"""The connectors MIA ships: one factory per connector, in a fixed order.

``connector:contract`` runs every entry against its fake API (pagination, window split, idempotency,
error kinds, egress refusal); ``mia dev record <id>`` records fixtures from any entry. Source connectors
join with their phases (P4 onwards); a connector's ``contract_api`` names the fake API the contract drives.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Final

import pyarrow as pa

from mia.connectors.adapty import AdaptyConnector
from mia.connectors.adjust import AdjustConnector
from mia.connectors.admob import AdMobConnector
from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.apple_ads import AppleAdsConnector
from mia.connectors.applovin_max import AppLovinMaxConnector
from mia.connectors.appsflyer import AppsFlyerConnector
from mia.connectors.base.recorder import RecordableConnector
from mia.connectors.base.spec import ConnectorSpec, ReplacementSpec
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


_APP_KEY: Final = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9 _.-]{0,63}\Z")
"""The charset of a declared app key (a raw column or a ``fields_json`` key): it is written into view SQL."""


def raw_app_keys(connectors: Sequence[ConnectorFactory] = CONNECTORS) -> dict[str, tuple[str, ...]]:
    """``<source>__<stream>`` → where the stream's rows name their store item (``RAW_APP_KEYS``, P14.02).

    Each entry is an ordered list of raw columns or ``fields_json`` keys, first non-empty wins; the warehouse
    exposes the result as ``store_item_ref`` (``mia.warehouse.raw``). A key outside the charset or a stream
    the connector does not declare is refused.
    """
    out: dict[str, tuple[str, ...]] = {}
    for factory in connectors:
        connector = factory()
        declared: Mapping[str, Sequence[str]] = getattr(connector, "RAW_APP_KEYS", {})
        schemas: Mapping[str, pa.Schema] = getattr(connector, "RAW_SCHEMAS", {})
        for stream, keys in declared.items():
            if stream not in schemas:
                raise ValueError(f"{connector.id}: app keys for the undeclared stream {stream!r}")
            if not keys or any(not _APP_KEY.match(k) for k in keys):
                raise ValueError(f"{connector.id}__{stream}: an app key outside the allowed charset")
            out[f"{connector.id}__{stream}"] = tuple(keys)
    return out


def raw_replacements(connectors: Sequence[ConnectorFactory] = CONNECTORS) -> dict[str, ReplacementSpec]:
    """``<source>__<stream>`` → the stream's declared replacement rule (``connector.yaml``, V-02).

    The warehouse builds ``raw.<source>__<stream>__current`` from it (``mia.warehouse.raw_current``, P14.18).
    """
    out: dict[str, ReplacementSpec] = {}
    for factory in connectors:
        connector = factory()
        spec: ConnectorSpec | None = getattr(connector, "spec", None)
        if spec is None:
            continue
        for stream in spec.streams:
            out[f"{connector.id}__{stream.name}"] = stream.replacement
    return out


def raw_stream_docs(
    connectors: Sequence[ConnectorFactory] = CONNECTORS,
) -> dict[str, tuple[str, ReplacementSpec, int]]:
    """``<source>__<stream>`` → the stream's ``caveats``, replacement rule and ``restatement_days``
    (``connector.yaml``): the raw catalog documents its views from them (``mia.warehouse.raw_catalog``,
    P14.19)."""
    out: dict[str, tuple[str, ReplacementSpec, int]] = {}
    for factory in connectors:
        connector = factory()
        spec: ConnectorSpec | None = getattr(connector, "spec", None)
        if spec is None:
            continue
        for stream in spec.streams:
            out[f"{connector.id}__{stream.name}"] = (
                stream.caveats,
                stream.replacement,
                stream.restatement_days,
            )
    return out


PullAppRef = Callable[[str, str | None], str | None]
"""``(stream, source_revision)`` → the one store app a pull read, for records written without it."""


def pull_app_refs(connectors: Sequence[ConnectorFactory] = CONNECTORS) -> dict[str, PullAppRef]:
    """``source`` → the connector's ``pull_app_ref`` (P14.03): derives the app of an older per-app pull record
    that has no ``store_app_ref`` (e.g. a Play bucket file's package from its object name)."""
    out: dict[str, PullAppRef] = {}
    for factory in connectors:
        connector = factory()
        derive = getattr(connector, "pull_app_ref", None)
        if callable(derive):
            out[connector.id] = derive
    return out
