# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use page where the human confirms an irreversible job an agent asked for (P16.22).

An MCP tool calls ``mia.mcp.elicit.need_human_confirm`` for an operation of
``mia.manage.confirm.CONFIRMED_OPERATIONS`` (erasure, version-drop compaction: CLI jobs with no panel
screen). It makes a ``confirm`` link and asks the human to open ``/confirm/<link>``. Nothing runs from the
tool call; the job runs only from here.

- ``GET /confirm/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``): the panel SPA's ``index.html``
  (a plain notice when the panel is not built). It carries nothing of the link. The SPA signs the human in
  first.
- ``GET /api/confirm/{link_id}``: behind ``require_session``. The live ``confirm`` link and its sealed
  request: the operation's title (written by MIA) and the summary and payload (written from the agent's
  arguments, marked untrusted, S-08), plus the digest. The payload is the operation's view of it
  (``ConfirmedOperation.view``): ``person_purge`` shows the user key's hash prefix, never the key, which
  stays sealed server-side for the job (P17 review, U-08).
  A request whose digest no longer matches the link is a 409.
- ``POST /api/confirm/{link_id}``: behind ``require_session`` with the CSRF header. The body carries the
  digest the human saw and a re-authentication (``password``, or ``totp_code`` with TOTP on; the
  ``reauthenticate`` check). A changed request is a 409 and a missing or wrong re-authentication a 403; both
  keep the link and run nothing. Then the link is used up by a compare-and-set, the job runs once in the
  writer (T-01, ``run_confirmed``), ``done`` or ``failed`` (redacted reason) is recorded on the link for the
  agent's retry, and the sealed request is deleted.

Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``. An unknown, used or
expired link is one 404, so the page never says which.
"""

from typing import Annotated, Any, Final

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response as StarletteResponse

from mia.manage.confirm import (
    CONFIRMED_OPERATIONS,
    ConfirmRequest,
    ConfirmRun,
    open_request,
    run_confirmed,
)
from mia.panel_api.actions import requester_name
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.connect_page import CONNECT_HEADERS, connect_shell
from mia.panel_api.connections import panel_now, state_engine, vault_of
from mia.state.human_links import HumanLink, HumanLinkStore, sealed_record_id
from mia.vault import REDACTOR

__all__ = ["CONFIRM_HEADERS", "router", "shell_router"]

CONFIRM_HEADERS: Final = CONNECT_HEADERS
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
_CHANGED: Final = "the operation changed after this link was made; nothing ran. Ask your agent for a new link"
_MAX_REASON: Final = 500

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfirmForm(_Body):
    """What the human decides on. ``summary`` and ``payload`` come from the agent's arguments (S-08)."""

    operation: str
    title: str
    """What the job does, written by MIA."""
    summary: str
    """Written from the agent's arguments: untrusted."""
    payload: dict[str, Any]
    """The job's arguments as the agent gave them: untrusted."""
    untrusted: list[str]
    """The fields written by the agent: ``summary`` and ``payload``."""
    digest: str
    expires_at: str
    requester: str
    """P24.07 (J-40): the agent that made the link, by its token's or OAuth client's name (untrusted)."""


class ConfirmSubmit(_Body):
    digest: str = Field(min_length=64, max_length=64)
    """The digest of the request the human saw; a changed request is refused."""
    password: str | None = Field(default=None, max_length=1024)
    totp_code: str | None = Field(default=None, max_length=16)


class ConfirmOutcome(_Body):
    outcome: str
    """``done`` or ``failed``."""
    reason: str | None
    """Why the job failed (redacted)."""


shell_router = APIRouter(tags=["confirm"])


@shell_router.get("/confirm/{link_id}", operation_id="confirmPageShell", response_model=None)
async def confirm_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which signs the human in before it asks for the request."""
    return await connect_shell(link_id, request)


router = APIRouter(prefix="/confirm", tags=["confirm"], dependencies=[Depends(require_session)])


def _open(request: Request, link_id: str) -> tuple[HumanLink, ConfirmRequest]:
    link = HumanLinkStore(state_engine(request)).live(link_id, purpose="confirm", now=panel_now(request))
    if link is None or link.subject not in CONFIRMED_OPERATIONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    opened = open_request(vault_of(request), link.link_hash, link.payload_digest)
    if opened is None or opened.operation != link.subject:
        raise HTTPException(status.HTTP_409_CONFLICT, _CHANGED)
    return link, opened


@router.get("/{link_id}", operation_id="getConfirmForm")
async def confirm_form(link_id: LinkId, request: Request, response: Response) -> ConfirmForm:
    """The operation and what the agent asked for; the link is checked, not used up."""
    response.headers.update(CONFIRM_HEADERS)
    link, opened = await anyio.to_thread.run_sync(_open, request, link_id)
    return ConfirmForm(
        operation=opened.operation,
        title=CONFIRMED_OPERATIONS[opened.operation].title,
        summary=opened.summary,
        payload=CONFIRMED_OPERATIONS[opened.operation].view(opened.payload),
        untrusted=["summary", "payload"],
        digest=link.payload_digest or "",
        expires_at=link.expires_at,
        requester=await anyio.to_thread.run_sync(requester_name, state_engine(request), link.principal),
    )


@router.post("/{link_id}", operation_id="submitConfirmForm")
async def confirm_submit(
    link_id: LinkId, body: ConfirmSubmit, request: Request, response: Response
) -> ConfirmOutcome:
    """Run the job once after the re-authentication; the outcome is kept for the agent's retry."""
    response.headers.update(CONFIRM_HEADERS)
    link, opened = await anyio.to_thread.run_sync(_open, request, link_id)
    if body.digest != link.payload_digest:
        raise HTTPException(status.HTTP_409_CONFLICT, _CHANGED)
    reauthenticate(
        request, body.password, body.totp_code, both_factors=True
    )  # a 403 runs nothing and keeps the link
    engine = state_engine(request)
    links = HumanLinkStore(engine)
    now = panel_now(request)
    if links.consume(link_id, purpose="confirm", now=now) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)  # used in between: single use
    operation = CONFIRMED_OPERATIONS[opened.operation]
    run = ConfirmRun(payload=opened.payload, engine=engine, app_state=request.app.state, now=now)
    try:
        await anyio.to_thread.run_sync(run_confirmed, operation, run)
    except Exception as exc:
        reason = REDACTOR.redact(f"{type(exc).__name__}: {exc}")[:_MAX_REASON]
        links.record_outcome(link_id, "failed", reason=reason)
        outcome = ConfirmOutcome(outcome="failed", reason=reason)
    else:
        links.record_outcome(link_id, "done")
        outcome = ConfirmOutcome(outcome="done", reason=None)
    vault_of(request).delete(sealed_record_id(link.link_hash))
    return outcome
