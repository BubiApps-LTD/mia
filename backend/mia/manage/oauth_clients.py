# SPDX-License-Identifier: AGPL-3.0-only

"""The Agents page's OAuth section, shared by the panel and MCP (P17.22, R-MCP).

- ``oauth_section`` is the body of ``GET /api/mcp/oauth`` (``getOAuthSection``) and of the MCP tool
  ``oauth_clients_list``: whether OAuth is on, the issuer, the DCR switch, the stored clients and the live
  grants. Never a secret or its hash (U-08): ``ClientRegistry.clients`` reads neither.
- ``create_client`` is the body of ``POST /api/mcp/oauth/clients`` (``createOAuthClient``); the MCP tool
  ``oauth_client_create`` calls it for public clients only, so no secret is ever made for an agent.
- ``revoke_client`` and ``revoke_grant`` are the bodies of the two revoke routes (``revokeOAuthClient``,
  ``revokeOAuthGrant``) and of ``oauth_client_revoke``/``oauth_grant_revoke``.
- ``set_dcr`` is the body of ``PUT /api/mcp/oauth/dcr`` (``setOAuthDcr``); over MCP only ``enabled=False``
  reaches it (``oauth_dcr_set``): turning registration on stays the human's step (S-03).

The models keep their names and fields: ``panel/openapi.json`` does not change.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, select

from mia.oauth.registry import ClientRegistry, GrantInfo, RegisteredClient
from mia.state.schema import oauth_grants
from mia.state.settings import oauth_dcr_enabled, public_url, set_oauth_dcr_enabled

__all__ = [
    "OAuthClientInfo",
    "OAuthGrantInfo",
    "OAuthSection",
    "Scope",
    "UnknownOAuthItemError",
    "client_info",
    "create_client",
    "oauth_section",
    "revoke_client",
    "revoke_grant",
    "set_dcr",
]

Scope = Literal["read", "sync", "propose", "memory", "configure", "secrets", "admin"]
"""Every OAuth grant scope (``mia.oauth.store.SCOPES``); a grant listing never fails on a newer scope."""


class UnknownOAuthItemError(LookupError):
    """No stored client or grant has this ID."""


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


def client_info(info: RegisteredClient) -> OAuthClientInfo:
    """A stored client's metadata (no secret, no hash)."""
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


def oauth_section(engine: Engine) -> OAuthSection:
    """OAuth status, the DCR switch, the stored clients and the live grants."""
    issuer = public_url(engine)
    registry = ClientRegistry(engine)
    return OAuthSection(
        enabled=issuer is not None,
        issuer=issuer,
        dcr_enabled=oauth_dcr_enabled(engine),
        clients=[client_info(c) for c in registry.clients()],
        grants=[_grant(g) for g in registry.grants()],
    )


def create_client(
    engine: Engine, *, name: str, redirect_uris: list[str], confidential: bool
) -> tuple[OAuthClientInfo, str | None]:
    """Pre-register a client; its secret (confidential only) is returned now and never again.

    ``RegistrationError`` for a refused name or redirect URI.
    """
    info, secret = ClientRegistry(engine).register(
        name=name, redirect_uris=redirect_uris, confidential=confidential
    )
    return client_info(info), secret


def _stored(engine: Engine, client_id: str) -> RegisteredClient | None:
    return next((c for c in ClientRegistry(engine).clients() if c.client_id == client_id), None)


def revoke_client(engine: Engine, client_id: str) -> tuple[bool, OAuthClientInfo]:
    """Revoke a stored client and every grant it holds; ``False`` when it was already revoked.

    ``UnknownOAuthItemError`` when no stored client has this ID.
    """
    changed = ClientRegistry(engine).revoke(client_id)
    stored = _stored(engine, client_id)
    if stored is None:
        raise UnknownOAuthItemError(f"unknown client {client_id!r}")
    return changed, client_info(stored)


def revoke_grant(engine: Engine, grant_id: str) -> bool:
    """Revoke one grant; its tokens stop on the next request. ``False`` when it was already revoked.

    ``UnknownOAuthItemError`` when no grant has this ID.
    """
    if ClientRegistry(engine).revoke_grant(grant_id):
        return True
    with engine.connect() as conn:
        known = conn.execute(
            select(oauth_grants.c.grant_id).where(oauth_grants.c.grant_id == grant_id)
        ).first()
    if known is None:
        raise UnknownOAuthItemError(f"unknown grant {grant_id!r}")
    return False


def set_dcr(engine: Engine, enabled: bool) -> bool:
    """Turn Dynamic Client Registration (RFC 7591) on or off; ``True`` when the switch changed."""
    changed = oauth_dcr_enabled(engine) != enabled
    set_oauth_dcr_enabled(engine, enabled)
    return changed
