# SPDX-License-Identifier: AGPL-3.0-only

"""MCP tab endpoints (P2.12, docs/panel/panel.md#mcp-tab). Every route needs a session.

- ``GET /api/mcp``: the MCP endpoint (public URL or loopback), every token (active and revoked) and the
  projects a token can be restricted to. Never a token or its hash (U-08).
- ``POST /api/mcp/tokens``: create a token (name, any non-empty subset of ``mia.mcp.tokens.SCOPES``, all or
  selected projects, optional table allowlist, the user-level tables switch and ``expires_in_days``, P24.42:
  7, 30, 90 or 365 days from the panel clock, omitted or null for never). The answer carries the token
  and the client snippets **once** (``Cache-Control: no-store``); only the SHA-256 is stored
  (``mia.mcp.tokens.TokenStore``). The setup wizard's step 8 uses this same route.
- ``POST /api/mcp/tokens/{token_id}/revoke``: revoke; it takes effect on the next MCP request. With the local
  agent grant's ID it revokes the grant and every token minted from it (P21.08).
- ``PUT /api/mcp/agent-grant``: "Allow this agent" on the admin setup page (P21.08, ADR-0058): the local agent
  grant the ``mia agent-header`` helper mints from, with at most the ``setup`` preset's scopes (``propose``
  and ``admin`` are refused with 422 and nothing is stored) and all or some projects. Again while a grant is
  live it changes that grant; tokens already minted follow on their next request. No MCP tool: an agent never
  grants itself access.
- ``GET /api/mcp/bundle``: the Claude Desktop extension ``mia.mcpb``, the same bytes ``mia mcp-bundle``
  writes (``mia.mcp.mcpb.build_mcpb``), so the owner downloads it from the panel instead of copying it out
  of the container (P13.21). The bundle holds no token and no user data.
- The tab, revoke and bundle bodies are ``mia.manage.tokens`` (P17.20), which ``tokens_list``,
  ``token_revoke`` and ``mcp_bundle_get`` run.
- ``GET /api/mcp/calls``: the recent-calls view over ``mia.mcp.audit.AuditLog.recent`` (newest first,
  optionally of one token). Arguments and errors are what the agent sent and saw: untrusted text (S-08) that
  the panel shows as plain text. The body is ``mia.manage.audit.mcp_call_list`` (P17.19), which
  ``mcp_calls_list`` runs.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.manage.audit import McpCalls, mcp_call_list
from mia.manage.tokens import (
    BUNDLE_FILE_NAME,
    BUNDLE_MEDIA_TYPE,
    ExpiresInDays,
    McpTab,
    McpTokenInfo,
    Scope,
    bundle_bytes,
    expiry_ttl,
    mcp_tab,
    revoke_token,
    set_agent_grant,
    token_info,
)
from mia.mcp.audit import RECENT_DEFAULT, RECENT_MAX
from mia.mcp.tokens import TokenError, TokenStore, client_snippets, endpoint_url
from mia.panel_api.auth import Session, require_session
from mia.panel_api.connections import panel_now
from mia.state.settings import public_url

__all__ = ["BUNDLE_FILE_NAME", "router"]


def _read_only() -> list[Scope]:
    return ["read"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class McpTokenRequest(_Body):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[Scope] = Field(default_factory=_read_only, min_length=1, max_length=7)
    projects: list[str] | None = Field(default=None, max_length=500)
    """``None``: all projects; else a non-empty list of project IDs."""
    tables: list[str] | None = Field(default=None, max_length=500)
    user_level_tables: bool = True
    expires_in_days: ExpiresInDays | None = None
    """``None``: the token never expires; else it stops working that many days after it is created."""


class AgentGrantRequest(_Body):
    """The "Allow this agent" form: scopes from the ``setup`` preset only, all or some projects."""

    scopes: list[Scope] = Field(min_length=1, max_length=7)
    projects: list[str] | None = Field(default=None, max_length=500)
    """``None``: all projects; else a non-empty list of project IDs."""


class McpIssuedToken(_Body):
    """Shown once: only the token's hash is stored."""

    info: McpTokenInfo
    token: str
    endpoint: str
    public_url: str | None
    snippets: dict[str, str]


# --- helpers ---------------------------------------------------------------------------------------------


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/mcp", tags=["mcp"], dependencies=[Depends(require_session)])


@router.get("", operation_id="getMcpTab")
def get_mcp_tab(request: Request) -> McpTab:
    """The endpoint, every token (never the token itself) and the projects a token can be limited to."""
    return mcp_tab(_engine(request))


@router.post("/tokens", operation_id="createMcpToken", status_code=status.HTTP_201_CREATED)
def create_mcp_token(body: McpTokenRequest, request: Request, response: Response) -> McpIssuedToken:
    """Issue a token; the token and the ready-to-paste client configuration are shown once."""
    engine = _engine(request)
    try:
        issued = TokenStore(engine, clock=lambda: panel_now(request)).create(
            body.name,
            scopes=body.scopes,
            projects=body.projects,
            tables=body.tables,
            user_level_tables=body.user_level_tables,
            ttl=expiry_ttl(body.expires_in_days),
        )
    except TokenError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    configured = public_url(engine)
    url = endpoint_url(configured)
    return McpIssuedToken(
        info=token_info(issued.info),
        token=issued.token,
        endpoint=url,
        public_url=configured,
        snippets=dict(client_snippets(url, issued.token)),
    )


@router.post("/tokens/{token_id}/revoke", operation_id="revokeMcpToken")
def revoke_mcp_token(token_id: str, request: Request) -> McpTab:
    """Revoke a token (idempotent); the next MCP request with it gets 401."""
    engine = _engine(request)
    try:
        revoke_token(engine, token_id)
    except TokenError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    return mcp_tab(engine)


@router.put("/agent-grant", operation_id="setAgentGrant")
def put_agent_grant(body: AgentGrantRequest, session: Session, request: Request) -> McpTab:
    """Allow the local helper agent (or change what it may do): never wider than the ``setup`` preset."""
    engine = _engine(request)
    try:
        return set_agent_grant(engine, body.scopes, body.projects, session_id=session.session_id)
    except TokenError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@router.get(
    "/bundle",
    operation_id="downloadMcpBundle",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "The mia.mcpb extension."}},
)
def download_mcp_bundle() -> Response:
    """The Claude Desktop extension: the same deterministic bundle as ``mia mcp-bundle`` (no token inside)."""
    return Response(
        content=bundle_bytes(),
        media_type=BUNDLE_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{BUNDLE_FILE_NAME}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/calls", operation_id="listMcpCalls")
def list_mcp_calls(
    request: Request,
    limit: int = Query(default=RECENT_DEFAULT, ge=1, le=RECENT_MAX),
    token_id: str | None = Query(default=None, max_length=64),
    without_local_agent: bool = Query(default=False),
) -> McpCalls:
    """The recent MCP tool calls, newest first, optionally of one token or without the setup token's and the
    header helper tokens' calls (P24.97: the Connect tab's check of another client)."""
    return mcp_call_list(
        _engine(request), limit=limit, token_id=token_id, without_local_agent=without_local_agent
    )
