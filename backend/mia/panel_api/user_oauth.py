# SPDX-License-Identifier: AGPL-3.0-only

"""Sign in with the user's own OAuth client (P4.08; docs/panel/panel.md#source-cards). Every route needs a
session.

A source with ``auth.type: oauth2_user`` (Google Ads, later AdMob) keeps the user's OAuth client ID and secret
in the connection's credential; the refresh token comes from a browser sign-in:

- ``POST /api/connections/{id}/oauth/start``: the panel names its callback (``<origin>/oauth/callback``);
  MIA makes a PKCE pair (S256) and a one-time ``state``, keeps them in memory for ``PENDING_TTL`` and
  answers the provider's consent URL. The callback must be on a loopback host over http (a local install)
  or under the configured public URL over https (S-09).
- ``POST /api/oauth/complete``: the panel's callback page hands back ``state`` and ``code``; the pending
  sign-in is used once, the connector trades the code (with the verifier and the same redirect URI) for a
  refresh token, and the token joins the sealed credential (never shown again, U-08). The connection's
  status becomes ``untested`` until the next test.

**Enable writes (P9.05, D-13):** ``oauth/start`` with ``purpose: "write"`` (an ad network of the action
catalog only) runs the same sign-in for a user that may change the account; its token is sealed as the
separate write record ``connection_write.<id>`` (the OAuth client fields copied from the read credential)
and the read credential and the connection's status stay as they were.

The session cookie is ``SameSite=Strict``, so the provider's redirect lands on the panel's callback page (no
API call), and the page's same-site request carries the session and the CSRF token as usual.
"""

import asyncio
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Final, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import UserOAuthConnector, readable_error
from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.base.pkce import pkce_pair
from mia.connectors.base.spec import AuthType
from mia.manage.connections import CALL_TIMEOUT_SECONDS
from mia.panel_api.auth import require_session
from mia.panel_api.connections import source_connectors, state_engine, vault_of
from mia.panel_api.sources import CardError
from mia.state.connections import credential_record_id, record_credential_fields, write_credential_record_id
from mia.state.projects import ProjectStore
from mia.state.settings import public_url
from mia.vault import REDACTOR, Secret

__all__ = ["CALLBACK_PATH", "PENDING_TTL", "router"]

CALLBACK_PATH: Final = "/oauth/callback"
PENDING_TTL: Final = 600.0
"""Seconds a started sign-in stays usable."""
MAX_PENDING: Final = 20
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "::1"})


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OAuthStart(_Body):
    redirect_uri: str = Field(min_length=1, max_length=500)
    """The panel's callback page: ``<origin>/oauth/callback``."""
    purpose: Literal["read", "write"] = "read"
    """``write``: the "Enable writes" sign-in; its token becomes the separate write credential (D-13)."""


class OAuthStartResult(_Body):
    authorization_url: str
    """The provider's consent page; the panel opens it in the same tab."""


class OAuthComplete(_Body):
    state: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=2048)


class OAuthCompleteResult(_Body):
    ok: bool
    connection_id: str
    error: CardError | None


@dataclass(frozen=True, slots=True)
class Pending:
    connection_id: str
    verifier: str
    redirect_uri: str
    expires: float
    purpose: Literal["read", "write"] = "read"


def _pending(request: Request) -> dict[str, Pending]:
    store = getattr(request.app.state, "oauth_pending", None)
    if not isinstance(store, dict):
        store = {}
        request.app.state.oauth_pending = store
    return store


def _clock(request: Request) -> Callable[[], float]:
    clock = getattr(request.app.state, "oauth_clock", None)
    return clock if callable(clock) else time.monotonic


def _connector(request: Request, source: str) -> UserOAuthConnector:
    connector = source_connectors(request).get(source)
    if (
        connector is None
        or connector.spec.auth.type is not AuthType.OAUTH2_USER
        or not isinstance(connector, UserOAuthConnector)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{source} does not sign in with an OAuth client")
    return connector


def _credential(request: Request, connection_id: str) -> dict[str, str]:
    vault = vault_of(request)
    record = credential_record_id(connection_id)
    if not vault.exists(record):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "save the OAuth client ID and secret of this connection first"
        )
    values = json.loads(vault.get(record).reveal())
    credential = {str(k): str(v) for k, v in values.items()} if isinstance(values, dict) else {}
    for value in credential.values():
        REDACTOR.register(value)
    return credential


def check_redirect_uri(uri: str, public: str | None) -> str:
    """``uri`` if it is the panel's callback on a loopback host (http) or under the public URL (https)."""
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the redirect URI is not a URL") from None
    if parts.path != CALLBACK_PATH or parts.query or parts.fragment or parts.username or parts.password:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"the redirect URI must be the panel's {CALLBACK_PATH}"
        )
    host = (parts.hostname or "").lower()
    if parts.scheme == "http" and host in LOOPBACK_HOSTS and port is not None:
        return uri
    if parts.scheme == "https" and public is not None and f"https://{parts.netloc}" == public:
        return uri
    raise HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "sign in from the panel on a loopback address (http://127.0.0.1:<port>) or on the public URL "
        "set in Settings (https)",
    )


router = APIRouter(tags=["sources"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]


@router.post("/connections/{connection_id}/oauth/start", operation_id="startOAuthSignIn")
async def start_sign_in(connection_id: ConnectionId, body: OAuthStart, request: Request) -> OAuthStartResult:
    """The provider's consent URL for a fresh PKCE pair and one-time state bound to this connection."""
    store = ProjectStore(state_engine(request))
    connection = next((c for c in store.snapshot().connections if c.connection_id == connection_id), None)
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} does not exist")
    connector = _connector(request, connection.source)
    if body.purpose == "write" and connection.source not in PLATFORMS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{connection.source} has no write actions")
    redirect = check_redirect_uri(body.redirect_uri, public_url(state_engine(request)))
    credential = _credential(request, connection_id)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    try:
        url = connector.authorization_url(credential, redirect, state, challenge)
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, REDACTOR.redact(str(exc))) from None
    pending = _pending(request)
    now = _clock(request)()
    for key in [k for k, p in pending.items() if p.expires <= now]:
        del pending[key]
    while len(pending) >= MAX_PENDING:
        del pending[min(pending, key=lambda k: pending[k].expires)]
    pending[state] = Pending(connection_id, verifier, redirect, now + PENDING_TTL, body.purpose)
    return OAuthStartResult(authorization_url=url)


@router.post("/oauth/complete", operation_id="completeOAuthSignIn")
async def complete_sign_in(body: OAuthComplete, request: Request) -> OAuthCompleteResult:
    """Trade the code of a started sign-in (once) for the refresh token and seal it into the credential."""
    pending = _pending(request).pop(body.state, None)
    if pending is None or pending.expires <= _clock(request)():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "this sign-in is unknown, used or expired; start it again"
        )
    store = ProjectStore(state_engine(request))
    connection = next(
        (c for c in store.snapshot().connections if c.connection_id == pending.connection_id), None
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {pending.connection_id} does not exist")
    connector = _connector(request, connection.source)
    credential = _credential(request, connection.connection_id)
    REDACTOR.register(body.code)
    try:
        fields = await asyncio.wait_for(
            connector.complete_authorization(credential, body.code, pending.redirect_uri, pending.verifier),
            CALL_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        failure: ConnectorError = TransientError("the provider did not answer the sign-in in time")
    except ConnectorError as exc:
        failure = exc
    else:
        for value in fields.values():
            REDACTOR.register(value)
        merged = {**credential, **{str(k): str(v) for k, v in fields.items()}}
        if pending.purpose == "write":
            # D-13: the write sign-in's token is the separate write credential; the read side is untouched.
            vault_of(request).put(
                write_credential_record_id(connection.connection_id),
                Secret(json.dumps(merged, sort_keys=True)),
            )
            return OAuthCompleteResult(ok=True, connection_id=connection.connection_id, error=None)
        vault_of(request).put(
            credential_record_id(connection.connection_id), Secret(json.dumps(merged, sort_keys=True))
        )
        record_credential_fields(store.engine, connection.connection_id, merged)  # names only (P11.52)
        if connection.status != "untested":
            store.set_connection_status(connection.connection_id, "untested")
        return OAuthCompleteResult(ok=True, connection_id=connection.connection_id, error=None)
    spec = source_connectors(request)[connection.source].spec
    readable = readable_error(failure, spec)
    return OAuthCompleteResult(
        ok=False,
        connection_id=connection.connection_id,
        error=CardError(
            kind=readable.kind, reason=REDACTOR.redact(readable.reason), fix_url=readable.fix_url
        ),
    )
