# SPDX-License-Identifier: AGPL-3.0-only

"""Built-in connections: the shipped sources that need no credential (P14.06, ADR-0035).

Every shipped connector whose declaration says ``auth.type: none`` (today only C-17 ECB exchange rates) gets
one account-level connection with a fixed id (``builtin-<connector id with dashes>``), no owner project and
status ``active``. The writer adds it at app start, before the scheduler starts, so an install that predates
it gets it on upgrade; the call is idempotent. Once the install holds a real source, the scheduler plans it
like any other connection, without a credential, and queues its declared history once.

The connection is added at start, but it is planned and pulled only once the install holds a real source
(decision of 2026-12-25, ``builtin_pulls_on``). An install with only demo data, or none, makes no outbound
call; the demo's seeded rates serve demo answers. An install already in demo mode at start gets no
connection, and the throwaway demo container (``MIA_TRY=demo``) gets none either: ``create_app`` skips the
call there (P21 review r1). An install that picks the demo later keeps it; ``mia.state.demo`` treats it as
reference data, never the owner's.

The built-in connection holds reference data only: no project owns it and nothing binds it, so it reaches no
project's data (U-09); its rates stay raw (U-01) and its egress host is the connector's allowlist (U-05).
"""

from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy import Engine, func, select

from mia.connectors.base.spec import AuthType, ConnectorSpec
from mia.state.demo import holds_non_demo_data
from mia.state.projects import ProjectConflictError, ProjectStore
from mia.state.schema import jobs
from mia.state.settings import get_setting
from mia.state.setup import MODE_KEY

__all__ = [
    "BUILTIN_ECB_FX",
    "BUILTIN_PREFIX",
    "builtin_connection_id",
    "builtin_pulls_on",
    "ensure_builtin_connections",
    "finished_ecb_pulls",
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


def builtin_pulls_on(engine: Engine) -> bool:
    """Whether the built-in connections are planned and pulled: the install holds a real source.

    True once the real-data marker is set or a connection outside the demo set and the built-ins exists
    (``mia.state.demo.holds_non_demo_data``). False on an empty install, before any mode is chosen, and
    while only the demo's data is here: then MIA calls no built-in source's host (decision of 2026-12-25)."""
    return holds_non_demo_data(engine)


def finished_ecb_pulls(engine: Engine) -> tuple[int, str | None]:
    """The finished pull jobs of the built-in ECB connection and when the last one finished.

    The one fact behind every "earlier pulls" line (``mia doctor``, the MCP overviews, ``sync_status``). The
    lake cannot tell: the demo writes its own sample rates as ``ecb_fx/daily_rates`` pulls (P24.85)."""
    with engine.connect() as conn:
        done, last = conn.execute(
            select(func.count(), func.max(jobs.c.finished_at)).where(
                jobs.c.source_id == BUILTIN_ECB_FX,
                jobs.c.status == "done",
                jobs.c.kind.in_(("pull", "backfill", "gap_fill")),
            )
        ).one()
    return done, last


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
