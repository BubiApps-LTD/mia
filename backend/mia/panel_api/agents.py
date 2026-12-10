# SPDX-License-Identifier: AGPL-3.0-only

"""MCP tab endpoints (P2.12, docs/panel/panel.md#mcp-tab). Every route needs a session.

- ``GET /api/mcp``: the MCP endpoint (public URL or loopback), every token (active and revoked) and the
  projects a token can be restricted to. Never a token or its hash (U-08).
- ``POST /api/mcp/tokens``: create a token (name, any non-empty subset of ``mia.mcp.tokens.SCOPES``, all or
  selected projects, optional table allowlist and the user-level tables switch). The answer carries the token
  and the client snippets **once** (``Cache-Control: no-store``); only the SHA-256 is stored
  (``mia.mcp.tokens.TokenStore``). The setup wizard's step 8 uses this same route.
- ``POST /api/mcp/tokens/{token_id}/revoke``: revoke; it takes effect on the next MCP request.
- ``GET /api/mcp/bundle``: the Claude Desktop extension ``mia.mcpb``, the same bytes ``mia mcp-bundle``
  writes (``mia.mcp.mcpb.build_mcpb``), so the owner downloads it from the panel instead of copying it out
  of the container (P13.21). The bundle holds no token and no user data.
- ``GET /api/mcp/calls``: the recent-calls view over ``mia.mcp.audit.AuditLog.recent`` (newest first,
  optionally of one token). Arguments and errors are what the agent sent and saw: untrusted text (S-08) that
  the panel shows as plain text.
"""

import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.mcp.audit import RECENT_DEFAULT, RECENT_MAX, AuditLog
from mia.mcp.mcpb import build_mcpb
from mia.mcp.tokens import TokenError, TokenInfo, TokenStore, client_snippets, endpoint_url
from mia.panel_api.auth import require_session
from mia.state.projects import ProjectStore
from mia.state.settings import public_url

__all__ = ["BUNDLE_FILE_NAME", "router"]

BUNDLE_FILE_NAME = "mia.mcpb"

Scope = Literal["read", "sync", "propose", "configure", "secrets", "admin"]


def _read_only() -> list[Scope]:
    return ["read"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class McpProjectChoice(_Body):
    project_id: str
    name: str


class McpTokenInfo(_Body):
    """A token as the panel lists it: never the token, never its hash."""

    token_id: str
    name: str
    scopes: list[Scope]
    projects: list[str] | None
    """``None``: all projects (portfolio scope included)."""
    tables: list[str] | None
    """``None``: every table; else the allowlist of ``<schema>.<table>`` names."""
    user_level_tables: bool
    created_at: str
    revoked_at: str | None
    active: bool


class McpTab(_Body):
    endpoint: str
    public_url: str | None
    tokens: list[McpTokenInfo]
    projects: list[McpProjectChoice]


class McpTokenRequest(_Body):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[Scope] = Field(default_factory=_read_only, min_length=1, max_length=6)
    projects: list[str] | None = Field(default=None, max_length=500)
    """``None``: all projects; else a non-empty list of project IDs."""
    tables: list[str] | None = Field(default=None, max_length=500)
    user_level_tables: bool = True


class McpIssuedToken(_Body):
    """Shown once: only the token's hash is stored."""

    info: McpTokenInfo
    token: str
    endpoint: str
    public_url: str | None
    snippets: dict[str, str]


class McpCall(_Body):
    call_id: int
    called_at: str
    token_id: str | None
    token_name: str | None
    tool: str
    arguments: str
    """JSON summary of the arguments (the SQL text whole); untrusted text (S-08)."""
    duration_ms: int
    row_count: int | None
    error: str | None


class McpCalls(_Body):
    calls: list[McpCall]
    limit: int


# --- helpers ---------------------------------------------------------------------------------------------


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def _info(token: TokenInfo) -> McpTokenInfo:
    return McpTokenInfo(
        token_id=token.token_id,
        name=token.name,
        scopes=list(token.scopes),  # type: ignore[arg-type]  # TokenStore admits only SCOPES
        projects=None if token.projects is None else list(token.projects),
        tables=None if token.tables is None else list(token.tables),
        user_level_tables=token.user_level_tables,
        created_at=token.created_at,
        revoked_at=token.revoked_at,
        active=token.active,
    )


def _tab(engine: Engine) -> McpTab:
    configured = public_url(engine)
    return McpTab(
        endpoint=endpoint_url(configured),
        public_url=configured,
        tokens=[_info(t) for t in TokenStore(engine).list()],
        projects=[
            McpProjectChoice(project_id=p.project_id, name=p.name)
            for p in ProjectStore(engine).snapshot().projects
        ],
    )


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/mcp", tags=["mcp"], dependencies=[Depends(require_session)])


@router.get("", operation_id="getMcpTab")
def get_mcp_tab(request: Request) -> McpTab:
    """The endpoint, every token (never the token itself) and the projects a token can be limited to."""
    return _tab(_engine(request))


@router.post("/tokens", operation_id="createMcpToken", status_code=status.HTTP_201_CREATED)
def create_mcp_token(body: McpTokenRequest, request: Request, response: Response) -> McpIssuedToken:
    """Issue a token; the token and the ready-to-paste client configuration are shown once."""
    engine = _engine(request)
    try:
        issued = TokenStore(engine).create(
            body.name,
            scopes=body.scopes,
            projects=body.projects,
            tables=body.tables,
            user_level_tables=body.user_level_tables,
        )
    except TokenError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    configured = public_url(engine)
    url = endpoint_url(configured)
    return McpIssuedToken(
        info=_info(issued.info),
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
        TokenStore(engine).revoke(token_id)
    except TokenError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    return _tab(engine)


@router.get(
    "/bundle",
    operation_id="downloadMcpBundle",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "The mia.mcpb extension."}},
)
def download_mcp_bundle() -> Response:
    """The Claude Desktop extension: the same deterministic bundle as ``mia mcp-bundle`` (no token inside)."""
    with tempfile.TemporaryDirectory(prefix="mia-mcpb-") as folder:
        content = build_mcpb(Path(folder) / BUNDLE_FILE_NAME).read_bytes()
    return Response(
        content=content,
        media_type="application/zip",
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
) -> McpCalls:
    """The recent MCP tool calls, newest first, optionally of one token."""
    calls = AuditLog(_engine(request)).recent(limit, token_id=token_id)
    return McpCalls(
        calls=[
            McpCall(
                call_id=c.call_id,
                called_at=c.called_at,
                token_id=c.token_id,
                token_name=c.token_name,
                tool=c.tool,
                arguments=c.arguments,
                duration_ms=c.duration_ms,
                row_count=c.row_count,
                error=c.error,
            )
            for c in calls
        ],
        limit=limit,
    )
