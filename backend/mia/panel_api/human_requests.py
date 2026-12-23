# SPDX-License-Identifier: AGPL-3.0-only

"""The Connections page's open requests (P24.10, docs/panel/panel.md#connections). Needs a session.

- ``GET /api/human-links/open`` (``listOpenHumanRequests``): every single-use credential, sign-in and review
  page an agent asked for that is still unused and unexpired, with its purpose, requester, project, what it
  is for and when it expires, soonest first; never a link's ID or hash (U-08). An optional ``project``
  filters to one project. The panel is the one administrator (ADR-0006): it sees every request.

The body is ``mia.manage.human_requests.open_requests``, which the MCP tool ``human_requests_list`` runs
(R-MCP). Requester and connection names were typed by people (S-08): the panel shows them as plain text.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import Engine

from mia.manage.human_requests import OpenRequests, open_requests
from mia.panel_api.auth import require_session

__all__ = ["router"]

router = APIRouter(prefix="/human-links", tags=["human-links"], dependencies=[Depends(require_session)])


@router.get("/open", operation_id="listOpenHumanRequests")
def list_open_human_requests(
    request: Request, project: Annotated[str | None, Query(max_length=64)] = None
) -> OpenRequests:
    """The open key, sign-in and review pages, soonest to expire first; never a link secret."""
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return open_requests(engine, project=project)
