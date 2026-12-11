# SPDX-License-Identifier: AGPL-3.0-only

"""A connection's discovery and a project's bindings, shared by the panel and MCP (P17.07, R-MCP).

``run_discovery`` is the body of the panel's ``POST /api/connections/{id}/discover``
(``discoverConnection``), shared with the MCP tool ``connection_discover``: the connector lists what the
credential sees under a timeout, each part of a binding type the project model knows is kept once (the first
report wins), redacted of every credential value (S-01), with the project it is bound to. The names the
source reported are saved for the screens (``PartNameStore``, P13.26) and the connection's status follows the
call like a Test (a rejected credential marks it ``auth_error``). Nothing is written to the warehouse (T-01)
and the source is called only through its connector (T-07, U-05). Part labels, names and details are source
text: untrusted (S-08).

``add_binding`` and ``remove_binding`` are the bodies of ``POST`` and ``DELETE
/api/projects/{id}/bindings`` (``addProjectBinding``, ``removeProjectBinding``), shared with the MCP tool
``bindings_set``. The U-09 checks stay in ``ProjectStore``: a project-level connection of another project,
a campaign bound elsewhere, a store app registered in another project and a part the project already has
raise ``ProjectModelError`` with the text both surfaces show.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine

from mia.connectors.base.card import CardConnector, ReadableError
from mia.connectors.base.errors import ConnectorError
from mia.manage.connections import CALL_TIMEOUT_SECONDS, redacted_error, status_after, timeout_error
from mia.state.part_names import PartNameStore
from mia.state.projects import SELECTOR_TYPES, Connection, ProjectStore
from mia.vault import REDACTOR

__all__ = ["DiscoveredPart", "DiscoveryOutcome", "add_binding", "remove_binding", "run_discovery"]


@dataclass(frozen=True)
class DiscoveredPart:
    """One part the credential sees, redacted (S-01); ``project_id`` is the project it is bound to."""

    selector_type: str
    selector_value: str
    label: str
    name: str | None
    detail: str | None
    project_id: str | None


@dataclass(frozen=True)
class DiscoveryOutcome:
    """The parts in ``(selector_type, selector_value)`` order on a pass; the readable error on a failure."""

    ok: bool
    parts: tuple[DiscoveredPart, ...]
    error: ReadableError | None


async def run_discovery(
    engine: Engine,
    connector: CardConnector,
    connection: Connection,
    credential: Mapping[str, str],
    *,
    now: datetime,
) -> DiscoveryOutcome:
    """List what ``connection``'s saved ``credential`` sees (the panel's discovery, see the module doc)."""
    store = ProjectStore(engine)
    connection_id = connection.connection_id
    try:
        found = await asyncio.wait_for(connector.discover(dict(credential)), CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        failure: ConnectorError = timeout_error(connector.spec)
    except ConnectorError as exc:
        failure = exc
    else:
        owners = {
            (b.selector_type, b.selector_value): b.project_id
            for b in store.snapshot().bindings
            if b.connection_id == connection_id
        }
        parts: dict[tuple[str, str], DiscoveredPart] = {}
        for part in found:
            key = (part.selector_type, part.selector_value)
            if part.selector_type not in SELECTOR_TYPES or key in parts:
                continue  # a binding type the project model does not know cannot be marked
            parts[key] = DiscoveredPart(
                selector_type=part.selector_type,
                selector_value=part.selector_value,
                label=REDACTOR.redact(part.label),
                name=None if part.name is None else REDACTOR.redact(part.name),
                detail=None if part.detail is None else REDACTOR.redact(part.detail),
                project_id=owners.get(key),
            )
        PartNameStore(engine).save(
            connection_id, ((p.selector_type, p.selector_value, p.name, p.detail) for p in parts.values())
        )
        status_after(store, connection, None, now)
        return DiscoveryOutcome(ok=True, parts=tuple(parts[k] for k in sorted(parts)), error=None)
    status_after(store, connection, failure, now)
    return DiscoveryOutcome(ok=False, parts=(), error=redacted_error(failure, connector.spec))


def add_binding(
    store: ProjectStore, project_id: str, connection_id: str, selector_type: str, selector_value: str
) -> None:
    """Mark one part of a connection as the project's (a manual binding); ``ProjectModelError`` on refusal."""
    store.bind(project_id, connection_id, selector_type, selector_value, method="manual")


def remove_binding(
    store: ProjectStore, project_id: str, connection_id: str, selector_type: str, selector_value: str
) -> bool:
    """Unmark a part of a connection; ``False`` when the project has no such binding."""
    return store.unbind(project_id, connection_id, selector_type, selector_value)
