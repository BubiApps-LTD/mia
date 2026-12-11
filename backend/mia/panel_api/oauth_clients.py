# SPDX-License-Identifier: AGPL-3.0-only

"""The MCP tab's OAuth section (P10.02, docs/panel/panel.md#mcp-tab). Every route needs a session.

- ``GET /api/mcp/oauth``: whether OAuth is on (a public HTTPS URL), the issuer, the DCR switch, the stored
  clients (pre-registered and dynamic; never a secret or its hash, U-08) and the live grants.
- ``POST /api/mcp/oauth/clients``: pre-register a client (name, redirect URIs, public or confidential). The
  answer carries the generated ``client_id`` and, for a confidential client, its secret **once**
  (``Cache-Control: no-store``).
- ``POST /api/mcp/oauth/clients/{client_id}/revoke``: revoke a stored client and every grant it holds.
- ``POST /api/mcp/oauth/grants/{grant_id}/revoke``: revoke one grant (any client, CIMD ones included).
- ``PUT /api/mcp/oauth/dcr``: turn the opt-in Dynamic Client Registration endpoint on or off.

The bodies live in ``mia.manage.oauth_clients``, shared with the MCP tools (P17.22).
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.manage.oauth_clients import (
    OAuthClientInfo,
    OAuthSection,
    UnknownOAuthItemError,
    create_client,
    oauth_section,
    revoke_client,
    revoke_grant,
    set_dcr,
)
from mia.oauth.registry import MAX_REDIRECT_URIS, NAME_MAX, RegistrationError
from mia.panel_api.auth import require_session

__all__ = ["router"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OAuthClientRequest(_Body):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    redirect_uris: list[str] = Field(min_length=1, max_length=MAX_REDIRECT_URIS)
    confidential: bool = False


class OAuthIssuedClient(_Body):
    """Answered once: ``client_secret`` is never shown again."""

    client: OAuthClientInfo
    client_secret: str | None


class OAuthDcrUpdate(_Body):
    enabled: bool


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


router = APIRouter(prefix="/mcp/oauth", tags=["mcp"], dependencies=[Depends(require_session)])


@router.get("", operation_id="getOAuthSection")
def get_oauth_section(request: Request) -> OAuthSection:
    """OAuth status, the DCR switch, the stored clients and the live grants."""
    return oauth_section(_engine(request))


@router.post("/clients", operation_id="createOAuthClient", status_code=status.HTTP_201_CREATED)
def create_oauth_client(body: OAuthClientRequest, request: Request, response: Response) -> OAuthIssuedClient:
    """Pre-register a client; a confidential client's secret is shown once."""
    try:
        info, secret = create_client(
            _engine(request), name=body.name, redirect_uris=body.redirect_uris, confidential=body.confidential
        )
    except RegistrationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.description) from None
    response.headers["Cache-Control"] = "no-store"
    return OAuthIssuedClient(client=info, client_secret=secret)


@router.post("/clients/{client_id}/revoke", operation_id="revokeOAuthClient")
def revoke_oauth_client(client_id: str, request: Request) -> OAuthSection:
    """Revoke a stored client (idempotent) and every grant it holds."""
    engine = _engine(request)
    try:
        revoke_client(engine, client_id)
    except UnknownOAuthItemError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client") from None
    return oauth_section(engine)


@router.post("/grants/{grant_id}/revoke", operation_id="revokeOAuthGrant")
def revoke_oauth_grant(grant_id: str, request: Request) -> OAuthSection:
    """Revoke one live grant; its tokens stop working on the next request."""
    engine = _engine(request)
    try:
        changed = revoke_grant(engine, grant_id)
    except UnknownOAuthItemError:
        changed = False
    if not changed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown or already revoked grant")
    return oauth_section(engine)


@router.put("/dcr", operation_id="setOAuthDcr")
def put_oauth_dcr(body: OAuthDcrUpdate, request: Request) -> OAuthSection:
    """Turn Dynamic Client Registration (RFC 7591) on or off; off by default."""
    engine = _engine(request)
    set_dcr(engine, body.enabled)
    return oauth_section(engine)
