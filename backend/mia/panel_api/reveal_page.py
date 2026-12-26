# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use page where the human creates the agent token an agent asked for (P17.21, ADR-0045).

MCP ``mcp_token_create`` never returns a token. It checks the request (never wider than the caller's own
token; under the setup token the human's confirmation here replaces that rule), seals it in the vault under a
``token_reveal`` link (``mia.manage.tokens.seal_token_request``) and asks the human to open
``/reveal/<link>``. The token is created here and shown here once; the agent learns only the outcome.

- ``GET /reveal/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``): the panel SPA's ``index.html``
  (a plain notice when the panel is not built). It carries nothing of the link. The SPA signs the human in
  first: the link alone reveals nothing (URL elicitation forbids pre-authenticated links).
- ``GET /api/reveal/{link_id}``: behind ``require_session``. The live link's request: the name (written by the
  agent, marked untrusted, S-08), the scopes, projects and expiry asked for, whether the setup token asked,
  and the projects to narrow to. A request whose digest no longer matches the link is a 409.
- ``POST /api/reveal/{link_id}``: behind ``require_session`` with the CSRF header. The body carries the
  scopes, projects and expiry (``expires_in_days``, P24.42) the human chose; they may only narrow the request
  (a wider choice, a longer expiry or none after the agent asked for one, is a 422 that keeps the link). The
  token is created through ``TokenStore.create``, the link is used up by a compare-and-set (a link used in
  between revokes the new token and answers 404; every other unused link of the same step ends
  with it, P16.29, so a replacement printed link never makes a second token), the outcome ``done`` is
  recorded, the sealed request is deleted, and the token with the client snippets is answered once.

Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``. An unknown, used or
expired link is one 404, so the page never says which.
"""

from typing import Annotated, Final

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response as StarletteResponse

from mia.manage.tokens import (
    ExpiresInDays,
    McpProjectChoice,
    Scope,
    TokenRequest,
    expiry_ttl,
    narrowed,
    narrowed_expiry,
    open_token_request,
    token_info,
)
from mia.mcp.tokens import TokenError, TokenStore, client_snippets, endpoint_url
from mia.panel_api.agents import McpIssuedToken
from mia.panel_api.auth import require_session
from mia.panel_api.connect_page import CONNECT_HEADERS, connect_shell
from mia.panel_api.connections import panel_now, state_engine, vault_of
from mia.state.human_links import HumanLink, HumanLinkStore, sealed_record_id
from mia.state.projects import ProjectStore
from mia.state.settings import public_url

__all__ = ["REVEAL_HEADERS", "router", "shell_router"]

REVEAL_HEADERS: Final = CONNECT_HEADERS
PURPOSE: Final = "token_reveal"
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
_CHANGED: Final = "the request changed after this link was made; nothing was created. Ask your agent again"

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RevealForm(_Body):
    """What the agent asked for; ``name`` is written by the agent (S-08)."""

    name: str
    """Written by the agent: untrusted."""
    scopes: list[Scope]
    """The scopes asked for: the human may untick, never add."""
    projects: list[str] | None
    """The projects asked for; ``None``: all projects."""
    project_choices: list[McpProjectChoice]
    """The projects the human may narrow to: the asked ones, or every project when all were asked."""
    tables: list[str] | None
    user_level_tables: bool
    setup_token: bool
    """Asked with the setup token: the human's confirmation here is what limits the token."""
    untrusted: list[str]
    expires_at: str
    """When this link stops working, UTC (not the token's expiry)."""
    expires_in_days: ExpiresInDays | None = None
    """The token lifetime the agent asked for (P24.42); ``None``: never expires. The human may keep or
    shorten it."""


class RevealChoice(_Body):
    scopes: list[Scope] = Field(min_length=1, max_length=7)
    projects: list[str] | None = Field(default=None, max_length=500)
    """``None``: all projects (only when the agent asked for all)."""
    expires_in_days: ExpiresInDays | None = None
    """``None``: never expires (only when the agent asked for never); else the asked days or fewer."""


shell_router = APIRouter(tags=["reveal"])


@shell_router.get("/reveal/{link_id}", operation_id="revealPageShell", response_model=None)
async def reveal_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which signs the human in before it asks for the request."""
    return await connect_shell(link_id, request)


router = APIRouter(prefix="/reveal", tags=["reveal"], dependencies=[Depends(require_session)])


def _open(request: Request, link_id: str) -> tuple[HumanLink, TokenRequest]:
    link = HumanLinkStore(state_engine(request)).live(link_id, purpose=PURPOSE, now=panel_now(request))
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    opened = open_token_request(vault_of(request), link.link_hash, link.payload_digest)
    if opened is None:
        raise HTTPException(status.HTTP_409_CONFLICT, _CHANGED)
    return link, opened


def _form(request: Request, link_id: str) -> RevealForm:
    link, opened = _open(request, link_id)
    projects = ProjectStore(state_engine(request)).snapshot().projects
    choices = [
        McpProjectChoice(project_id=p.project_id, name=p.name)
        for p in projects
        if opened.projects is None or p.project_id in opened.projects
    ]
    return RevealForm(
        name=opened.name,
        scopes=list(opened.scopes),  # type: ignore[arg-type]  # checked against SCOPES when sealed
        projects=None if opened.projects is None else list(opened.projects),
        project_choices=choices,
        tables=None if opened.tables is None else list(opened.tables),
        user_level_tables=opened.user_level_tables,
        setup_token=opened.setup_token,
        untrusted=["name"],
        expires_at=link.expires_at,
        expires_in_days=opened.expires_in_days,  # type: ignore[arg-type]  # checked when opened
    )


@router.get("/{link_id}", operation_id="getRevealForm")
async def reveal_form(link_id: LinkId, request: Request, response: Response) -> RevealForm:
    """What the agent asked for; the link is checked, not used up."""
    response.headers.update(REVEAL_HEADERS)
    return await anyio.to_thread.run_sync(_form, request, link_id)


def _reveal(request: Request, link_id: str, body: RevealChoice) -> McpIssuedToken:
    link, opened = _open(request, link_id)
    try:
        scopes, projects = narrowed(opened, body.scopes, body.projects)
        days = narrowed_expiry(opened.expires_in_days, body.expires_in_days)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    engine = state_engine(request)
    tokens = TokenStore(engine, clock=lambda: panel_now(request))
    try:
        issued = tokens.create(
            opened.name,
            scopes=scopes,
            projects=projects,
            tables=opened.tables,
            user_level_tables=opened.user_level_tables,
            ttl=expiry_ttl(days),
        )
    except TokenError as exc:  # e.g. a project deleted since: the link stays for another choice
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    links = HumanLinkStore(engine)
    if links.consume(link_id, purpose=PURPOSE, retire_siblings=True, now=panel_now(request)) is None:
        tokens.revoke(issued.info.token_id)  # used in between: single use, never two tokens
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    links.record_outcome(link_id, "done")
    vault_of(request).delete(sealed_record_id(link.link_hash))
    configured = public_url(engine)
    url = endpoint_url(configured)
    return McpIssuedToken(
        info=token_info(issued.info),
        token=issued.token,
        endpoint=url,
        public_url=configured,
        snippets=dict(client_snippets(url, issued.token)),
    )


@router.post("/{link_id}", operation_id="submitRevealForm")
async def reveal_submit(
    link_id: LinkId, body: RevealChoice, request: Request, response: Response
) -> McpIssuedToken:
    """Create the token with the human's choice and show it once; the agent learns only ``done``."""
    response.headers.update(REVEAL_HEADERS)
    return await anyio.to_thread.run_sync(_reveal, request, link_id, body)
