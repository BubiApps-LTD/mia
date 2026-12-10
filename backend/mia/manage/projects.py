# SPDX-License-Identifier: AGPL-3.0-only

"""A project's create, edit and Overview parts, shared by the panel and MCP (P17.11, R-MCP).

``create_project`` and ``update_project`` are the bodies of ``POST /api/projects`` (``createProject``) and
``PATCH /api/projects/{id}`` (``updateProject``), shared with the MCP tools ``project_create`` and
``project_update``. Both check the same limits (name up to ``NAME_MAX`` characters, at most ``ALIASES_MAX``
aliases, a description up to ``DESCRIPTION_MAX``, an ISO 4217 currency hint) and raise ``ProjectModelError``
with the text both surfaces show. ``update_project`` changes only the fields named in ``sent``; ``None`` for
the description or the currency hint clears it, as does a blank description.

``delete_project`` is the body of ``DELETE /api/projects/{id}`` (``deleteProject``, P12.17), shared with the
MCP tool ``project_delete`` (P17.12): ``mia.state.project_deletion`` removes the project and every row of it,
raw lake files stay (U-04). ``refresh_after_delete`` then publishes a generation without the project; both
surfaces run it in the background after the delete.

``project_bindings`` and ``usable_connections`` are the Overview's bindings (with selector, method and the
name the source reported at the last discovery) and the connections the project may use (account-level ones
and its own project-level ones, never a credential, U-08); ``GET /api/projects/{id}`` and MCP
``project_overview`` both read them. Names are typed by people or reported by sources: untrusted (S-08).
"""

import logging
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine

from mia.state.part_names import PartNameStore
from mia.state.project_deletion import DeletedProject, NamedAccounts
from mia.state.project_deletion import delete_project as delete_project_rows
from mia.state.projects import ProjectModelError, ProjectSnapshot, ProjectStore
from mia.warehouse.publisher import Publisher

__all__ = [
    "ALIASES_MAX",
    "DESCRIPTION_MAX",
    "NAME_MAX",
    "BoundPart",
    "UsableConnection",
    "create_project",
    "delete_project",
    "project_bindings",
    "refresh_after_delete",
    "update_project",
    "usable_connections",
]

NAME_MAX = 200
"""The longest project name or alias (characters)."""
ALIASES_MAX = 50
DESCRIPTION_MAX = 2000
UPDATABLE = frozenset({"name", "aliases", "description", "reporting_currency_hint"})

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BoundPart:
    """One binding of the project: the part of a connection that is the project's."""

    connection_id: str
    source: str
    selector_type: str
    selector_value: str
    method: str
    """``auto`` (picked when an app was added through the connection) or ``manual``."""
    name: str | None
    """The name the source reported for the part at the last discovery (P13.26); untrusted (S-08)."""


@dataclass(frozen=True)
class UsableConnection:
    """A connection the project may use; never a credential (U-08)."""

    connection_id: str
    source: str
    level: str
    display_name: str
    status: str


def _check_limits(name: str | None, aliases: Collection[str] | None, description: str | None) -> None:
    if name is not None and len(name) > NAME_MAX:
        raise ProjectModelError(f"the project name must be at most {NAME_MAX} characters")
    if aliases is not None:
        if len(aliases) > ALIASES_MAX:
            raise ProjectModelError(f"at most {ALIASES_MAX} aliases")
        if any(len(a) > NAME_MAX for a in aliases):
            raise ProjectModelError(f"an alias must be at most {NAME_MAX} characters")
    if description is not None and len(description) > DESCRIPTION_MAX:
        raise ProjectModelError(f"the description must be at most {DESCRIPTION_MAX} characters")


def create_project(
    store: ProjectStore,
    name: str,
    *,
    aliases: Collection[str] = (),
    description: str | None = None,
    reporting_currency_hint: str | None = None,
) -> str:
    """A new project; returns its ID. Raises ``ProjectModelError`` with the panel's text."""
    _check_limits(name, aliases, description)
    return store.create_project(
        name, aliases=aliases, description=description, reporting_currency_hint=reporting_currency_hint
    )


def update_project(
    store: ProjectStore,
    project_id: str,
    sent: Iterable[str],
    *,
    name: str | None = None,
    aliases: Collection[str] | None = None,
    description: str | None = None,
    reporting_currency_hint: str | None = None,
) -> None:
    """Change the fields named in ``sent``; ``None`` (or a blank description) clears the optional ones.

    The same call twice gives the same state (idempotent)."""
    fields = set(sent)
    if fields - UPDATABLE:
        raise ProjectModelError(f"unknown project field: {sorted(fields - UPDATABLE)[0]}")
    if "name" in fields and name is None:
        raise ProjectModelError("the project name must not be empty")
    if "aliases" in fields and aliases is None:
        raise ProjectModelError("aliases must be a list")
    _check_limits(name, aliases, description)
    optional = {"description": description, "reporting_currency_hint": reporting_currency_hint}
    clear = [f for f, value in optional.items() if f in fields and value is None]
    if description is not None and not description.strip():
        clear.append("description")
    store.update_project(
        project_id,
        name=name if "name" in fields else None,
        aliases=aliases if "aliases" in fields else None,
        description=description if "description" in fields and description and description.strip() else None,
        reporting_currency_hint=reporting_currency_hint if "reporting_currency_hint" in fields else None,
        clear=clear,
    )


def delete_project(
    engine: Engine, project_id: str, *, named_accounts: NamedAccounts | None = None
) -> DeletedProject:
    """Delete the project and every row of it (P12.17, KR9); raw lake files stay (U-04).

    ``named_accounts`` gives the lake accounts its connections' credentials name, read before they go.
    Raises ``ProjectNotFoundError`` for an unknown project and ``ProjectConflictError`` while one of its ad
    changes is running or has an unknown outcome (S-05), each with the panel's text."""
    return delete_project_rows(engine, project_id, named_accounts=named_accounts)


def refresh_after_delete(folder: Path, engine: Engine, publisher: Publisher | None = None) -> None:
    """Publish a generation without the deleted project (the writer process, T-01) through the writer's
    publisher (P11.33). The publish is owed until it succeeds: a failure leaves the lake dirty and the
    publisher's loop publishes it, so the deletion never stays in the served generation (U-09)."""
    from mia.datadir import WAREHOUSE_FILE
    from mia.mcp.ga4_tool import refresh_warehouse

    if not (folder / WAREHOUSE_FILE).exists():
        return  # nothing is published yet, so nothing serves the project's data
    path = publisher or Publisher(lambda e: refresh_warehouse(folder, e), folder / "lake")
    try:
        path.publish(engine)
    except Exception:
        log.exception("the warehouse run after a project deletion failed; the publisher retries it")


def project_bindings(store: ProjectStore, snapshot: ProjectSnapshot, project_id: str) -> list[BoundPart]:
    """The project's bindings in the store's order, with the part names of the last discovery."""
    names = PartNameStore(store.engine).all()
    out = []
    for b in snapshot.bindings:
        if b.project_id != project_id:
            continue
        named = names.get((b.connection_id, b.selector_type, b.selector_value))
        out.append(
            BoundPart(
                connection_id=b.connection_id,
                source=b.source,
                selector_type=b.selector_type,
                selector_value=b.selector_value,
                method=b.method,
                name=None if named is None else named.name,
            )
        )
    return out


def usable_connections(snapshot: ProjectSnapshot, project_id: str) -> list[UsableConnection]:
    """Account-level connections and the project's own project-level ones (U-09: never another's)."""
    return [
        UsableConnection(
            connection_id=c.connection_id,
            source=c.source,
            level=c.level,
            display_name=c.display_name,
            status=c.status,
        )
        for c in snapshot.connections
        if c.level == "account" or c.owner_project_id == project_id
    ]
