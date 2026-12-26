# SPDX-License-Identifier: AGPL-3.0-only

"""Data page endpoints (P2.08, docs/panel/panel.md#data). Every route needs a session.

- ``GET /api/data/catalog``: the catalog of the published generation (``catalog_list``) and the projects the
  page can scope to;
- ``GET /api/data/tables/{table}``: the column dictionary, grain, keys, join recipes, pitfalls and
  freshness of one table (``catalog_describe``);
- ``GET /api/data/tables/{table}/preview``: the first rows of a table in a scope;
- ``GET /api/data/freshness``: per stream the last pulls, schedule, jobs and gaps (``sync_status``) and the
  ``meta.gaps`` records of the scope;
- ``POST /api/data/sql``: the read-only SQL console.

Everything goes through ``mia.mcp.reader.ReadService``, the service behind the MCP read tools: the same
pre-check, permission-aware compiler, exposure policy (S-10) and query worker on the published generation
opened READ_ONLY (S-02, T-01), with the provenance of every result (U-03). The panel's admin reads like a
token for every project, so ``portfolio`` and any project are allowed; a project scope filters exactly as
it does for an agent (U-09). Nothing here computes a metric (U-01): the page shows what the warehouse holds.
"""

import json
import math
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.mcp.reader import PORTFOLIO, Caller, ReadError, ReadService
from mia.mcp.sandbox.precheck import SCHEMAS
from mia.panel_api.auth import require_session
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore

__all__ = ["router"]

PANEL_CALLER: Final = Caller(
    token_id="panel",  # noqa: S106 - a caller name, not a secret
    scopes=("read",),
    projects=None,
)
"""The panel's admin reads every project and the portfolio, through the same sandbox as an agent."""
DEFAULT_ROWS: Final = 200
MAX_ROWS: Final = 1_000
"""Rows the console and the preview return at most; filter or aggregate in SQL for more."""
PREVIEW_ROWS: Final = 50
CELL_CHARS: Final = 1_000
MAX_SQL_CHARS: Final = 100_000
_TABLE: Final = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$")

Cell = str | int | float | bool | None
Scope = Annotated[str, Query(min_length=1, max_length=64, description="A project ID or 'portfolio'.")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectChoice(_Body):
    project_id: str
    name: str


class CatalogTable(_Body):
    table: str
    layer: str
    description: str
    grain: str | None
    sources: list[str]
    last_pull: str | None
    """The last complete pull of the table's sources (UTC), or the generation's publish time."""
    restatement_window: str | None
    in_generation: bool
    """Built in this generation; a documented table of a source not connected yet is not."""


class DataCatalog(_Body):
    generation: int | None
    """The published generation read; ``None`` before the first warehouse run."""
    published_at: str | None
    provenance: str | None
    tables: list[CatalogTable]
    projects: list[ProjectChoice]


class ColumnInfo(_Body):
    name: str
    type: str | None
    description: str | None
    unit: str | None
    source_field: str | None
    vendor_computed: bool | None
    """The value is computed by the source and stored as it reported it (U-01)."""
    additivity: str | None
    pii_class: str | None
    mcp_exposure: str | None
    example: str | None


class CaveatInfo(_Body):
    text: str
    origin: Literal["catalog", "source", "generated"]
    """``catalog``: MIA's note; ``source``: the source's declared caveat, untrusted text (S-08);
    ``generated``: MIA's scan-coverage line."""


class TableDetail(_Body):
    provenance: str
    table: str
    description: str | None
    grain: str | None
    keys: list[str]
    sources: list[str]
    join_recipes: list[str]
    pitfalls: list[str]
    caveats: list[CaveatInfo]
    """Every caveat the provenance line counts, in its order (P24.91); the table card counts this list."""
    restatement_window: str | None
    last_pull: str | None
    columns: list[ColumnInfo]


class QueryRows(_Body):
    provenance: str
    """The short provenance line: tables touched, their freshness and caveat count (U-03)."""
    scope: str
    columns: list[str]
    rows: list[list[Cell]]
    """Source text is data, shown as plain text (S-08); money stays an exact string (V-04)."""
    row_count: int
    truncated: bool
    """The result had more rows than the limit; filter or aggregate in SQL."""


class StreamFreshness(_Body):
    connection_id: str | None
    """The connection of the row (P14.15: one row per connection and stream); null for pulls none claims."""
    source: str
    """The connector ID."""
    stream: str
    pulls: int
    last_pull: str | None
    last_complete_pull: str | None
    last_status: str | None
    covered_through: str | None
    """The newest day of data complete pulls wrote (P14.15), never the requested window end."""
    requested_through: str | None
    """The newest day complete pulls asked the source for."""
    truncated_pulls: int
    next_due: str | None
    jobs: dict[str, int]
    last_error: str | None
    open_gaps: int
    permanent_gaps: int


class GapRecord(_Body):
    source: str
    stream: str
    source_date: str
    status: str
    """``open`` (retried before the source's window closes) or ``permanent`` (V-06)."""
    reason: str
    detected_at: str


class DataFreshness(_Body):
    provenance: str
    scope: str
    streams: list[StreamFreshness]
    gaps: list[GapRecord]


class SqlRequest(_Body):
    project: str = Field(min_length=1, max_length=64)
    """A project ID or ``portfolio``."""
    sql: str = Field(min_length=1, max_length=MAX_SQL_CHARS)
    max_rows: int = Field(default=DEFAULT_ROWS, ge=1, le=MAX_ROWS)
    timeout: float | None = Field(default=None, gt=0, le=120)
    """Seconds; 30 by default, at most 120 (the sandbox limits)."""


# --- helpers ---------------------------------------------------------------------------------------------


def _reader(request: Request) -> ReadService:
    reader = getattr(request.app.state, "read_service", None)
    if not isinstance(reader, ReadService):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return reader


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def _refused(exc: ReadError) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _cut(text: str) -> str:
    return text if len(text) <= CELL_CHARS else text[:CELL_CHARS] + "..."


def _cell(value: object) -> Cell:
    """A JSON-safe cell: exact decimals as strings, timestamps as ISO 8601, long text cut."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal | UUID):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return _cut("0x" + bytes(value).hex())
    if isinstance(value, list | tuple | dict):
        return _cut(json.dumps(value, ensure_ascii=False, default=str))
    return _cut(str(value))


def _check_table(table: str) -> str:
    name = table.strip().lower()
    if not _TABLE.match(name) or name.partition(".")[0] not in SCHEMAS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown table")
    return name


def _rows(scope: str, result: Any, max_rows: int) -> QueryRows:
    rows = [[_cell(v) for v in r] for r in result.rows[:max_rows]]
    return QueryRows(
        provenance=result.provenance,
        scope=scope,
        columns=list(result.columns),
        rows=rows,
        row_count=len(rows),
        truncated=result.source_truncated or len(result.rows) > max_rows,
    )


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/data", tags=["data"], dependencies=[Depends(require_session)])


@router.get("/catalog", operation_id="getDataCatalog")
def catalog(request: Request) -> DataCatalog:
    """The tables of the published generation with their description, sources and freshness."""
    engine = _engine(request)
    projects = [
        ProjectChoice(project_id=p.project_id, name=p.name) for p in ProjectStore(engine).snapshot().projects
    ]
    generation = GenerationStore(engine).current()
    if generation is None:
        return DataCatalog(generation=None, published_at=None, provenance=None, tables=[], projects=projects)
    try:
        listed = _reader(request).catalog_list(PANEL_CALLER)
    except ReadError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    return DataCatalog(
        generation=generation.n,
        published_at=generation.published_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        provenance=listed["provenance"],
        # the panel's table list keeps its own fields (the MCP list adds not_built_reason, P14.07)
        tables=[CatalogTable(**{k: t[k] for k in CatalogTable.model_fields}) for t in listed["tables"]],
        projects=projects,
    )


@router.get("/tables/{table}", operation_id="getDataTable")
def table_detail(table: str, request: Request) -> TableDetail:
    """The column dictionary and catalog documentation of one table."""
    name = _check_table(table)
    try:
        described = _reader(request).catalog_describe(PANEL_CALLER, name)
    except ReadError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    # the panel's column dictionary keeps its own fields (the MCP describe adds aliases, P15.17)
    columns = [
        ColumnInfo(
            **{
                **{k: c[k] for k in ColumnInfo.model_fields},
                "type": None if c["type"] is None else str(c["type"]),
                "vendor_computed": None if c["vendor_computed"] is None else bool(c["vendor_computed"]),
                "example": None if c["example"] is None else str(c["example"]),
            }
        )
        for c in described["columns"]
    ]
    keep = {k: described[k] for k in TableDetail.model_fields if k != "columns"}
    return TableDetail(**keep, columns=columns)


@router.get("/tables/{table}/preview", operation_id="previewDataTable")
def table_preview(
    table: str,
    request: Request,
    project: Scope = PORTFOLIO,
    limit: Annotated[int, Query(ge=1, le=MAX_ROWS)] = PREVIEW_ROWS,
) -> QueryRows:
    """The first rows of a table in a project (or the portfolio), through the sandbox."""
    # Exactly the statement the panel shows and "Open in SQL" opens (J-19 a, P20.08), run the way the
    # console runs it: the same rows, never a hidden ``LIMIT limit + 1``. Its ``LIMIT`` hides row
    # ``limit + 1``, so a full page asks the sandbox, in the same scope, whether that row exists (P20.12).
    name = _check_table(table)
    reader = _reader(request)
    meta = reader.generation_meta()
    if meta is None or name not in meta.columns:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the table is not built in this generation")
    try:
        sql = f"SELECT * FROM {name} LIMIT {limit}"  # noqa: S608 - a checked catalog name
        result = reader.query(PANEL_CALLER, project, sql, max_rows=limit + 1)
        rows = _rows(project, result, limit)
        if not rows.truncated and rows.row_count == limit:
            probe = f"SELECT 1 FROM {name} LIMIT 1 OFFSET {limit}"  # noqa: S608 - a checked catalog name
            rows.truncated = bool(reader.query(PANEL_CALLER, project, probe, max_rows=1).rows)
    except ReadError as exc:
        raise _refused(exc) from None
    return rows


@router.get("/freshness", operation_id="getDataFreshness")
def freshness(request: Request, project: Scope = PORTFOLIO) -> DataFreshness:
    """Per stream: last pulls, coverage, schedule, jobs and gaps; and the ``meta.gaps`` records."""
    reader = _reader(request)
    try:
        status_ = reader.sync_status(PANEL_CALLER, project)
        gaps = reader.gaps(PANEL_CALLER, project)
    except ReadError as exc:
        raise _refused(exc) from None
    streams = [
        StreamFreshness(
            connection_id=s["connection_id"],
            source=s["source"],
            stream=s["stream"],
            pulls=s["pulls"],
            last_pull=s["last_pull"],
            last_complete_pull=s["last_complete_pull"],
            last_status=s["last_status"],
            covered_through=s["covered_through"],
            requested_through=s["requested_through"],
            truncated_pulls=s["truncated_pulls"],
            next_due=None if s["next_due"] is None else str(s["next_due"]),
            jobs=dict(s["jobs"]),
            last_error=s["last_error"],
            open_gaps=s["gaps"].get("open", 0),
            permanent_gaps=s["gaps"].get("permanent", 0),
        )
        for s in status_["streams"]
    ]
    return DataFreshness(
        provenance=status_["provenance"],
        scope=project,
        streams=streams,
        gaps=[GapRecord(**g) for g in gaps],
    )


@router.post("/sql", operation_id="runDataSql")
def run_sql(body: SqlRequest, request: Request) -> QueryRows:
    """Run one read-only query in a project (or the portfolio) through the same sandbox as MCP."""
    try:
        result = _reader(request).query(
            PANEL_CALLER, body.project, body.sql, max_rows=body.max_rows + 1, timeout=body.timeout
        )
    except ReadError as exc:
        raise _refused(exc) from None
    return _rows(body.project, result, body.max_rows)
