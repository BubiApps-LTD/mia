# SPDX-License-Identifier: AGPL-3.0-only

"""The connectors MIA ships: one factory per connector, in a fixed order.

``connector:contract`` runs every entry against its fake API (pagination, window split, idempotency,
error kinds, egress refusal); ``mia dev record <id>`` records fixtures from any entry. The first source
connectors join with their phases (P4 onwards); until then the list is empty and the contract suite runs
its reference fake connector only.
"""

from collections.abc import Callable, Sequence

from mia.connectors.base.recorder import RecordableConnector

ConnectorFactory = Callable[[], RecordableConnector]

CONNECTORS: Sequence[ConnectorFactory] = ()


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
