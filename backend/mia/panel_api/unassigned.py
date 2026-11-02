# SPDX-License-Identifier: AGPL-3.0-only

"""Unassigned page endpoints (P2.07, docs/panel/panel.md#unassigned). Every route needs a session.

- ``GET /api/unassigned``: the campaigns, store apps and ad units of the current published generation that
  belong to no project (``project_id`` NULL in ``core``: never bound, or bound to several projects), each
  with the connections it can be assigned through and, when ``state.sqlite`` already gives it one project,
  that project (the assignment applies with the next warehouse run). A campaign carries the reason
  ``link.campaign_app`` (P7.01) gives for it (no app, an app key no registered app has, an unsupported
  promotion type, a conflict) and the app key the network reported. A store app comes from
  ``link.store_app`` (P7.02): one whose store key a registered app has exactly is a ``candidate`` with that
  app's project suggested, so confirming it is one click.
- ``POST /api/unassigned/assign``: one click gives the part to a project (a manual binding that replaces
  every other binding of the same part on the same source, ``ProjectStore.assign_part``).

The warehouse is read through the query worker, which has the published generation open READ_ONLY (T-01);
the SQL is fixed and carries no user text. The tables are found by their columns, so the store app and ad
unit models of later phases appear here without a change: a ``core`` table with ``source``, ``account_id``,
``store_app_ref`` (or ``ad_unit_id``) and ``project_id``; campaigns come from ``core.ad_campaigns``.
Unassigned data mixes into no project (U-09); the page only lists what the sources reported (U-01).
"""

import logging
from collections import defaultdict
from collections.abc import Iterable
from typing import Any, Final, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.panel_api.auth import require_session
from mia.state.generations import GenerationStore
from mia.state.projects import (
    ProjectConflictError,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.supervisor import NoGeneration, QueryError, QueryResult

__all__ = ["router"]

log = logging.getLogger("mia.panel.unassigned")

Kind = Literal["campaign", "store_app", "ad_unit"]
MAX_ROWS: Final = 5_000
"""Rows read per list; beyond it the list says it is truncated."""
_KEY_COLUMNS: Final[dict[str, str]] = {"store_app": "store_app_ref", "ad_unit": "ad_unit_id"}
_COLUMNS_SQL: Final = (
    "SELECT schema_name, table_name, column_name FROM duckdb_columns() "
    "WHERE database_name = current_database() AND schema_name IN ('core', 'link') "
    "ORDER BY schema_name, table_name, column_index"
)


class _Worker(Protocol):
    def query(
        self,
        sql: str,
        *,
        timeout: float | None = None,
        max_rows: int = 10_000,
        interrupt_after: float | None = None,
    ) -> QueryResult: ...


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionChoice(_Body):
    connection_id: str
    display_name: str


class ProjectChoice(_Body):
    project_id: str
    name: str


Reason = Literal["unbound", "conflict", "no_app", "unmatched", "unsupported", "candidate", "ambiguous"]
_LINK_REASONS: Final = frozenset({"conflict", "no_app", "unmatched", "unsupported", "candidate", "ambiguous"})


class UnassignedItem(_Body):
    kind: Kind
    source: str
    account_id: str | None
    value: str
    """The source-reported ID: campaign ID, store app ID (App Store ID or package name) or ad unit ID."""
    name: str | None
    """The campaign or store app name as the source reports it (untrusted text, S-08); ``None`` when it
    reports none and for ad units."""
    status: str | None
    reason: Reason
    """``unbound``: no project has it; ``conflict``: several projects do, so it mixes into none. A campaign
    has the automatic assignment's reason instead (P7.01): ``no_app`` (it reports no app, e.g. web traffic),
    ``unmatched`` (the app it reports is not registered in any project) or ``unsupported`` (a promotion type
    MIA cannot map, e.g. an Apple Maps brand). A store app has the reason of ``link.store_app`` (P7.02):
    ``candidate`` (a registered app has a key the store reports; confirm the suggested project),
    ``unmatched`` (no registered app has it) or ``ambiguous`` (its keys match apps of several
    registrations)."""
    promoted_app_ref: str | None = None
    """The network's own key for the promoted app (store ID, store URL, TikTok app id) as reported (S-08);
    ``None`` when it reports none and for store apps and ad units."""
    suggested_project_id: str | None = None
    """A candidate store app: the project of the registered app with its store key (confirm to assign)."""
    suggested_app_id: str | None = None
    """A candidate store app: the registered app (``core.apps``) whose store key it reports."""
    connections: list[ConnectionChoice]
    """The connections of its source it can be assigned through (narrowed to the ad account's)."""
    assigned_project_id: str | None
    """Assigned in the panel to this project; it moves there with the next warehouse run."""


class UnassignedList(_Body):
    generation: int | None
    """The published generation read; ``None`` before the first warehouse run."""
    published_at: str | None
    campaigns: list[UnassignedItem]
    store_apps: list[UnassignedItem]
    ad_units: list[UnassignedItem]
    truncated: bool
    projects: list[ProjectChoice]


class AssignRequest(_Body):
    kind: Kind
    connection_id: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=255)
    project_id: str = Field(min_length=1, max_length=64)


# --- reading ---------------------------------------------------------------------------------------------


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _tables(columns: Iterable[tuple[Any, ...]]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    for schema, table, column in columns:
        found[f"{schema}.{table}"].add(str(column))
    return found


def _keyed_sql(tables: dict[str, set[str]], key: str) -> str | None:
    """Distinct (source, account, key) of every ``core`` table carrying ``key`` with no project.

    Table and column names come from ``duckdb_columns()`` of the generation and are quoted; no user text.
    """
    need = {"source", "account_id", key, "project_id"}
    column = _quote(key)
    parts = [
        f"SELECT DISTINCT source, account_id, {column} AS value FROM {_relation(name)} "  # noqa: S608
        f"WHERE project_id IS NULL AND {column} IS NOT NULL"
        for name, cols in sorted(tables.items())
        if name.startswith("core.") and need <= cols
    ]
    if not parts:
        return None
    union = " UNION ".join(parts)
    return f"SELECT source, account_id, value FROM ({union}) ORDER BY source, account_id, value"  # noqa: S608


def _store_app_sql(tables: dict[str, set[str]]) -> str | None:
    """The store apps without a project from ``link.store_app`` (P7.02) with the candidate's project."""
    need = {"source", "account_id", "store_app_ref", "name", "matched_app_id", "project_id", "status"}
    if not need <= tables.get("link.store_app", set()):
        return None
    return (
        "SELECT l.source, l.account_id, l.store_app_ref, l.name, l.status, l.matched_app_id, a.project_id "
        "FROM link.store_app AS l LEFT JOIN core.apps AS a ON a.app_id = l.matched_app_id "
        "WHERE l.project_id IS NULL ORDER BY l.source, l.account_id, l.store_app_ref"
    )


def _relation(name: str) -> str:
    return ".".join(_quote(part) for part in name.split("."))


def _campaign_sql(tables: dict[str, set[str]]) -> str | None:
    need = {"platform", "account_id", "campaign_id", "name", "status", "project_id"}
    if not need <= tables.get("core.ad_campaigns", set()):
        return None
    if {"platform", "campaign_id", "status", "promoted_app_ref"} <= tables.get("link.campaign_app", set()):
        return (
            "SELECT c.platform, c.account_id, c.campaign_id, c.name, c.status, l.status, l.promoted_app_ref "
            "FROM core.ad_campaigns AS c LEFT JOIN link.campaign_app AS l "
            "ON l.platform = c.platform AND l.campaign_id = c.campaign_id "
            "WHERE c.project_id IS NULL ORDER BY c.platform, c.account_id, c.campaign_id"
        )
    return (
        "SELECT platform, account_id, campaign_id, name, status, NULL, NULL FROM core.ad_campaigns "
        "WHERE project_id IS NULL ORDER BY platform, account_id, campaign_id"
    )


class _Resolver:
    """Connections, current bindings and pending assignments of ``state.sqlite`` for each listed part."""

    def __init__(self, snapshot: ProjectSnapshot) -> None:
        self._snapshot = snapshot
        self._by_source = defaultdict(list)
        for c in snapshot.connections:
            self._by_source[c.source].append(c)
        self._accounts = {
            (b.source, b.selector_value, b.connection_id)
            for b in snapshot.bindings
            if b.selector_type == "ad_account"
        }

    def item(
        self,
        kind: str,
        source: str,
        account_id: str | None,
        value: str,
        name: str | None = None,
        state: str | None = None,
        link_status: str | None = None,
        promoted_app_ref: str | None = None,
        suggested: tuple[str | None, str | None] = (None, None),
    ) -> UnassignedItem:
        candidates = self._by_source.get(source, [])
        narrowed = [c for c in candidates if (source, account_id, c.connection_id) in self._accounts]
        bound = [
            b
            for b in self._snapshot.bindings
            if b.source == source and b.selector_type == kind and b.selector_value == value
        ]
        manual = [b for b in bound if b.method == "manual"]
        projects = {b.project_id for b in (manual or bound)}
        reason: Reason = "conflict" if len(projects) > 1 else "unbound"
        if reason == "unbound" and link_status in _LINK_REASONS:
            reason = link_status  # type: ignore[assignment]  # one of Reason
        return UnassignedItem(
            kind=kind,  # type: ignore[arg-type]  # one of Kind
            source=source,
            account_id=account_id,
            value=value,
            name=name,
            status=state,
            reason=reason,
            promoted_app_ref=promoted_app_ref,
            suggested_project_id=suggested[0] if reason == "candidate" else None,
            suggested_app_id=suggested[1] if reason == "candidate" else None,
            connections=[
                ConnectionChoice(connection_id=c.connection_id, display_name=c.display_name)
                for c in (narrowed or candidates)
            ],
            assigned_project_id=next(iter(projects)) if len(projects) == 1 else None,
        )


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _worker(request: Request) -> _Worker | None:
    getter = getattr(request.app.state, "query_worker", None)
    return getter() if callable(getter) else None


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/unassigned", tags=["unassigned"], dependencies=[Depends(require_session)])


@router.get("", operation_id="listUnassigned")
def list_unassigned(request: Request) -> UnassignedList:
    """The campaigns, store apps and ad units of the published generation that belong to no project."""
    engine = _engine(request)
    snapshot = ProjectStore(engine).snapshot()
    projects = [ProjectChoice(project_id=p.project_id, name=p.name) for p in snapshot.projects]
    generation = GenerationStore(engine).current()
    worker = _worker(request)
    empty = UnassignedList(
        generation=None, published_at=None, campaigns=[], store_apps=[], ad_units=[], truncated=False,
        projects=projects,
    )  # fmt: skip
    if generation is None or worker is None:
        return empty

    def run(sql: str) -> QueryResult:
        return worker.query(sql, timeout=60.0, max_rows=MAX_ROWS, interrupt_after=30.0)

    resolve = _Resolver(snapshot)
    truncated = False
    campaigns: list[UnassignedItem] = []
    keyed: dict[str, list[UnassignedItem]] = {kind: [] for kind in _KEY_COLUMNS}
    try:
        tables = _tables(run(_COLUMNS_SQL).rows)
        sql = _campaign_sql(tables)
        if sql is not None:
            result = run(sql)
            truncated |= result.truncated
            campaigns = [
                resolve.item(
                    "campaign",
                    str(r[0]),
                    _text(r[1]),
                    str(r[2]),
                    _text(r[3]),
                    _text(r[4]),
                    _text(r[5]),
                    _text(r[6]),
                )
                for r in result.rows
            ]
        store_sql = _store_app_sql(tables)
        if store_sql is not None:
            result = run(store_sql)
            truncated |= result.truncated
            keyed["store_app"] = [
                resolve.item(
                    "store_app",
                    str(r[0]),
                    _text(r[1]),
                    str(r[2]),
                    _text(r[3]),
                    link_status=_text(r[4]),
                    suggested=(_text(r[6]), _text(r[5])),
                )
                for r in result.rows
            ]
        for kind, key in _KEY_COLUMNS.items():
            if kind == "store_app" and store_sql is not None:
                continue  # read from link.store_app above
            sql = _keyed_sql(tables, key)
            if sql is not None:
                result = run(sql)
                truncated |= result.truncated
                keyed[kind] = [resolve.item(kind, str(r[0]), _text(r[1]), str(r[2])) for r in result.rows]
    except NoGeneration:
        return empty
    except QueryError as exc:
        log.warning("the unassigned list could not be read: %s", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the warehouse could not be read; try again in a moment"
        ) from None
    return UnassignedList(
        generation=generation.n,
        published_at=generation.published_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        campaigns=campaigns,
        store_apps=keyed["store_app"],
        ad_units=keyed["ad_unit"],
        truncated=truncated,
        projects=projects,
    )


@router.post("/assign", operation_id="assignUnassigned")
def assign(body: AssignRequest, request: Request) -> UnassignedList:
    """Give one campaign, store app or ad unit to a project; it moves there with the next warehouse run."""
    try:
        ProjectStore(_engine(request)).assign_part(body.project_id, body.connection_id, body.kind, body.value)
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ProjectConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return list_unassigned(request)
