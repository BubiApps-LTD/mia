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

``bind_owned_parts`` (P24.30) runs after a passed Test, panel or MCP, and after a passed Test and save: a
project-only connection whose pulls read bound parts (``bound_selector``, a RevenueCat key's projects) gets
every reached part of that selector type that no project holds bound to its owner (``method="auto"``), so
it syncs without the owner marking a part it cannot give to anyone else. A discovery failure is logged
redacted and leaves the wait for a binding (P11.51); a part another project holds stays there (U-09); an
account-level connection is never bound automatically. The source is called only through its connector.
"""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine

from mia.connectors.base.card import CardConnector, ReadableError
from mia.connectors.base.errors import ConnectorError
from mia.manage.connections import CALL_TIMEOUT_SECONDS, redacted_error, status_after, timeout_error
from mia.state.part_names import PartNameStore
from mia.state.projects import SELECTOR_TYPES, Connection, ProjectModelError, ProjectStore
from mia.vault import REDACTOR

__all__ = [
    "DiscoveredPart",
    "DiscoveryOutcome",
    "add_binding",
    "bind_owned_parts",
    "remove_binding",
    "run_discovery",
]

_log = logging.getLogger(__name__)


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


async def bind_owned_parts(
    engine: Engine, connector: object, connection: Connection, credential: Mapping[str, str]
) -> tuple[tuple[str, str], ...]:
    """Bind what a project-only connection's key reaches to its owner (see the module doc, P24.30).

    Returns the ``(selector_type, selector_value)`` pairs bound now; ``()`` when the connection is not
    project-only, its connector reads no bound part, discovery fails or every reached part is held."""
    selector = getattr(connector, "bound_selector", None)
    owner = connection.owner_project_id
    discover = getattr(connector, "discover", None)
    if connection.level != "project" or owner is None or not isinstance(selector, str) or discover is None:
        return ()
    try:
        found = await asyncio.wait_for(discover(dict(credential)), CALL_TIMEOUT_SECONDS)
    except (TimeoutError, ConnectorError) as exc:
        _log.warning(
            "automatic binding of %s skipped: %s",
            connection.connection_id,
            REDACTOR.redact(f"{type(exc).__name__}: {exc}"),
        )
        return ()
    store = ProjectStore(engine)
    held = {
        (b.selector_type, b.selector_value)
        for b in store.snapshot().bindings
        if b.connection_id == connection.connection_id
    }
    bound: list[tuple[str, str]] = []
    names: list[tuple[str, str, str | None, str | None]] = []
    for part in found:
        key = (part.selector_type, part.selector_value)
        if part.selector_type != selector or key in held:
            continue
        held.add(key)
        try:
            store.bind(owner, connection.connection_id, selector, part.selector_value, method="auto")
        except ProjectModelError as exc:  # held elsewhere since the snapshot (U-09): it stays there
            reason = REDACTOR.redact(str(exc))
            _log.warning("automatic binding of %s skipped: %s", connection.connection_id, reason)
            continue
        bound.append(key)
        names.append(
            (
                part.selector_type,
                part.selector_value,
                None if part.name is None else REDACTOR.redact(part.name),
                None if part.detail is None else REDACTOR.redact(part.detail),
            )
        )
    if names:
        PartNameStore(engine).save(connection.connection_id, names)
    return tuple(bound)
