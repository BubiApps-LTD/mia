# SPDX-License-Identifier: AGPL-3.0-only

"""Projects page endpoints (P2.04, J-03, docs/panel/panel.md#projects). Every route needs a session.

- ``GET /api/projects``: every project with its apps (the home page cards).
- ``POST /api/projects``: a new project (name, aliases, description, reporting currency hint).
- ``GET /api/projects/{id}``: one project with its apps, its source bindings and the connections it may use
  (account-level connections and its own project-level ones; never a credential, U-08), and the warehouse
  publish state (``warehouse``, P11.50) for the Overview's banner.
- ``PATCH /api/projects/{id}``: edit the name, aliases, description or currency hint.
- ``DELETE /api/projects/{id}``: delete the project and every row that belongs to it (P12.17, KR9,
  ``mia.state.project_deletion``); raw lake files stay (U-04) and a warehouse run starts in the background,
  so the next published generation no longer holds the project's data.
- ``POST /api/projects/{id}/apps``: an iOS app by bundle ID or an Android app by package name; through an
  account connection the connection's ``store_app`` part is bound to the project as well.
- ``PATCH /api/projects/{id}/apps/{app_id}``: edit an app's name, bundle ID/package name or App Store ID
  (P13.09); the platform and the connection stay, a connection's ``store_app`` binding follows the key.
- ``DELETE /api/projects/{id}/apps/{app_id}``: remove an app (and the store binding it created).
- ``GET /api/projects/{id}/apps/{app_id}/icon``: the app's stored icon; 404 until a connector supplies one,
  and the panel then draws the monogram (ADR-0035). The browser never contacts a store host (U-05).
- ``POST /api/projects/{id}/bindings``, ``DELETE /api/projects/{id}/bindings``: mark or unmark the part of a
  connection that belongs to the project (an ad account, a RevenueCat project...).
- ``GET /api/projects/{id}/cv-schemas``, ``POST`` and ``DELETE /api/projects/{id}/cv-schemas/{schema_id}``:
  the SKAN conversion value schemas the user enters for the project's iOS apps (P6.11), one version per app
  and start day; ``hist.conversion_value_schemas`` dates them.

Rows go to ``state.sqlite``; the next warehouse run copies them into ``core.projects``, ``core.apps`` and
``core.project_bindings`` (``mia.warehouse.projects``). A project's data never leaves its scope (U-09): a
project-level connection of another project cannot be bound, and a store key belongs to one project.
"""

import logging
from collections.abc import Mapping
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.manage import bindings as shared_bindings
from mia.panel_api.auth import require_session
from mia.panel_api.publish import WarehousePublish, published_view, warehouse_publish
from mia.state.part_names import PartName, PartNameStore
from mia.state.project_deletion import delete_project as delete_project_rows
from mia.state.projects import (
    App,
    Binding,
    Connection,
    CvEntry,
    CvSchema,
    Project,
    ProjectConflictError,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.warehouse.publisher import Publisher

__all__ = ["router"]

log = logging.getLogger(__name__)

SelectorType = Literal[
    "store_app",
    "ad_account",
    "campaign",
    "rc_project",
    "adapty_app",
    "superwall_app",
    "ga4_property",
    "bq_dataset",
    "ad_unit",
    "mmp_app",
    "repo",
]


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppInfo(_Body):
    app_id: str
    name: str
    platform: Literal["ios", "android"]
    bundle_id: str | None
    package_name: str | None
    apple_adam_id: str | None
    connection_id: str | None
    """The connection the app was picked through; ``None`` when entered by bundle ID/package name."""


class ProjectInfo(_Body):
    project_id: str
    name: str
    aliases: list[str]
    description: str | None
    reporting_currency_hint: str | None
    created_at: str
    apps: list[AppInfo]


class BindingInfo(_Body):
    connection_id: str
    source: str
    selector_type: str
    selector_value: str
    method: Literal["auto", "manual"]
    name: str | None = None
    """The name the source reported for the part at the last discovery (P13.26); untrusted text (S-08)."""


class ConnectionInfo(_Body):
    """A connection without any credential (U-08)."""

    connection_id: str
    source: str
    level: Literal["account", "project"]
    display_name: str
    status: str


class ProjectDetail(_Body):
    project: ProjectInfo
    bindings: list[BindingInfo]
    connections: list[ConnectionInfo]
    """Connections this project may use: account-level ones and its own project-level ones."""
    warehouse: WarehousePublish
    """The warehouse publish state (P11.32, P11.50): the Overview's banner while publishing fails."""


class ProjectDeleted(_Body):
    project_id: str
    deleted_connections: list[str]
    """The project's own (project-level) connections, deleted with it together with their saved keys."""
    revoked_tokens: list[str]
    """Restricted MCP tokens revoked because this project was the last one they could read."""


class ProjectCreate(_Body):
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    reporting_currency_hint: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class ProjectUpdate(_Body):
    """Only the fields sent change; ``null`` clears the description or the currency hint."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    aliases: list[str] | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    reporting_currency_hint: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class AppCreate(_Body):
    platform: Literal["ios", "android"]
    name: str = Field(min_length=1, max_length=200)
    bundle_id: str | None = Field(default=None, max_length=255)
    package_name: str | None = Field(default=None, max_length=255)
    apple_adam_id: str | None = Field(default=None, max_length=20)
    connection_id: str | None = Field(default=None, max_length=64)
    """Pick the app through this connection (its ``store_app`` part is bound to the project)."""


class AppUpdate(_Body):
    """Only the fields sent change; ``apple_adam_id: null`` clears the App Store ID (P13.09).

    ``store_key`` is the bundle ID of an iOS app or the package name of an Android app; the platform and
    the connection an app was picked through do not change (remove and add the app instead).
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    store_key: str | None = Field(default=None, min_length=1, max_length=255)
    apple_adam_id: str | None = Field(default=None, max_length=20)


class BindingCreate(_Body):
    connection_id: str = Field(min_length=1, max_length=64)
    selector_type: SelectorType
    selector_value: str = Field(min_length=1, max_length=255)


class CvEntryBody(_Body):
    postback_window: Literal[1, 2, 3]
    fine_value: int | None = Field(default=None, ge=0, le=63)
    coarse_value: Literal["low", "medium", "high"] | None = None
    meaning: str = Field(min_length=1, max_length=200)


class CvSchemaCreate(_Body):
    app_id: str = Field(min_length=1, max_length=64)
    valid_from: date
    """The first UTC day the schema applies to."""
    note: str | None = Field(default=None, max_length=200)
    entries: list[CvEntryBody] = Field(min_length=1, max_length=192)


class CvSchemaInfo(_Body):
    schema_id: str
    app_id: str
    valid_from: str
    """ISO 8601 UTC start."""
    valid_to: str | None
    """The start of the app's next version; ``None`` while this one is current."""
    note: str | None
    entries: list[CvEntryBody]
    created_at: str


# --- helpers ---------------------------------------------------------------------------------------------


def _store(request: Request) -> ProjectStore:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return ProjectStore(engine)


def _refused(exc: ProjectModelError) -> HTTPException:
    if isinstance(exc, ProjectNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, ProjectConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


def _app(a: App) -> AppInfo:
    return AppInfo(
        app_id=a.app_id,
        name=a.name,
        platform=a.platform,  # type: ignore[arg-type]  # the store admits only PLATFORMS
        bundle_id=a.bundle_id,
        package_name=a.package_name,
        apple_adam_id=a.apple_adam_id,
        connection_id=a.connection_id,
    )


def _project(p: Project, snapshot: ProjectSnapshot) -> ProjectInfo:
    return ProjectInfo(
        project_id=p.project_id,
        name=p.name,
        aliases=list(p.aliases),
        description=p.description,
        reporting_currency_hint=p.reporting_currency_hint,
        created_at=p.created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        apps=[_app(a) for a in snapshot.apps if a.project_id == p.project_id],
    )


def _binding(b: Binding, names: Mapping[tuple[str, str, str], PartName]) -> BindingInfo:
    named = names.get((b.connection_id, b.selector_type, b.selector_value))
    return BindingInfo(
        connection_id=b.connection_id,
        source=b.source,
        selector_type=b.selector_type,
        selector_value=b.selector_value,
        method=b.method,  # type: ignore[arg-type]  # the store admits only METHODS
        name=None if named is None else named.name,
    )


def _connection(c: Connection) -> ConnectionInfo:
    return ConnectionInfo(
        connection_id=c.connection_id,
        source=c.source,
        level=c.level,  # type: ignore[arg-type]  # the store admits only LEVELS
        display_name=c.display_name,
        status=c.status,
    )


def _detail(store: ProjectStore, project_id: str, request: Request) -> ProjectDetail:
    snapshot = store.snapshot()
    project = snapshot.project(project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    names = PartNameStore(store.engine).all()
    return ProjectDetail(
        project=_project(project, snapshot),
        bindings=[_binding(b, names) for b in snapshot.bindings if b.project_id == project_id],
        connections=[
            _connection(c)
            for c in snapshot.connections
            if c.level == "account" or c.owner_project_id == project_id
        ],
        warehouse=warehouse_publish(store.engine, published_view(request)),
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _schemas(store: ProjectStore, project_id: str) -> list[CvSchemaInfo]:
    snapshot = store.snapshot()
    if snapshot.project(project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    mine = [v for v in snapshot.cv_schemas if v.project_id == project_id]

    def next_start(v: CvSchema) -> str | None:
        later = [w.valid_from for w in mine if w.app_id == v.app_id and w.valid_from > v.valid_from]
        return _iso(min(later)) if later else None

    return [
        CvSchemaInfo(
            schema_id=v.schema_id,
            app_id=v.app_id,
            valid_from=_iso(v.valid_from),
            valid_to=next_start(v),
            note=v.note,
            entries=[
                CvEntryBody(
                    postback_window=e.postback_window,  # type: ignore[arg-type]  # the store admits 1-3
                    fine_value=e.fine_value,
                    coarse_value=e.coarse_value,  # type: ignore[arg-type]  # the store admits COARSE_VALUES
                    meaning=e.meaning,
                )
                for e in v.entries
            ],
            created_at=_iso(v.created_at),
        )
        for v in mine
    ]


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/projects", tags=["projects"], dependencies=[Depends(require_session)])


@router.get("", operation_id="listProjects")
async def list_projects(request: Request) -> list[ProjectInfo]:
    """Every project with its apps, in project id order."""
    snapshot = _store(request).snapshot()
    return [_project(p, snapshot) for p in snapshot.projects]


@router.post("", operation_id="createProject", status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, request: Request) -> ProjectDetail:
    """A new project; its apps and sources are added next."""
    store = _store(request)
    try:
        project_id = store.create_project(
            body.name,
            aliases=body.aliases,
            description=body.description,
            reporting_currency_hint=body.reporting_currency_hint,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


@router.get("/{project_id}", operation_id="getProject")
async def get_project(project_id: str, request: Request) -> ProjectDetail:
    """The project with its apps, source bindings and the connections it may use."""
    return _detail(_store(request), project_id, request)


@router.patch("/{project_id}", operation_id="updateProject")
async def update_project(project_id: str, body: ProjectUpdate, request: Request) -> ProjectDetail:
    """Edit the name, aliases, description or reporting currency hint."""
    store = _store(request)
    sent = body.model_fields_set
    if "name" in sent and body.name is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the project name must not be empty")
    if "aliases" in sent and body.aliases is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "aliases must be a list")
    clear = [f for f in ("description", "reporting_currency_hint") if f in sent and getattr(body, f) is None]
    if body.description is not None and not body.description.strip():
        clear.append("description")
    try:
        store.update_project(
            project_id,
            name=body.name,
            aliases=body.aliases,
            description=body.description if body.description and body.description.strip() else None,
            reporting_currency_hint=body.reporting_currency_hint,
            clear=clear,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


def _refresh_after_delete(folder: Path, engine: Engine, publisher: Publisher | None = None) -> None:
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


@router.delete("/{project_id}", operation_id="deleteProject")
async def delete_project(project_id: str, request: Request, background: BackgroundTasks) -> ProjectDeleted:
    """Delete the project and every row that belongs to it (P12.17, KR9); raw lake files stay (U-04).

    Its bindings, apps, schemas, repositories, saved GA4 reports, write proposals with their audit, and its
    project-level connections with their saved keys go; account-level connections stay. Refused (409) while
    one of its approved ad changes is running or has an unknown outcome (S-05).
    """
    store = _store(request)
    try:
        # the accounts the project's connections' credentials name, read before the credentials go
        named = getattr(request.app.state, "named_lake_accounts", None)
        deleted = delete_project_rows(store.engine, project_id, named_accounts=named)
    except ProjectModelError as exc:
        raise _refused(exc) from None
    folder = getattr(request.app.state, "data_dir", None)
    if isinstance(folder, Path):
        publisher = getattr(request.app.state, "publisher", None)
        background.add_task(_refresh_after_delete, folder, store.engine, publisher)
    return ProjectDeleted(
        project_id=deleted.project_id,
        deleted_connections=list(deleted.connections),
        revoked_tokens=list(deleted.revoked_tokens),
    )


@router.post("/{project_id}/apps", operation_id="addProjectApp", status_code=status.HTTP_201_CREATED)
async def add_app(project_id: str, body: AppCreate, request: Request) -> ProjectDetail:
    """An app by bundle ID/package name, or picked through a connection (binds its ``store_app`` part)."""
    store = _store(request)
    try:
        store.add_app(
            project_id,
            platform=body.platform,
            name=body.name,
            bundle_id=body.bundle_id or None,
            package_name=body.package_name or None,
            apple_adam_id=body.apple_adam_id or None,
            connection_id=body.connection_id or None,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


@router.patch("/{project_id}/apps/{app_id}", operation_id="updateProjectApp")
async def update_app(project_id: str, app_id: str, body: AppUpdate, request: Request) -> ProjectDetail:
    """Edit the app's name, store key or App Store ID; 409 when the key belongs to another app (U-09)."""
    store = _store(request)
    sent = body.model_fields_set
    for field in ("name", "store_key"):
        if field in sent and getattr(body, field) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} must not be empty")
    adam = body.apple_adam_id.strip() if body.apple_adam_id is not None else None
    try:
        store.update_app(
            project_id,
            app_id,
            name=body.name,
            store_key=body.store_key,
            apple_adam_id=adam or None,
            clear_adam_id="apple_adam_id" in sent and not adam,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


@router.get(
    "/{project_id}/apps/{app_id}/icon",
    operation_id="getProjectAppIcon",
    responses={status.HTTP_404_NOT_FOUND: {"description": "No stored icon: the panel draws the monogram"}},
)
async def app_icon(project_id: str, app_id: str, request: Request) -> Response:
    """The app's stored icon. No connector stores icons yet, so this is 404 for every app (ADR-0035)."""
    snapshot = _store(request).snapshot()
    if not any(a.app_id == app_id and a.project_id == project_id for a in snapshot.apps):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"app {app_id} does not exist in project {project_id}")
    raise HTTPException(status.HTTP_404_NOT_FOUND, "no icon is stored for this app")


@router.delete("/{project_id}/apps/{app_id}", operation_id="removeProjectApp")
async def remove_app(project_id: str, app_id: str, request: Request) -> ProjectDetail:
    """Remove the app; a store binding it created through a connection goes with it."""
    store = _store(request)
    try:
        store.remove_app(project_id, app_id)
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


@router.post("/{project_id}/bindings", operation_id="addProjectBinding", status_code=status.HTTP_201_CREATED)
async def add_binding(project_id: str, body: BindingCreate, request: Request) -> ProjectDetail:
    """Mark one part of a connection (an ad account, a RevenueCat project...) as this project's."""
    store = _store(request)
    try:
        # the same steps as MCP bindings_set(add) (P17.07, R-MCP)
        shared_bindings.add_binding(
            store, project_id, body.connection_id, body.selector_type, body.selector_value
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _detail(store, project_id, request)


@router.delete("/{project_id}/bindings", operation_id="removeProjectBinding")
async def remove_binding(
    project_id: str,
    request: Request,
    connection_id: Annotated[str, Query(min_length=1, max_length=64)],
    selector_type: Annotated[SelectorType, Query()],
    selector_value: Annotated[str, Query(min_length=1, max_length=255)],
) -> ProjectDetail:
    """Unmark a part of a connection; 404 when the project has no such binding."""
    store = _store(request)
    # the same steps as MCP bindings_set(remove) (P17.07, R-MCP)
    if not shared_bindings.remove_binding(store, project_id, connection_id, selector_type, selector_value):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the project has no such binding")
    return _detail(store, project_id, request)


@router.get("/{project_id}/cv-schemas", operation_id="listCvSchemas")
async def list_cv_schemas(project_id: str, request: Request) -> list[CvSchemaInfo]:
    """The conversion value schema versions entered for the project's iOS apps, by app and start."""
    return _schemas(_store(request), project_id)


@router.post("/{project_id}/cv-schemas", operation_id="addCvSchema", status_code=status.HTTP_201_CREATED)
async def add_cv_schema(project_id: str, body: CvSchemaCreate, request: Request) -> list[CvSchemaInfo]:
    """Enter a schema version of an iOS app: from ``valid_from`` (00:00 UTC) until its next version."""
    store = _store(request)
    try:
        store.add_cv_schema(
            project_id,
            body.app_id,
            valid_from=datetime.combine(body.valid_from, time(0), tzinfo=UTC),
            entries=[
                CvEntry(e.postback_window, e.fine_value, e.coarse_value, e.meaning) for e in body.entries
            ],
            note=body.note,
        )
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _schemas(store, project_id)


@router.delete("/{project_id}/cv-schemas/{schema_id}", operation_id="removeCvSchema")
async def remove_cv_schema(project_id: str, schema_id: str, request: Request) -> list[CvSchemaInfo]:
    """Remove an entered schema version (the previous version then holds until the next one)."""
    store = _store(request)
    try:
        store.remove_cv_schema(project_id, schema_id)
    except ProjectModelError as exc:
        raise _refused(exc) from None
    return _schemas(store, project_id)
