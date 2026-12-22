# SPDX-License-Identifier: AGPL-3.0-only

"""Built-in connections: the shipped sources that need no credential are always on (P14.06, ADR-0035).

Every shipped connector whose declaration says ``auth.type: none`` (today only C-17 ECB exchange rates) gets
one account-level connection with a fixed id (``builtin-<connector id with dashes>``), no owner project and
status ``active``. The writer adds it at app start, before the scheduler starts, so an install that predates
it gets it on upgrade; the call is idempotent. The scheduler then plans it like any other connection, without
a credential, and queues its declared history once.

A demo install gets none: the demo lake holds synthetic rates under the ECB's account ``ecb``, and a real
backfill would replace them and break the demo's known truths. The throwaway demo container
(``MIA_TRY=demo``) gets none either: ``create_app`` skips the call there (P21 review r1). An install that
picks the demo later keeps it; ``mia.state.demo`` treats it as reference data, never the owner's.

The built-in connection holds reference data only: no project owns it and nothing binds it, so it reaches no
project's data (U-09); its rates stay raw (U-01) and its egress host is the connector's allowlist (U-05).
"""

from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy import Engine

from mia.connectors.base.spec import AuthType, ConnectorSpec
from mia.state.projects import ProjectConflictError, ProjectStore
from mia.state.settings import get_setting
from mia.state.setup import MODE_KEY

__all__ = [
    "BUILTIN_ECB_FX",
    "BUILTIN_PREFIX",
    "builtin_connection_id",
    "ensure_builtin_connections",
    "is_builtin",
]

BUILTIN_PREFIX: Final = "builtin-"
BUILTIN_ECB_FX: Final = "builtin-ecb-fx"
"""The fixed id of the built-in ECB exchange rates connection."""


def builtin_connection_id(connector_id: str) -> str:
    """The fixed connection id of a built-in source (``ecb_fx`` → ``builtin-ecb-fx``)."""
    return BUILTIN_PREFIX + connector_id.replace("_", "-")


def is_builtin(connection_id: str) -> bool:
    """Whether ``connection_id`` names a built-in connection (it cannot be deleted or disconnected)."""
    return connection_id.startswith(BUILTIN_PREFIX)


def _no_credential(connector: Any) -> ConnectorSpec | None:
    spec = getattr(connector, "spec", None)
    if isinstance(spec, ConnectorSpec) and spec.auth.type is AuthType.NONE:
        return spec
    return None


def ensure_builtin_connections(engine: Engine, connectors: Mapping[str, Any]) -> list[str]:
    """Add the missing built-in connection of every shipped no-credential connector; the ids added.

    Nothing is added in demo mode (``setup.mode == "demo"``)."""
    if get_setting(engine, MODE_KEY) == "demo":
        return []
    store = ProjectStore(engine)
    existing = {c.connection_id for c in store.snapshot().connections}
    added: list[str] = []
    for connector in connectors.values():
        spec = _no_credential(connector)
        if spec is None:
            continue
        connection_id = builtin_connection_id(spec.id)
        if connection_id in existing:
            continue
        try:
            store.add_connection(
                connection_id,
                source=spec.id,
                level="account",
                display_name=spec.display_name,
                status="active",
            )
        except ProjectConflictError:
            continue  # another process added it first
        added.append(connection_id)
    return added
