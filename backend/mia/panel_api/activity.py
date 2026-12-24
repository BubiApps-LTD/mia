# SPDX-License-Identifier: AGPL-3.0-only

"""The Activity page's endpoints (P24.03, ADR-0060, docs/panel/panel.md). Every route needs a session.

- ``GET /api/activity`` (``listActivity``): one page of the stream, newest first, with the filters
  ``project``, ``kind``, ``actor`` (``admin``, ``agent``, ``mia``), ``since`` and ``until`` and the
  ``cursor`` of the previous page. The panel is the one administrator (ADR-0006): it sees every event.
- ``GET /api/activity/export`` (``exportActivity``): the same filters, every match (at most
  ``EXPORT_MAX``), streamed as ``format=csv`` (formula cells prefixed with ``'``) or ``format=jsonl``, as a
  download that is never cached.

The bodies are ``mia.manage.activity``, which the MCP tool ``activity_list`` runs (R-MCP). Agent, human and
source text in an event is untrusted (S-08): the panel shows it as plain text in the untrusted frame.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import Engine

from mia.manage.activity import (
    PAGE_DEFAULT,
    PAGE_MAX,
    ActivityActor,
    ActivityCursorError,
    ActivityFilters,
    ActivityKind,
    ActivityPage,
    ExportFormat,
    activity_page,
    export_events,
    render_export,
    stored_matchers,
)
from mia.panel_api.auth import require_session
from mia.state.records import SqliteRecordStore
from mia.vault import Redactor, Vault

__all__ = ["router"]

MEDIA_TYPES = {"csv": "text/csv; charset=utf-8", "jsonl": "application/x-ndjson"}


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def _filters(
    project: Annotated[str | None, Query(max_length=64)] = None,
    kind: ActivityKind | None = None,
    actor: ActivityActor | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> ActivityFilters:
    return ActivityFilters(project=project, kind=kind, actor=actor, since=since, until=until)


def _matchers(request: Request) -> tuple[Redactor, ...]:
    """Every stored credential as a matcher (P24.15); none before the master key is loaded."""
    loaded = getattr(request.app.state, "master_key", None)
    if loaded is None:
        return ()
    return stored_matchers(Vault(loaded.key, SqliteRecordStore(_engine(request))))


router = APIRouter(prefix="/activity", tags=["activity"], dependencies=[Depends(require_session)])


@router.get("", operation_id="listActivity")
def list_activity(
    request: Request,
    filters: Annotated[ActivityFilters, Depends(_filters)],
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT,
) -> ActivityPage:
    """One page of who did what and when, newest first."""
    try:
        return activity_page(
            _engine(request), filters=filters, cursor=cursor, limit=limit, matchers=_matchers(request)
        )
    except ActivityCursorError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get(
    "/export",
    operation_id="exportActivity",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}, "application/x-ndjson": {}}}},
)
def export_activity(
    request: Request,
    filters: Annotated[ActivityFilters, Depends(_filters)],
    export_format: Annotated[ExportFormat, Query(alias="format")],
) -> StreamingResponse:
    """Every event that matches the filters as CSV or JSON lines, newest first."""
    events = list(export_events(_engine(request), filters=filters, matchers=_matchers(request)))
    return StreamingResponse(
        render_export(events, export_format),
        media_type=MEDIA_TYPES[export_format],
        headers={
            "Content-Disposition": f'attachment; filename="mia-activity.{export_format}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
