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
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.oauth.registry import (
    MAX_REDIRECT_URIS,
    NAME_MAX,
    ClientRegistry,
    GrantInfo,
    RegisteredClient,
    RegistrationError,
)
from mia.panel_api.auth import require_session
from mia.state.settings import oauth_dcr_enabled, public_url, set_oauth_dcr_enabled

__all__ = ["router"]

Scope = Literal["read", "sync", "propose"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OAuthClientInfo(_Body):
    """A stored client: never its secret or the secret's hash."""

    client_id: str
    kind: Literal["registered", "dynamic"]
    name: str
    redirect_uris: list[str]
    confidential: bool
    created_at: str
    revoked_at: str | None
    active: bool


class OAuthGrantInfo(_Body):
    grant_id: str
    client_id: str
    """A stored client's ID, or the URL of a CIMD client's metadata document."""
    scopes: list[Scope]
    created_at: str


class OAuthSection(_Body):
    enabled: bool
    """OAuth is on only with a public HTTPS URL (S-09)."""
    issuer: str | None
    dcr_enabled: bool
    clients: list[OAuthClientInfo]
    grants: list[OAuthGrantInfo]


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


def _client(info: RegisteredClient) -> OAuthClientInfo:
    return OAuthClientInfo(
        client_id=info.client_id,
        kind=info.kind,  # type: ignore[arg-type]  # the table's check constraint admits only these
        name=info.name,
        redirect_uris=list(info.redirect_uris),
        confidential=info.confidential,
        created_at=info.created_at,
        revoked_at=info.revoked_at,
        active=info.active,
    )


def _grant(info: GrantInfo) -> OAuthGrantInfo:
    return OAuthGrantInfo(
        grant_id=info.grant_id,
        client_id=info.client_id,
        scopes=list(info.scopes),  # type: ignore[arg-type]  # parse_scopes admits only SCOPES
        created_at=info.created_at,
    )


def _section(engine: Engine) -> OAuthSection:
    issuer = public_url(engine)
    registry = ClientRegistry(engine)
    return OAuthSection(
        enabled=issuer is not None,
        issuer=issuer,
        dcr_enabled=oauth_dcr_enabled(engine),
        clients=[_client(c) for c in registry.clients()],
        grants=[_grant(g) for g in registry.grants()],
    )


router = APIRouter(prefix="/mcp/oauth", tags=["mcp"], dependencies=[Depends(require_session)])


@router.get("", operation_id="getOAuthSection")
def get_oauth_section(request: Request) -> OAuthSection:
    """OAuth status, the DCR switch, the stored clients and the live grants."""
    return _section(_engine(request))


@router.post("/clients", operation_id="createOAuthClient", status_code=status.HTTP_201_CREATED)
def create_oauth_client(body: OAuthClientRequest, request: Request, response: Response) -> OAuthIssuedClient:
    """Pre-register a client; a confidential client's secret is shown once."""
    try:
        info, secret = ClientRegistry(_engine(request)).register(
            name=body.name, redirect_uris=body.redirect_uris, confidential=body.confidential
        )
    except RegistrationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.description) from None
    response.headers["Cache-Control"] = "no-store"
    return OAuthIssuedClient(client=_client(info), client_secret=secret)


@router.post("/clients/{client_id}/revoke", operation_id="revokeOAuthClient")
def revoke_oauth_client(client_id: str, request: Request) -> OAuthSection:
    """Revoke a stored client (idempotent) and every grant it holds."""
    engine = _engine(request)
    registry = ClientRegistry(engine)
    if not registry.revoke(client_id) and all(c.client_id != client_id for c in registry.clients()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
    return _section(engine)


@router.post("/grants/{grant_id}/revoke", operation_id="revokeOAuthGrant")
def revoke_oauth_grant(grant_id: str, request: Request) -> OAuthSection:
    """Revoke one live grant; its tokens stop working on the next request."""
    engine = _engine(request)
    if not ClientRegistry(engine).revoke_grant(grant_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown or already revoked grant")
    return _section(engine)


@router.put("/dcr", operation_id="setOAuthDcr")
def put_oauth_dcr(body: OAuthDcrUpdate, request: Request) -> OAuthSection:
    """Turn Dynamic Client Registration (RFC 7591) on or off; off by default."""
    engine = _engine(request)
    set_oauth_dcr_enabled(engine, body.enabled)
    return _section(engine)
