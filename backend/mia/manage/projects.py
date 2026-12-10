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

``add_app``, ``update_app`` and ``remove_app`` are the bodies of ``POST /api/projects/{id}/apps``
(``addProjectApp``), ``PATCH /api/projects/{id}/apps/{app_id}`` (``updateProjectApp``) and ``DELETE
/api/projects/{id}/apps/{app_id}`` (``removeProjectApp``), shared with the MCP tools ``app_add``,
``app_update`` and ``app_remove`` (P17.13). ``parse_store_link`` is the panel's app dialog link reader
(``panel/src/projects/store-link.ts``, P13.09) in Python: an App Store link gives the numeric App Store ID,
a Google Play link the package name; the link is parsed, never fetched (U-05). A store key belongs to one app
of one project (U-09); an app picked through a connection binds that connection's ``store_app`` part, the
binding follows a key change and goes with the app.

``cv_schemas``, ``add_cv_schema`` and ``remove_cv_schema`` are the bodies of the Project SKAN tab's
``GET`` and ``POST /api/projects/{id}/cv-schemas`` (``listCvSchemas``, ``addCvSchema``) and ``DELETE
/api/projects/{id}/cv-schemas/{schema_id}`` (``removeCvSchema``), shared with the MCP tools
``cv_schemas_list``, ``cv_schema_add`` and ``cv_schema_remove`` (P17.16). A version holds from
``valid_from`` (00:00 UTC) until the app's next version; the meanings are stored as given and MIA computes
nothing from them (U-01); they are untrusted text (S-08).

``project_bindings`` and ``usable_connections`` are the Overview's bindings (with selector, method and the
name the source reported at the last discovery) and the connections the project may use (account-level ones
and its own project-level ones, never a credential, U-08); ``GET /api/projects/{id}`` and MCP
``project_overview`` both read them. Names are typed by people or reported by sources: untrusted (S-08).
"""

import logging
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Final, Literal
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy import Engine

from mia.state.part_names import PartNameStore
from mia.state.project_deletion import DeletedProject, NamedAccounts
from mia.state.project_deletion import delete_project as delete_project_rows
from mia.state.projects import (
    CvEntry,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.warehouse.publisher import Publisher

__all__ = [
    "ALIASES_MAX",
    "DESCRIPTION_MAX",
    "NAME_MAX",
    "BoundPart",
    "CvSchemaVersion",
    "StoreLink",
    "UsableConnection",
    "add_app",
    "add_cv_schema",
    "create_project",
    "cv_schemas",
    "delete_project",
    "link_update",
    "parse_store_link",
    "project_bindings",
    "refresh_after_delete",
    "remove_app",
    "remove_cv_schema",
    "update_app",
    "update_project",
    "usable_connections",
]

NAME_MAX = 200
"""The longest project name or alias (characters)."""
ALIASES_MAX = 50
DESCRIPTION_MAX = 2000
UPDATABLE = frozenset({"name", "aliases", "description", "reporting_currency_hint"})
APP_UPDATABLE = frozenset({"name", "store_key", "apple_adam_id"})
STORE_KEY_MAX = 255
_APPLE_HOSTS: Final = frozenset({"apps.apple.com", "itunes.apple.com"})
_LINK_ADAM_ID: Final = re.compile(r"/id([1-9][0-9]{0,19})(?:[/?#]|$)")
_BARE_ADAM_ID: Final = re.compile(r"[1-9][0-9]{0,19}")
_LINK_PACKAGE: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+")
_HAS_SCHEME: Final = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_PLATFORM_LABEL: Final = {"ios": "iOS", "android": "Android"}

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


@dataclass(frozen=True)
class CvSchemaVersion:
    """One conversion value schema version of an iOS app, with the start of the app's next version."""

    schema_id: str
    app_id: str
    valid_from: datetime
    valid_to: datetime | None
    """The start of the app's next version; ``None`` while this one is current."""
    note: str | None
    entries: tuple[CvEntry, ...]
    """Meanings in the owner's words (untrusted text, S-08)."""
    created_at: datetime


@dataclass(frozen=True)
class StoreLink:
    """The IDs a store link holds: an App Store ID (iOS) or a package name (Android)."""

    platform: Literal["ios", "android"]
    apple_adam_id: str | None = None
    package_name: str | None = None


def parse_store_link(text: str) -> StoreLink | None:
    """The IDs in an App Store or Google Play app link, or ``None`` for any other text (P13.09).

    The same rules as the panel's ``parseStoreLink``; a bare App Store ID is read as the panel's link field
    reads it. Parsed locally: nothing is fetched (U-05). The bundle ID of an iOS app is not in its link."""
    trimmed = text.strip() if isinstance(text, str) else ""
    if not trimmed or any(ch.isspace() or ord(ch) < 0x20 for ch in trimmed):
        return None
    if _BARE_ADAM_ID.fullmatch(trimmed):
        return StoreLink("ios", apple_adam_id=trimmed)
    try:
        parts = urlsplit(trimmed if _HAS_SCHEME.match(trimmed) else f"https://{trimmed}")
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - a malformed port makes the link invalid, as in the browser
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if host in _APPLE_HOSTS:
        match = _LINK_ADAM_ID.search(parts.path)
        return None if match is None else StoreLink("ios", apple_adam_id=match.group(1))
    if host == "play.google.com" and parts.path.rstrip("/") == "/store/apps/details":
        ids = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "id"]
        found = ids[0] if ids else ""
        if _LINK_PACKAGE.fullmatch(found) and len(found) <= STORE_KEY_MAX:
            return StoreLink("android", package_name=found)
    return None


def _link_ids(
    store_link: str, platform: str | None, apple_adam_id: str | None, package_name: str | None
) -> StoreLink:
    """The link's IDs, refused with the panel dialog's texts when they disagree with the other fields."""
    parsed = parse_store_link(store_link)
    if parsed is None:
        raise ProjectModelError("This is not an App Store or Google Play app link, or an App Store ID.")
    if platform is not None and platform != parsed.platform:
        raise ProjectModelError(
            f"This link is for {_PLATFORM_LABEL[parsed.platform]}; "
            f"this app is {_PLATFORM_LABEL.get(platform, platform)}."
        )
    if apple_adam_id and parsed.apple_adam_id and apple_adam_id.strip() != parsed.apple_adam_id:
        raise ProjectModelError("the App Store ID differs from the one in the store link")
    if package_name and parsed.package_name and package_name.strip() != parsed.package_name:
        raise ProjectModelError("the package name differs from the one in the store link")
    return parsed


def add_app(
    store: ProjectStore,
    project_id: str,
    *,
    name: str,
    platform: str | None = None,
    bundle_id: str | None = None,
    package_name: str | None = None,
    apple_adam_id: str | None = None,
    connection_id: str | None = None,
    store_link: str | None = None,
) -> str:
    """Register an app of the project; returns its ID. Raises ``ProjectModelError`` with the panel's text.

    ``store_link`` fills the platform and the App Store ID or package name as the panel's dialog does. An
    iOS app still needs its bundle ID (not in the link). Through ``connection_id`` the connection's
    ``store_app`` part is bound to the project too; a store key of any project's app is refused (U-09)."""
    if store_link is not None and store_link.strip():
        parsed = _link_ids(store_link, platform, apple_adam_id, package_name)
        platform = parsed.platform
        apple_adam_id = parsed.apple_adam_id or apple_adam_id
        package_name = parsed.package_name or package_name
        if platform == "ios" and not (bundle_id or "").strip():
            raise ProjectModelError("Enter the bundle ID: it is not in the App Store link.")
    if platform is None:
        raise ProjectModelError("give the platform (ios or android) or a store link")
    return store.add_app(
        project_id,
        platform=platform,
        name=name,
        bundle_id=bundle_id or None,
        package_name=package_name or None,
        apple_adam_id=apple_adam_id or None,
        connection_id=connection_id or None,
    )


def update_app(
    store: ProjectStore,
    project_id: str,
    app_id: str,
    sent: Iterable[str],
    *,
    name: str | None = None,
    store_key: str | None = None,
    apple_adam_id: str | None = None,
) -> None:
    """Change the fields named in ``sent`` (P13.09); ``None`` or a blank ``apple_adam_id`` clears it.

    The platform and the connection stay; a connection's ``store_app`` binding follows the new key. A key
    of another app is refused (U-09). The same call twice gives the same state (idempotent)."""
    fields = set(sent)
    if fields - APP_UPDATABLE:
        raise ProjectModelError(f"unknown app field: {sorted(fields - APP_UPDATABLE)[0]}")
    for field, value in (("name", name), ("store_key", store_key)):
        if field in fields and value is None:
            raise ProjectModelError(f"{field} must not be empty")
    adam = apple_adam_id.strip() if apple_adam_id is not None else None
    store.update_app(
        project_id,
        app_id,
        name=name if "name" in fields else None,
        store_key=store_key if "store_key" in fields else None,
        apple_adam_id=adam or None if "apple_adam_id" in fields else None,
        clear_adam_id="apple_adam_id" in fields and not adam,
    )


def link_update(snapshot: ProjectSnapshot, project_id: str, app_id: str, store_link: str) -> tuple[str, str]:
    """The field (``apple_adam_id`` or ``store_key``) and value an edit's store link sets, as the panel's
    edit dialog fills them; refused when the link is for the other platform."""
    found = next((a for a in snapshot.apps if a.app_id == app_id and a.project_id == project_id), None)
    if found is None:
        raise ProjectNotFoundError(f"app {app_id} does not exist in project {project_id}")
    parsed = _link_ids(store_link, found.platform, None, None)
    if parsed.apple_adam_id is not None:
        return "apple_adam_id", parsed.apple_adam_id
    assert parsed.package_name is not None  # noqa: S101 - parse_store_link sets one of the two
    return "store_key", parsed.package_name


def remove_app(store: ProjectStore, project_id: str, app_id: str) -> None:
    """Remove the app with its schemas; the ``store_app`` binding it created through a connection goes."""
    store.remove_app(project_id, app_id)


def cv_schemas(snapshot: ProjectSnapshot, project_id: str) -> list[CvSchemaVersion]:
    """The project's schema versions in the store's order; each ends where its app's next version starts."""
    mine = [v for v in snapshot.cv_schemas if v.project_id == project_id]

    def next_start(app_id: str, start: datetime) -> datetime | None:
        later = [w.valid_from for w in mine if w.app_id == app_id and w.valid_from > start]
        return min(later) if later else None

    return [
        CvSchemaVersion(
            schema_id=v.schema_id,
            app_id=v.app_id,
            valid_from=v.valid_from,
            valid_to=next_start(v.app_id, v.valid_from),
            note=v.note,
            entries=v.entries,
            created_at=v.created_at,
        )
        for v in mine
    ]


def add_cv_schema(
    store: ProjectStore,
    project_id: str,
    app_id: str,
    *,
    valid_from: date,
    entries: Iterable[CvEntry],
    note: str | None = None,
) -> str:
    """Enter a schema version of an iOS app from ``valid_from`` (00:00 UTC); returns its ID. Raises
    ``ProjectModelError`` with the panel's text (an unknown app, a non-iOS app, a start already taken)."""
    return store.add_cv_schema(
        project_id,
        app_id,
        valid_from=datetime.combine(valid_from, time(0), tzinfo=UTC),
        entries=entries,
        note=note,
    )


def remove_cv_schema(store: ProjectStore, project_id: str, schema_id: str) -> None:
    """Remove an entered version (the previous one then holds until the next); ``ProjectNotFoundError`` when
    the project has no such version."""
    store.remove_cv_schema(project_id, schema_id)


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
