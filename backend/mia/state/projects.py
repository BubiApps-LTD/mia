# SPDX-License-Identifier: AGPL-3.0-only

"""The project model in ``state.sqlite`` (U-09, ADR-0021): projects, connections and bindings.

A **project** is the user's product. A **connection** is one saved credential of a source, either
account-level (it sees many projects: App Store Connect, Meta Ads…) or project-level (it belongs to one
project: a RevenueCat project key…). A **binding** says which part of a connection belongs to a project
(``selector_type`` + ``selector_value``: an ad account, a campaign, a store app…).

These rows are the only input from which models derive ``project_id``; raw data never carries it. A
campaign is bound to at most one project per connection, and ``assign_campaign`` replaces the previous
binding, so the next warehouse run moves the campaign's whole history to the new project.

An **app** (P2.04, J-03) is one iOS or Android app of a project, entered by bundle ID/package name or picked
through a connection; picking it through a connection also binds that connection's ``store_app`` part to
the project. A store key belongs to one project only.

A **repo** (P8.01) is one GitHub repository of a project (its app, its backend, a shared package), read
through one account-level ``github`` connection (a fine-grained PAT). ``paths`` lists the monorepo subpaths
that belong to the project (empty = the whole repository) and ``role`` says what the repository is. The
binding also records the connection's ``repo`` part in ``project_bindings``, so the connection counts as
the project's. The same repository may serve several projects (a shared package), once per project.

A **conversion value schema** (P6.11) is what the fine and coarse SKAN conversion values of one iOS app of
the project meant from a day on, entered by the user in the panel (an app whose values are set by its own
code or by a tool MIA cannot read). Each entry names a postback window (1-3), a fine value (0-63, window 1
only) and/or a coarse value (low, medium, high) and the user's meaning (untrusted text, S-08). A version is
valid until the app's next entered version; an app has at most one version per ``valid_from``.

Connection rows hold no secret: the credential lives in the vault (U-08). A sealed credential given to
``add_connection`` or ``set_connection_status`` is saved in the same transaction as the row or the status
(P11.17-P11.18 review r2), so a saved key never outlives a failed status write, nor a row its refused key.
``snapshot`` returns every row in a fixed order, which is what the writer copies into the warehouse
(``mia.warehouse.projects``).
"""

import json
import re
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import ColumnElement, Engine, Table, and_, delete, func, insert, or_, select, update
from sqlalchemy import Connection as SAConnection
from sqlalchemy.exc import IntegrityError

from mia.scheduler.model import JobStatus, to_text
from mia.state.db import immediate
from mia.state.demo import note_repository_in
from mia.state.records import credential_record_id, save_in
from mia.state.schema import (
    apps,
    connections,
    cv_schemas,
    deleted_lake_accounts,
    ga4_saved_reports,
    jobs,
    project_bindings,
    project_repos,
    projects,
    settings,
)
from mia.vault import SealedRecord

CREDENTIAL_FIELDS_KEY: Final = "connections.credential_fields."
"""``settings`` key prefix (``+ connection id``): a connection's filled credential field names (P11.52)."""
CREDENTIAL_ERRORS: Final = frozenset({"auth", "permission"})
"""``jobs.error_kind`` values a passed connection test or a later good job of the connection resolves."""
LEVELS: Final = ("account", "project")
SELECTOR_TYPES: Final = (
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
)
ASSIGNABLE: Final = ("campaign", "store_app", "ad_unit")
"""The parts the Unassigned page assigns to a project with one click (P2.07)."""
METHODS: Final = ("auto", "manual")
PLATFORMS: Final = ("ios", "android")
REPO_ROLES: Final = ("app", "backend", "shared")
REPO_SOURCE: Final = "github"
"""The connector id of a repo connection (an account-level fine-grained PAT, P8.01)."""
MAX_REPO_PATHS: Final = 50
COARSE_VALUES: Final = ("low", "medium", "high")
MAX_CV_ENTRIES: Final = 64 * 3
"""At most one entry per fine value of window 1 plus coarse entries: a generous bound on a schema's size."""
MEANING_MAX: Final = 200

_ID: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SOURCE: Final = re.compile(r"[a-z][a-z0-9_]*")
_CURRENCY: Final = re.compile(r"[A-Z]{3}")
_BUNDLE_ID: Final = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_PACKAGE_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+")
_ADAM_ID: Final = re.compile(r"[1-9][0-9]{0,19}")
_KEY_MAX: Final = 255
_REPO: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
_PATH_PART: Final = re.compile(r"[^\x00-\x1f\x7f\\]{1,255}")
_PATH_MAX: Final = 1024


class ProjectModelError(ValueError):
    """A project, connection, app or binding that would break the project model."""


class ProjectConflictError(ProjectModelError):
    """The row already exists or its key is taken (by this or another project)."""


class ProjectNotFoundError(ProjectModelError):
    """The project, connection or app does not exist."""


@dataclass(frozen=True)
class Project:
    project_id: str
    name: str
    aliases: tuple[str, ...]
    description: str | None
    reporting_currency_hint: str | None
    created_at: datetime


@dataclass(frozen=True)
class Connection:
    connection_id: str
    source: str
    level: str
    owner_project_id: str | None
    display_name: str
    status: str
    expires_at: datetime | None


@dataclass(frozen=True)
class Binding:
    project_id: str
    connection_id: str
    source: str
    """The connection's source (connector id), repeated so models need no join to connections."""
    selector_type: str
    selector_value: str
    method: str


@dataclass(frozen=True)
class App:
    app_id: str
    project_id: str
    name: str
    platform: str
    bundle_id: str | None
    package_name: str | None
    apple_adam_id: str | None
    connection_id: str | None
    """The connection the app was picked through; ``None`` when entered by bundle ID/package name."""
    created_at: datetime


@dataclass(frozen=True)
class ProjectRepo:
    project_id: str
    repo: str
    """``owner/name`` as GitHub reports it."""
    connection_id: str
    default_branch: str
    paths: tuple[str, ...]
    """Monorepo subpaths that belong to the project (repo-relative, POSIX); empty = the whole repository."""
    role: str
    created_at: datetime


@dataclass(frozen=True)
class CvEntry:
    postback_window: int
    """1, 2 or 3."""
    fine_value: int | None
    """0-63; window 1 only."""
    coarse_value: str | None
    """low, medium or high."""
    meaning: str
    """What the value stands for, in the user's words (untrusted text)."""


@dataclass(frozen=True)
class CvSchema:
    schema_id: str
    project_id: str
    app_id: str
    valid_from: datetime
    entries: tuple[CvEntry, ...]
    note: str | None
    created_at: datetime


@dataclass(frozen=True)
class Ga4Definition:
    """An agent GA4 definition a project ran or saved with ``source_query_ga4`` (``ga4_saved_reports``,
    P14.24); the writer copies it into ``core.ga4_agent_report_defs``."""

    project_id: str
    property_id: str
    report_def_id: str
    kind: str
    title: str
    definition_json: str
    saved: bool
    scheduled: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DeletedAccount:
    """A lake account of a deleted project's own connection (KARAR review r1, KR9): the warehouse leaves its
    pulls made up to ``deleted_at`` out of ``raw``; the raw files stay (U-04)."""

    source: str
    account_id: str
    deleted_at: datetime


@dataclass(frozen=True)
class ProjectSnapshot:
    projects: tuple[Project, ...] = ()
    connections: tuple[Connection, ...] = ()
    bindings: tuple[Binding, ...] = ()
    apps: tuple[App, ...] = ()
    repos: tuple[ProjectRepo, ...] = ()
    cv_schemas: tuple[CvSchema, ...] = ()
    deleted_accounts: tuple[DeletedAccount, ...] = ()
    ga4_definitions: tuple[Ga4Definition, ...] = ()
    """Every agent GA4 definition a project ran or saved (P14.24), by project, property and id."""
    credential_fields: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """(connection id, filled credential field names) of the connections whose names are recorded (P11.52):
    names only, never a value (U-08). ``meta.capabilities`` reads them for configuration entries (P14.14)."""

    def project(self, project_id: str) -> Project | None:
        return next((p for p in self.projects if p.project_id == project_id), None)

    def fields_of(self, connection_id: str) -> frozenset[str] | None:
        """The connection's recorded credential field names; ``None`` when not recorded yet."""
        names = next((n for cid, n in self.credential_fields if cid == connection_id), None)
        return None if names is None else frozenset(names)


def checked_text(moment: datetime) -> str:
    """``connections.credential_checked_at`` text (ISO 8601 UTC, seconds; P15.05)."""
    return _iso(moment)


def resolve_credential_errors(conn: SAConnection, connection_id: str, at: datetime) -> None:
    """Keep the passed test at ``at`` on the connection's credential errors that had none yet (P15.31).

    Called in the transaction that sets ``connections.credential_checked_at``: that column holds only the
    newest test, and an error is resolved by the first one after it."""
    checked = checked_text(at)
    conn.execute(
        update(jobs)
        .where(
            jobs.c.source_id == connection_id,
            jobs.c.status == JobStatus.FAILED.value,
            jobs.c.error_kind.in_(sorted(CREDENTIAL_ERRORS)),
            jobs.c.credential_checked_at.is_(None),
            jobs.c.finished_at < to_text(_when(checked)),
        )
        .values(credential_checked_at=checked)
    )


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ProjectModelError("times must be timezone-aware (V-03)")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ProjectModelError(message)


def _identifier(value: str, what: str) -> str:
    _check(isinstance(value, str) and _ID.fullmatch(value) is not None, f"{what} must match {_ID.pattern}")
    return value


def _check_credential(connection_id: str, credential: SealedRecord | None) -> None:
    """A credential saved with a connection's row is that connection's record, never another's (U-09)."""
    if credential is not None:
        _check(
            credential.record_id == credential_record_id(connection_id),
            f"the credential is not the record of connection {connection_id}",
        )


def _label(value: str, what: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    _check(bool(text), f"{what} must not be empty")
    return text


class ProjectStore:
    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        # P17 review r1: a change reads (owner, conflicts) before it writes; a deferred transaction's write
        # fails at once with SQLITE_BUSY_SNAPSHOT when another connection committed meanwhile (the
        # service's loops), so every write transaction takes the write lock when it begins
        self._writes = immediate(engine)
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def engine(self) -> Engine:
        """The ``state.sqlite`` engine, for the stores that sit next to the project model."""
        return self._engine

    # --- projects -----------------------------------------------------------------------------------------

    def create_project(
        self,
        name: str,
        *,
        project_id: str | None = None,
        aliases: Iterable[str] = (),
        description: str | None = None,
        reporting_currency_hint: str | None = None,
    ) -> str:
        pid = (
            _identifier(project_id, "project_id") if project_id is not None else f"p-{uuid.uuid4().hex[:12]}"
        )
        values = {
            "project_id": pid,
            "name": _label(name, "the project name"),
            "aliases": _aliases(aliases),
            "description": _description(description),
            "reporting_currency_hint": _currency(reporting_currency_hint),
            "created_at": _iso(self._clock()),
        }
        self._insert(projects, values, f"project {pid} already exists")
        return pid

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        aliases: Iterable[str] | None = None,
        description: str | None = None,
        reporting_currency_hint: str | None = None,
        clear: Iterable[str] = (),
    ) -> None:
        """Change the given fields; ``clear`` names optional fields (description, currency hint) to empty."""
        cleared = set(clear)
        _check(
            cleared <= {"description", "reporting_currency_hint"},
            "only description and reporting_currency_hint can be cleared",
        )
        values: dict[str, str | None] = {}
        if name is not None:
            values["name"] = _label(name, "the project name")
        if aliases is not None:
            values["aliases"] = _aliases(aliases)
        if description is not None:
            values["description"] = _description(description)
        if reporting_currency_hint is not None:
            values["reporting_currency_hint"] = _currency(reporting_currency_hint)
        for field in cleared:
            values[field] = None
        with self._writes.begin() as conn:
            self._require_project(conn, project_id)
            if values:
                conn.execute(update(projects).where(projects.c.project_id == project_id).values(values))

    # --- apps ---------------------------------------------------------------------------------------------

    def add_app(
        self,
        project_id: str,
        *,
        platform: str,
        name: str,
        bundle_id: str | None = None,
        package_name: str | None = None,
        apple_adam_id: str | None = None,
        connection_id: str | None = None,
        app_id: str | None = None,
    ) -> str:
        """Register one app of ``project_id``; through a connection it also binds the ``store_app`` part.

        An iOS app has a bundle ID (and through a connection its numeric App Store ID, which is the
        ``store_app`` the connection reports); an Android app has a package name. A store key already
        registered for any project is refused (U-09).
        """
        _check(platform in PLATFORMS, f"platform must be one of {', '.join(PLATFORMS)}")
        aid = _identifier(app_id, "app_id") if app_id is not None else f"a-{uuid.uuid4().hex[:12]}"
        if platform == "ios":
            _check(package_name is None, "an iOS app has a bundle ID, not a package name")
            bundle_id = _store_key(bundle_id, _BUNDLE_ID, "the bundle ID")
            if apple_adam_id is not None:
                apple_adam_id = _store_key(apple_adam_id, _ADAM_ID, "the App Store ID")
            if connection_id is not None:
                _check(
                    apple_adam_id is not None,
                    "an iOS app picked through a connection needs its App Store ID",
                )
            store_ref = apple_adam_id
        else:
            _check(bundle_id is None and apple_adam_id is None, "an Android app has a package name only")
            package_name = _store_key(package_name, _PACKAGE_NAME, "the package name")
            store_ref = package_name
        values = {
            "app_id": aid,
            "project_id": project_id,
            "name": _label(name, "the app name"),
            "platform": platform,
            "bundle_id": bundle_id,
            "package_name": package_name,
            "apple_adam_id": apple_adam_id,
            "connection_id": connection_id,
            "created_at": _iso(self._clock()),
        }
        with self._writes.begin() as conn:
            if connection_id is None:
                self._require_project(conn, project_id)
            else:
                self._check_owner(conn, project_id, connection_id)
            keys = [
                column == value
                for column, value in (
                    (apps.c.app_id, aid),
                    (apps.c.bundle_id, bundle_id),
                    (apps.c.package_name, package_name),
                    (apps.c.apple_adam_id, apple_adam_id),
                )
                if value is not None
            ]
            taken = conn.execute(select(apps.c.project_id).where(or_(*keys))).first()
            if taken is not None:
                where = "this project" if taken.project_id == project_id else "another project"
                raise ProjectConflictError(f"this app is already registered for {where}")
            conn.execute(insert(apps).values(values))
            if connection_id is not None and store_ref is not None:
                self._bind_store_app(conn, project_id, connection_id, store_ref)
        return aid

    def update_app(
        self,
        project_id: str,
        app_id: str,
        *,
        name: str | None = None,
        store_key: str | None = None,
        apple_adam_id: str | None = None,
        clear_adam_id: bool = False,
    ) -> None:
        """Edit an app's name, its store key (bundle ID or package name) or its App Store ID (P13.09).

        The platform and the connection stay. A store key already registered for another app is refused
        (U-09); when the app was picked through a connection, its ``store_app`` binding follows the new
        App Store ID (iOS) or package name (Android), and an iOS app keeps an App Store ID.
        """
        a = apps.c
        with self._writes.begin() as conn:
            row = conn.execute(select(apps).where(a.app_id == app_id, a.project_id == project_id)).first()
            if row is None:
                raise ProjectNotFoundError(f"app {app_id} does not exist in project {project_id}")
            values: dict[str, str | None] = {}
            if name is not None:
                values["name"] = _label(name, "the app name")
            ios = row.platform == "ios"
            if store_key is not None:
                if ios:
                    values["bundle_id"] = _store_key(store_key, _BUNDLE_ID, "the bundle ID")
                else:
                    values["package_name"] = _store_key(store_key, _PACKAGE_NAME, "the package name")
            if apple_adam_id is not None or clear_adam_id:
                _check(ios, "an Android app has a package name only")
                adam = None if clear_adam_id else _store_key(apple_adam_id, _ADAM_ID, "the App Store ID")
                _check(
                    adam is not None or row.connection_id is None,
                    "an iOS app picked through a connection needs its App Store ID",
                )
                values["apple_adam_id"] = adam
            keys = [
                getattr(a, column) == value
                for column, value in values.items()
                if column in ("bundle_id", "package_name", "apple_adam_id") and value is not None
            ]
            if keys:
                taken = conn.execute(select(a.project_id).where(a.app_id != app_id, or_(*keys))).first()
                if taken is not None:
                    where = "this project" if taken.project_id == project_id else "another project"
                    raise ProjectConflictError(f"this app is already registered for {where}")
            if not values:
                return
            conn.execute(update(apps).where(a.app_id == app_id).values(values))
            old_ref = row.apple_adam_id if ios else row.package_name
            new_ref = values.get("apple_adam_id" if ios else "package_name", old_ref)
            if row.connection_id is not None and new_ref != old_ref:
                b = project_bindings.c
                if old_ref is not None:
                    conn.execute(
                        delete(project_bindings).where(
                            b.project_id == project_id,
                            b.connection_id == row.connection_id,
                            b.selector_type == "store_app",
                            b.selector_value == old_ref,
                        )
                    )
                if new_ref is not None:
                    self._bind_store_app(conn, project_id, row.connection_id, new_ref)

    def remove_app(self, project_id: str, app_id: str) -> None:
        """Remove the app; the ``store_app`` binding it created through a connection goes with it."""
        a = apps.c
        with self._writes.begin() as conn:
            row = conn.execute(select(apps).where(a.app_id == app_id, a.project_id == project_id)).first()
            if row is None:
                raise ProjectNotFoundError(f"app {app_id} does not exist in project {project_id}")
            conn.execute(delete(cv_schemas).where(cv_schemas.c.app_id == app_id))
            conn.execute(delete(apps).where(a.app_id == app_id))
            ref = row.apple_adam_id if row.platform == "ios" else row.package_name
            if row.connection_id is not None and ref is not None:
                b = project_bindings.c
                conn.execute(
                    delete(project_bindings).where(
                        b.project_id == project_id,
                        b.connection_id == row.connection_id,
                        b.selector_type == "store_app",
                        b.selector_value == ref,
                    )
                )

    # --- conversion value schemas -------------------------------------------------------------------------

    def add_cv_schema(
        self,
        project_id: str,
        app_id: str,
        *,
        valid_from: datetime,
        entries: Iterable[CvEntry],
        note: str | None = None,
    ) -> str:
        """Enter a conversion value schema version of an iOS app of the project; returns its id."""
        checked = check_cv_entries(entries)
        when = _iso(valid_from)
        text = note.strip() if isinstance(note, str) and note.strip() else None
        _check(text is None or len(text) <= MEANING_MAX, f"the note is at most {MEANING_MAX} characters")
        sid = uuid.uuid4().hex
        with self._writes.begin() as conn:
            self._require_project(conn, project_id)
            app = conn.execute(
                select(apps.c.platform).where(apps.c.app_id == app_id, apps.c.project_id == project_id)
            ).first()
            if app is None:
                raise ProjectNotFoundError(f"app {app_id} does not exist in project {project_id}")
            _check(app.platform == "ios", "conversion value schemas exist only for iOS apps (SKAdNetwork)")
            c = cv_schemas.c
            taken = conn.execute(select(c.schema_id).where(c.app_id == app_id, c.valid_from == when)).first()
            if taken is not None:
                raise ProjectConflictError("this app already has a schema version starting at that time")
            conn.execute(
                insert(cv_schemas).values(
                    schema_id=sid,
                    project_id=project_id,
                    app_id=app_id,
                    valid_from=when,
                    entries=json.dumps(
                        [
                            {
                                "postback_window": e.postback_window,
                                "fine_value": e.fine_value,
                                "coarse_value": e.coarse_value,
                                "meaning": e.meaning,
                            }
                            for e in checked
                        ]
                    ),
                    note=text,
                    created_at=_iso(self._clock()),
                )
            )
        return sid

    def remove_cv_schema(self, project_id: str, schema_id: str) -> None:
        c = cv_schemas.c
        with self._writes.begin() as conn:
            result = conn.execute(
                delete(cv_schemas).where(c.schema_id == schema_id, c.project_id == project_id)
            )
        if result.rowcount == 0:
            raise ProjectNotFoundError(f"schema {schema_id} does not exist in project {project_id}")

    # --- connections --------------------------------------------------------------------------------------

    def add_connection(
        self,
        connection_id: str,
        *,
        source: str,
        level: str,
        display_name: str,
        owner_project_id: str | None = None,
        status: str = "active",
        expires_at: datetime | None = None,
        credential: SealedRecord | None = None,
        identity_hash: str | None = None,
    ) -> str:
        """Add a connection; with ``credential`` (its sealed key) the row and the key commit together, and a
        key the vault's fence refuses (``VaultError``) leaves no row behind. ``identity_hash`` is the tested
        credential's salted identity (P11.49, ``mia.state.identity``)."""
        _identifier(connection_id, "connection_id")
        _check(_SOURCE.fullmatch(source) is not None, f"source must match {_SOURCE.pattern}")
        _check(level in LEVELS, f"level must be one of {', '.join(LEVELS)}")
        if level == "project":
            _check(owner_project_id is not None, "a project-level connection needs its owner project")
        else:
            _check(owner_project_id is None, "an account-level connection has no owner project")
        values = {
            "connection_id": connection_id,
            "source": source,
            "level": level,
            "owner_project_id": owner_project_id,
            "display_name": _label(display_name, "the connection name"),
            "status": _label(status, "the connection status"),
            "expires_at": _iso(expires_at) if expires_at is not None else None,
            "created_at": _iso(self._clock()),
            "identity_hash": identity_hash,
        }
        _check_credential(connection_id, credential)
        try:
            with self._writes.begin() as conn:
                conn.execute(insert(connections).values(values))
                if credential is not None:
                    save_in(conn, credential)
        except IntegrityError as exc:
            raise ProjectConflictError(
                f"connection {connection_id} already exists or its owner is unknown"
            ) from exc
        return connection_id

    def connection_status(self, connection_id: str) -> str | None:
        """The connection's recorded status (``auth_error`` holds its pulls, J-09); ``None`` if unknown."""
        with self._engine.connect() as conn:
            value = conn.execute(
                select(connections.c.status).where(connections.c.connection_id == connection_id)
            ).scalar_one_or_none()
        return None if value is None else str(value)

    def set_connection_status(
        self, connection_id: str, status: str, *, credential: SealedRecord | None = None
    ) -> None:
        """Record what the last connection test found (``active``, ``auth_error``...; J-02, J-09).

        With ``credential`` (a replaced key, sealed) the key and this status commit together or not at all
        (P11.17-P11.18 review r2): a failed status write keeps the saved key, a refused key keeps the status.
        """
        value = _label(status, "the connection status")
        _check_credential(connection_id, credential)
        with self._writes.begin() as conn:
            result = conn.execute(
                update(connections).where(connections.c.connection_id == connection_id).values(status=value)
            )
            if result.rowcount == 0:
                raise ProjectNotFoundError(f"connection {connection_id} does not exist")
            if credential is not None:
                save_in(conn, credential)

    def mark_credential_checked(self, connection_id: str, at: datetime | None = None) -> None:
        """Record that the connection's credential passed a connection test at ``at`` (default: now, P15.05).

        The connection page reads it to mark an earlier ``auth``/``permission`` sync error resolved; each
        such error keeps the first test after it (``resolve_credential_errors``, P15.31)."""
        moment = at if at is not None else self._clock()
        with self._writes.begin() as conn:
            result = conn.execute(
                update(connections)
                .where(connections.c.connection_id == connection_id)
                .values(credential_checked_at=checked_text(moment))
            )
            if result.rowcount == 0:
                raise ProjectNotFoundError(f"connection {connection_id} does not exist")
            resolve_credential_errors(conn, connection_id, moment)

    def renew_connection(self, connection_id: str, *, status: str, expires_at: datetime | None) -> None:
        """A replaced credential was tested: record its status and its expiry (``None`` = none reported)."""
        values = {
            "status": _label(status, "the connection status"),
            "expires_at": _iso(expires_at) if expires_at is not None else None,
        }
        with self._writes.begin() as conn:
            result = conn.execute(
                update(connections).where(connections.c.connection_id == connection_id).values(values)
            )
        if result.rowcount == 0:
            raise ProjectNotFoundError(f"connection {connection_id} does not exist")

    # --- repos --------------------------------------------------------------------------------------------

    def bind_repo(
        self,
        project_id: str,
        connection_id: str,
        repo: str,
        *,
        default_branch: str,
        role: str,
        paths: Iterable[str] = (),
        within: Collection[str] | None = None,
    ) -> None:
        """Bind GitHub ``repo`` (``owner/name``) to ``project_id`` through the connection ``connection_id``.

        The connection must be an account-level ``github`` connection; a repository is bound once per project
        (compared without case, as GitHub does). The connection's ``repo`` part is bound to the project too.
        ``within`` (a project-restricted caller's projects): a connection a project outside them binds a
        repository through is "not found", checked in the transaction that saves the binding (U-09).
        """
        name = _repo(repo)
        values = {
            "project_id": project_id,
            "repo": name,
            "connection_id": connection_id,
            "default_branch": _branch(default_branch),
            "paths": json.dumps(normalize_repo_paths(paths)),
            "role": _role(role),
            "created_at": _iso(self._clock()),
        }
        r = project_repos.c
        with self._writes.begin() as conn:
            self._check_repo_connection(conn, project_id, connection_id)
            if within is not None:
                foreign = conn.execute(
                    select(r.project_id).where(
                        r.connection_id == connection_id, r.project_id.not_in(sorted(within))
                    )
                ).first()
                if foreign is not None:
                    raise ProjectNotFoundError(
                        f"GitHub connection {connection_id!r} not found in this project; "
                        "connections_list(source=github) lists them"
                    )
            taken = conn.execute(
                select(r.repo).where(r.project_id == project_id, func.lower(r.repo) == name.lower())
            ).first()
            if taken is not None:
                raise ProjectConflictError(f"repository {taken.repo} is already bound to this project")
            conn.execute(insert(project_repos).values(values))
            note_repository_in(conn, name)  # P21.04: a non-demo repository is real data
            b = project_bindings.c
            present = conn.execute(
                select(b.project_id).where(
                    b.project_id == project_id,
                    b.connection_id == connection_id,
                    b.selector_type == "repo",
                    b.selector_value == name,
                )
            ).first()
            if present is None:
                conn.execute(
                    insert(project_bindings).values(
                        self._binding(project_id, connection_id, "repo", name, "manual")
                    )
                )

    def update_repo(
        self,
        project_id: str,
        repo: str,
        *,
        role: str | None = None,
        paths: Iterable[str] | None = None,
    ) -> None:
        """Change the role or the monorepo paths of a bound repository."""
        values: dict[str, str] = {}
        if role is not None:
            values["role"] = _role(role)
        if paths is not None:
            values["paths"] = json.dumps(normalize_repo_paths(paths))
        r = project_repos.c
        with self._writes.begin() as conn:
            name = self._bound_repo(conn, project_id, repo)
            if values:
                conn.execute(
                    update(project_repos).where(r.project_id == project_id, r.repo == name).values(values)
                )

    def unbind_repo(self, project_id: str, repo: str) -> None:
        """Remove the repository from the project, with the connection's ``repo`` part it bound."""
        r, b = project_repos.c, project_bindings.c
        with self._writes.begin() as conn:
            name = self._bound_repo(conn, project_id, repo)
            row = conn.execute(
                select(r.connection_id).where(r.project_id == project_id, r.repo == name)
            ).one()
            conn.execute(delete(project_repos).where(r.project_id == project_id, r.repo == name))
            conn.execute(
                delete(project_bindings).where(
                    b.project_id == project_id,
                    b.connection_id == row.connection_id,
                    b.selector_type == "repo",
                    b.selector_value == name,
                )
            )

    # --- bindings -----------------------------------------------------------------------------------------

    def bind(
        self,
        project_id: str,
        connection_id: str,
        selector_type: str,
        selector_value: str,
        *,
        method: str = "manual",
    ) -> None:
        """Give ``project_id`` one part of a connection; a campaign already bound elsewhere is refused.

        A ``store_app`` registered as an app of another project is refused too (U-09, P2.13): the store key
        belongs to that project, and a second binding would turn the part into a conflict.
        """
        values = self._binding(project_id, connection_id, selector_type, selector_value, method)
        with self._writes.begin() as conn:
            self._check_owner(conn, project_id, connection_id)
            if selector_type == "store_app":
                self._refuse_foreign_app(conn, project_id, values["selector_value"])
            try:
                conn.execute(insert(project_bindings).values(values))
            except IntegrityError as exc:
                raise ProjectConflictError(
                    f"{selector_type} {selector_value} of {connection_id} is already bound"
                    " (use assign_campaign to move a campaign)"
                ) from exc
            if selector_type == "repo":
                note_repository_in(conn, str(values["selector_value"]))  # P21.04

    def assign_campaign(
        self, connection_id: str, campaign_id: str, project_id: str, *, method: str = "manual"
    ) -> None:
        """Bind a campaign to ``project_id``, replacing its binding to any other project (re-binding)."""
        values = self._binding(project_id, connection_id, "campaign", campaign_id, method)
        with self._writes.begin() as conn:
            self._check_owner(conn, project_id, connection_id)
            conn.execute(
                delete(project_bindings).where(self._campaign(connection_id, values["selector_value"]))
            )
            conn.execute(insert(project_bindings).values(values))

    def assign_part(
        self, project_id: str, connection_id: str, selector_type: str, selector_value: str
    ) -> None:
        """The Unassigned flow (P2.07): give one campaign, store app or ad unit to ``project_id`` only.

        Every binding of the same part on a connection of the same source is replaced by one manual binding,
        so a part bound to several projects (a conflict, which mixes into none) ends up in exactly one. A
        store app registered as an app of another project stays there (U-09; remove the app first).
        """
        _check(selector_type in ASSIGNABLE, f"selector_type must be one of {', '.join(ASSIGNABLE)}")
        values = self._binding(project_id, connection_id, selector_type, selector_value, "manual")
        value = values["selector_value"]
        b, c = project_bindings.c, connections.c
        with self._writes.begin() as conn:
            self._check_owner(conn, project_id, connection_id)
            if selector_type == "store_app":
                self._refuse_foreign_app(conn, project_id, value)
            source = select(c.source).where(c.connection_id == connection_id).scalar_subquery()
            same_source = select(c.connection_id).where(c.source == source)
            conn.execute(
                delete(project_bindings).where(
                    b.selector_type == selector_type,
                    b.selector_value == value,
                    b.connection_id.in_(same_source),
                )
            )
            conn.execute(insert(project_bindings).values(values))

    def unassign_campaign(self, connection_id: str, campaign_id: str) -> bool:
        with self._writes.begin() as conn:
            result = conn.execute(delete(project_bindings).where(self._campaign(connection_id, campaign_id)))
        return result.rowcount > 0

    def unbind(self, project_id: str, connection_id: str, selector_type: str, selector_value: str) -> bool:
        """Remove one binding; a GitHub ``repo`` part takes the project's repository registration with it.

        ``project_repos`` is what repo sync and the repo read tools authorize from (P8.02, P8.03), so
        unbinding the mirrored ``repo`` part in the Sources tab revokes the repository like ``unbind_repo``.
        """
        c, r = project_bindings.c, project_repos.c
        with self._writes.begin() as conn:
            result = conn.execute(
                delete(project_bindings).where(
                    c.project_id == project_id,
                    c.connection_id == connection_id,
                    c.selector_type == selector_type,
                    c.selector_value == selector_value,
                )
            )
            if selector_type == "repo" and result.rowcount > 0:
                conn.execute(
                    delete(project_repos).where(
                        r.project_id == project_id,
                        r.connection_id == connection_id,
                        func.lower(r.repo) == selector_value.lower(),
                    )
                )
        return result.rowcount > 0

    # --- reading ------------------------------------------------------------------------------------------

    def snapshot(self) -> ProjectSnapshot:
        """Every project, connection and binding, in a fixed order (T-04)."""
        p, c, b = projects.c, connections.c, project_bindings.c
        with self._engine.connect() as conn:
            project_rows = conn.execute(select(projects).order_by(p.project_id)).all()
            connection_rows = conn.execute(select(connections).order_by(c.connection_id)).all()
            binding_rows = conn.execute(
                select(project_bindings, c.source)
                .join(connections, c.connection_id == b.connection_id)
                .order_by(b.project_id, b.connection_id, b.selector_type, b.selector_value)
            ).all()
            app_rows = conn.execute(select(apps).order_by(apps.c.project_id, apps.c.app_id)).all()
            repo_rows = conn.execute(
                select(project_repos).order_by(project_repos.c.project_id, project_repos.c.repo)
            ).all()
            schema_rows = conn.execute(
                select(cv_schemas).order_by(cv_schemas.c.app_id, cv_schemas.c.valid_from)
            ).all()
            d = deleted_lake_accounts.c
            deleted_rows = conn.execute(
                select(deleted_lake_accounts).order_by(d.source, d.account_id, d.deleted_at)
            ).all()
            g = ga4_saved_reports.c
            definition_rows = conn.execute(
                select(ga4_saved_reports).order_by(g.project_id, g.property_id, g.report_def_id)
            ).all()
            field_rows = conn.execute(
                select(settings.c.key, settings.c.value)
                .where(settings.c.key.startswith(CREDENTIAL_FIELDS_KEY, autoescape=True))
                .order_by(settings.c.key)
            ).all()
        return ProjectSnapshot(
            projects=tuple(
                Project(
                    project_id=r.project_id,
                    name=r.name,
                    aliases=tuple(json.loads(r.aliases)),
                    description=r.description,
                    reporting_currency_hint=r.reporting_currency_hint,
                    created_at=_when(r.created_at),
                )
                for r in project_rows
            ),
            connections=tuple(
                Connection(
                    connection_id=r.connection_id,
                    source=r.source,
                    level=r.level,
                    owner_project_id=r.owner_project_id,
                    display_name=r.display_name,
                    status=r.status,
                    expires_at=_when(r.expires_at) if r.expires_at is not None else None,
                )
                for r in connection_rows
            ),
            bindings=tuple(
                Binding(
                    project_id=r.project_id,
                    connection_id=r.connection_id,
                    source=r.source,
                    selector_type=r.selector_type,
                    selector_value=r.selector_value,
                    method=r.method,
                )
                for r in binding_rows
            ),
            apps=tuple(
                App(
                    app_id=r.app_id,
                    project_id=r.project_id,
                    name=r.name,
                    platform=r.platform,
                    bundle_id=r.bundle_id,
                    package_name=r.package_name,
                    apple_adam_id=r.apple_adam_id,
                    connection_id=r.connection_id,
                    created_at=_when(r.created_at),
                )
                for r in app_rows
            ),
            repos=tuple(
                ProjectRepo(
                    project_id=r.project_id,
                    repo=r.repo,
                    connection_id=r.connection_id,
                    default_branch=r.default_branch,
                    paths=tuple(json.loads(r.paths)),
                    role=r.role,
                    created_at=_when(r.created_at),
                )
                for r in repo_rows
            ),
            cv_schemas=tuple(
                CvSchema(
                    schema_id=r.schema_id,
                    project_id=r.project_id,
                    app_id=r.app_id,
                    valid_from=_when(r.valid_from),
                    entries=tuple(CvEntry(**e) for e in json.loads(r.entries)),
                    note=r.note,
                    created_at=_when(r.created_at),
                )
                for r in schema_rows
            ),
            deleted_accounts=tuple(
                DeletedAccount(r.source, r.account_id, datetime.fromisoformat(r.deleted_at))
                for r in deleted_rows
            ),
            ga4_definitions=tuple(
                Ga4Definition(
                    project_id=r.project_id,
                    property_id=r.property_id,
                    report_def_id=r.report_def_id,
                    kind=r.kind,
                    title=r.title,
                    definition_json=r.definition_json,
                    saved=bool(r.saved),
                    scheduled=bool(r.scheduled),
                    created_at=datetime.fromisoformat(r.created_at),
                    updated_at=datetime.fromisoformat(r.updated_at),
                )
                for r in definition_rows
            ),
            credential_fields=tuple(
                (str(r.key).removeprefix(CREDENTIAL_FIELDS_KEY), tuple(sorted(str(n) for n in names)))
                for r in field_rows
                if isinstance(names := json.loads(r.value), list)
            ),
        )

    # -------------------------------------------------------------------------------------------------------

    def _binding(
        self, project_id: str, connection_id: str, selector_type: str, selector_value: str, method: str
    ) -> dict[str, str]:
        _check(selector_type in SELECTOR_TYPES, f"selector_type must be one of {', '.join(SELECTOR_TYPES)}")
        _check(method in METHODS, f"method must be one of {', '.join(METHODS)}")
        return {
            "project_id": project_id,
            "connection_id": connection_id,
            "selector_type": selector_type,
            "selector_value": _label(selector_value, "the selector value"),
            "method": method,
            "created_at": _iso(self._clock()),
        }

    @staticmethod
    def _campaign(connection_id: str, campaign_id: str) -> ColumnElement[bool]:
        b = project_bindings.c
        return and_(
            b.connection_id == connection_id, b.selector_type == "campaign", b.selector_value == campaign_id
        )

    @staticmethod
    def _check_owner(conn: SAConnection, project_id: str, connection_id: str) -> None:
        """Both exist, and a project-level connection is bound only to its own project (U-09)."""
        c = connections.c
        row = conn.execute(
            select(c.level, c.owner_project_id).where(c.connection_id == connection_id)
        ).one_or_none()
        if row is None:
            raise ProjectNotFoundError(f"connection {connection_id} does not exist")
        ProjectStore._require_project(conn, project_id)
        if row.level == "project":
            _check(
                row.owner_project_id == project_id,
                f"connection {connection_id} belongs to another project and cannot be bound to {project_id}",
            )

    @staticmethod
    def _check_repo_connection(conn: SAConnection, project_id: str, connection_id: str) -> None:
        c = connections.c
        row = conn.execute(select(c.source, c.level).where(c.connection_id == connection_id)).one_or_none()
        if row is None:
            raise ProjectNotFoundError(f"connection {connection_id} does not exist")
        ProjectStore._require_project(conn, project_id)
        _check(
            row.source == REPO_SOURCE and row.level == "account",
            f"connection {connection_id} is not a GitHub connection; repositories are read through one",
        )

    @staticmethod
    def _bound_repo(conn: SAConnection, project_id: str, repo: str) -> str:
        """The stored name of ``repo`` in ``project_id`` (compared without case); 404 when it is not bound."""
        r = project_repos.c
        ProjectStore._require_project(conn, project_id)
        row = conn.execute(
            select(r.repo).where(r.project_id == project_id, func.lower(r.repo) == repo.strip().lower())
        ).first()
        if row is None:
            raise ProjectNotFoundError(f"repository {repo} is not bound to project {project_id}")
        return str(row.repo)

    @staticmethod
    def _refuse_foreign_app(conn: SAConnection, project_id: str, store_key: str) -> None:
        """A store key registered as an app of another project stays that project's (U-09)."""
        a = apps.c
        owner = conn.execute(
            select(a.project_id).where(
                a.project_id != project_id, or_(a.apple_adam_id == store_key, a.package_name == store_key)
            )
        ).first()
        if owner is not None:
            raise ProjectConflictError(
                f"store app {store_key} is registered as an app of project {owner.project_id}"
            )

    @staticmethod
    def _require_project(conn: SAConnection, project_id: str) -> None:
        exists = conn.execute(
            select(projects.c.project_id).where(projects.c.project_id == project_id)
        ).first()
        if exists is None:
            raise ProjectNotFoundError(f"project {project_id} does not exist")

    def _bind_store_app(self, conn: SAConnection, project_id: str, connection_id: str, ref: str) -> None:
        b = project_bindings.c
        present = conn.execute(
            select(b.project_id).where(
                b.project_id == project_id,
                b.connection_id == connection_id,
                b.selector_type == "store_app",
                b.selector_value == ref,
            )
        ).first()
        if present is None:
            conn.execute(
                insert(project_bindings).values(
                    self._binding(project_id, connection_id, "store_app", ref, "manual")
                )
            )

    def _insert(self, table: Table, values: Mapping[str, object], message: str) -> None:
        try:
            with self._writes.begin() as conn:
                conn.execute(insert(table).values(values))
        except IntegrityError as exc:
            raise ProjectConflictError(message) from exc


def check_cv_entries(entries: Iterable[CvEntry]) -> tuple[CvEntry, ...]:
    """The entries of one schema version, validated and in (window, fine, coarse) order."""
    out: list[CvEntry] = []
    seen: set[tuple[int, int | None, str | None]] = set()
    for e in entries:
        window, fine, coarse = e.postback_window, e.fine_value, e.coarse_value
        _check(
            isinstance(window, int) and not isinstance(window, bool) and window in (1, 2, 3),
            "postback_window must be 1, 2 or 3",
        )
        _check(
            fine is None or (isinstance(fine, int) and not isinstance(fine, bool) and 0 <= fine <= 63),
            "fine_value must be a whole number from 0 to 63",
        )
        _check(fine is None or window == 1, "a fine value exists only in postback window 1")
        _check(coarse is None or coarse in COARSE_VALUES, "coarse_value must be low, medium or high")
        _check(fine is not None or coarse is not None, "an entry needs a fine or a coarse value")
        meaning = e.meaning.strip() if isinstance(e.meaning, str) else ""
        _check(bool(meaning) and len(meaning) <= MEANING_MAX, f"each meaning is 1-{MEANING_MAX} characters")
        key = (window, fine, coarse)
        _check(key not in seen, "a value appears twice in the same window")
        seen.add(key)
        out.append(CvEntry(window, fine, coarse, meaning))
    _check(0 < len(out) <= MAX_CV_ENTRIES, f"a schema has 1-{MAX_CV_ENTRIES} entries")
    order = {v: i for i, v in enumerate(COARSE_VALUES)}
    out.sort(key=lambda e: (e.postback_window, -1 if e.fine_value is None else e.fine_value,
                            -1 if e.coarse_value is None else order[e.coarse_value]))  # fmt: skip
    return tuple(out)


def _aliases(aliases: Iterable[str]) -> str:
    return json.dumps(sorted({_label(a, "an alias") for a in aliases}))


def _description(description: str | None) -> str | None:
    return description.strip() if description and description.strip() else None


def _currency(hint: str | None) -> str | None:
    if hint is not None:
        _check(_CURRENCY.fullmatch(hint) is not None, "reporting_currency_hint must be an ISO 4217 code")
    return hint


def _store_key(value: str | None, pattern: re.Pattern[str], what: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    _check(bool(text), f"{what} must not be empty")
    _check(len(text) <= _KEY_MAX and pattern.fullmatch(text) is not None, f"{what} is not valid: {text[:80]}")
    return text


def _repo(value: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    name = text.partition("/")[2]
    _check(
        _REPO.fullmatch(text) is not None and name not in {".", ".."} and not name.endswith(".git"),
        f"the repository must be owner/name as on GitHub: {text[:120]}",
    )
    return text


def _branch(value: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    _check(
        bool(text)
        and len(text) <= _KEY_MAX
        and not any(ch.isspace() or ch in "~^:?*[\\" or ord(ch) < 0x20 for ch in text)
        and ".." not in text
        and not text.startswith(("-", "/"))
        and not text.endswith(("/", ".lock", ".")),
        f"the default branch is not a valid branch name: {text[:80]}",
    )
    return text


def _role(value: str) -> str:
    _check(value in REPO_ROLES, f"role must be one of {', '.join(REPO_ROLES)}")
    return value


def normalize_repo_paths(paths: Iterable[str]) -> list[str]:
    """Monorepo subpaths as sorted, unique, repo-relative POSIX paths without a trailing slash.

    ``apps/ios/`` and ``./apps/ios`` become ``apps/ios``; an absolute path, a ``..`` segment, a backslash or a
    control character is refused, so a subpath can never point outside the repository (S-04). ``.`` or an
    empty entry means nothing (the whole repository is the empty list).
    """
    out: set[str] = set()
    for raw in paths:
        _check(isinstance(raw, str), "a path must be a string")
        text = raw.strip()
        _check(len(text) <= _PATH_MAX, "a path is too long")
        _check(not text.startswith("/"), f"a path is relative to the repository root: {text[:80]}")
        parts = [p for p in text.split("/") if p not in ("", ".")]
        for part in parts:
            _check(part != "..", f"a path cannot leave the repository: {text[:80]}")
            _check(
                _PATH_PART.fullmatch(part) is not None,
                f"a path has a backslash or a control character: {text[:80]}",
            )
        if parts:
            out.add("/".join(parts))
    _check(len(out) <= MAX_REPO_PATHS, f"at most {MAX_REPO_PATHS} paths per repository")
    return sorted(out)
