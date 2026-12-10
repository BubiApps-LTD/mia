# SPDX-License-Identifier: AGPL-3.0-only

"""Unassigned page endpoints (P2.07, docs/panel/panel.md#unassigned). Every route needs a session.

- ``GET /api/unassigned``: the campaigns, store apps and ad units of the current published generation that
  belong to no project, each with the connections it can be assigned through and the reason it has none.
- ``POST /api/unassigned/assign``: one click gives the part to a project (a manual binding that replaces
  every other binding of the same part on the same source).

The bodies live in ``mia.manage.unassigned`` (``read_unassigned``, ``assign_part``), shared with the MCP
tools ``unassigned_list`` and ``unassigned_assign`` (P17.17, R-MCP). The warehouse is read through the query
worker, which has the published generation open READ_ONLY (T-01); the SQL is fixed and carries no user text.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import Engine

from mia.manage.unassigned import (
    MAX_ROWS,
    AssignRequest,
    ConnectionChoice,
    ProjectChoice,
    UnassignedItem,
    UnassignedList,
    UnassignedReadError,
    Worker,
    assign_part,
    read_unassigned,
)
from mia.panel_api.auth import require_session
from mia.state.projects import ProjectConflictError, ProjectModelError, ProjectNotFoundError

__all__ = [
    "MAX_ROWS",
    "AssignRequest",
    "ConnectionChoice",
    "ProjectChoice",
    "UnassignedItem",
    "UnassignedList",
    "router",
]


def _worker(request: Request) -> Worker | None:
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
    # the same list as MCP unassigned_list (P17.17, R-MCP)
    try:
        return read_unassigned(_engine(request), _worker(request))
    except UnassignedReadError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None


@router.post("/assign", operation_id="assignUnassigned")
def assign(body: AssignRequest, request: Request) -> UnassignedList:
    """Give one campaign, store app or ad unit to a project; it moves there with the next warehouse run."""
    # the same assignment as MCP unassigned_assign (P17.17, R-MCP)
    try:
        assign_part(_engine(request), body.kind, body.connection_id, body.value, body.project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ProjectConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return list_unassigned(request)
