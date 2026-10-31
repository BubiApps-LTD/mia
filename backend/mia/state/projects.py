# SPDX-License-Identifier: AGPL-3.0-only

"""The project model in ``state.sqlite`` (U-09, ADR-0021): projects, connections and bindings.

A **project** is the user's product. A **connection** is one saved credential of a source, either
account-level (it sees many projects: App Store Connect, Meta Ads…) or project-level (it belongs to one
project: a RevenueCat project key…). A **binding** says which part of a connection belongs to a project
(``selector_type`` + ``selector_value``: an ad account, a campaign, a store app…).

These rows are the only input from which models derive ``project_id``; raw data never carries it. A
campaign is bound to at most one project per connection, and ``assign_campaign`` replaces the previous
binding, so the next warehouse run moves the campaign's whole history to the new project.

Connection rows hold no secret: the credential lives in the vault (U-08). ``snapshot`` returns every row
in a fixed order, which is what the writer copies into the warehouse (``mia.warehouse.projects``).
"""

import json
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import ColumnElement, Engine, Table, and_, delete, insert, select
from sqlalchemy import Connection as SAConnection
from sqlalchemy.exc import IntegrityError

from mia.state.schema import connections, project_bindings, projects

LEVELS: Final = ("account", "project")
SELECTOR_TYPES: Final = (
    "store_app",
    "ad_account",
    "campaign",
    "rc_project",
    "ga4_property",
    "bq_dataset",
    "ad_unit",
    "mmp_app",
    "repo",
)
METHODS: Final = ("auto", "manual")

_ID: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SOURCE: Final = re.compile(r"[a-z][a-z0-9_]*")
_CURRENCY: Final = re.compile(r"[A-Z]{3}")


class ProjectModelError(ValueError):
    """A project, connection or binding that would break the project model."""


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
class ProjectSnapshot:
    projects: tuple[Project, ...] = ()
    connections: tuple[Connection, ...] = ()
    bindings: tuple[Binding, ...] = ()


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


def _label(value: str, what: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    _check(bool(text), f"{what} must not be empty")
    return text


class ProjectStore:
    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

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
        clean_aliases = sorted({_label(a, "an alias") for a in aliases})
        if reporting_currency_hint is not None:
            _check(
                _CURRENCY.fullmatch(reporting_currency_hint) is not None,
                "reporting_currency_hint must be an ISO 4217 code",
            )
        values = {
            "project_id": pid,
            "name": _label(name, "the project name"),
            "aliases": json.dumps(clean_aliases),
            "description": description.strip() if description and description.strip() else None,
            "reporting_currency_hint": reporting_currency_hint,
            "created_at": _iso(self._clock()),
        }
        self._insert(projects, values, f"project {pid} already exists")
        return pid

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
    ) -> str:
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
        }
        self._insert(
            connections, values, f"connection {connection_id} already exists or its owner is unknown"
        )
        return connection_id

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
        """Give ``project_id`` one part of a connection; a campaign already bound elsewhere is refused."""
        values = self._binding(project_id, connection_id, selector_type, selector_value, method)
        with self._engine.begin() as conn:
            self._check_owner(conn, project_id, connection_id)
            try:
                conn.execute(insert(project_bindings).values(values))
            except IntegrityError as exc:
                raise ProjectModelError(
                    f"{selector_type} {selector_value} of {connection_id} is already bound"
                    " (use assign_campaign to move a campaign)"
                ) from exc

    def assign_campaign(
        self, connection_id: str, campaign_id: str, project_id: str, *, method: str = "manual"
    ) -> None:
        """Bind a campaign to ``project_id``, replacing its binding to any other project (re-binding)."""
        values = self._binding(project_id, connection_id, "campaign", campaign_id, method)
        with self._engine.begin() as conn:
            self._check_owner(conn, project_id, connection_id)
            conn.execute(
                delete(project_bindings).where(self._campaign(connection_id, values["selector_value"]))
            )
            conn.execute(insert(project_bindings).values(values))

    def unassign_campaign(self, connection_id: str, campaign_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(delete(project_bindings).where(self._campaign(connection_id, campaign_id)))
        return result.rowcount > 0

    def unbind(self, project_id: str, connection_id: str, selector_type: str, selector_value: str) -> bool:
        c = project_bindings.c
        with self._engine.begin() as conn:
            result = conn.execute(
                delete(project_bindings).where(
                    c.project_id == project_id,
                    c.connection_id == connection_id,
                    c.selector_type == selector_type,
                    c.selector_value == selector_value,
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
            raise ProjectModelError(f"connection {connection_id} does not exist")
        exists = conn.execute(
            select(projects.c.project_id).where(projects.c.project_id == project_id)
        ).first()
        _check(exists is not None, f"project {project_id} does not exist")
        if row.level == "project":
            _check(
                row.owner_project_id == project_id,
                f"connection {connection_id} belongs to another project and cannot be bound to {project_id}",
            )

    def _insert(self, table: Table, values: Mapping[str, object], message: str) -> None:
        try:
            with self._engine.begin() as conn:
                conn.execute(insert(table).values(values))
        except IntegrityError as exc:
            raise ProjectModelError(message) from exc
