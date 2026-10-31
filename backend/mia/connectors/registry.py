# SPDX-License-Identifier: AGPL-3.0-only

"""The connectors MIA ships: one factory per connector, in a fixed order.

``connector:contract`` runs every entry against its fake API (pagination, window split, idempotency,
error kinds, egress refusal); ``mia dev record <id>`` records fixtures from any entry. Source connectors
join with their phases (P4 onwards); a connector's ``contract_api`` names the fake API the contract drives.
"""

from collections.abc import Callable, Sequence

from mia.connectors.base.recorder import RecordableConnector
from mia.connectors.ecb_fx import EcbFxConnector
from mia.connectors.revenuecat import RevenueCatConnector

ConnectorFactory = Callable[[], RecordableConnector]

CONNECTORS: Sequence[ConnectorFactory] = (EcbFxConnector, RevenueCatConnector)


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
