# SPDX-License-Identifier: AGPL-3.0-only

"""Sign in with the user's own OAuth client (P4.08; docs/panel/panel.md#source-cards). Every route needs a
session.

A source with ``auth.type: oauth2_user`` (Google Ads, later AdMob) keeps the user's OAuth client ID and secret
in the connection's credential; the refresh token comes from a browser sign-in:

- ``POST /api/connections/{id}/oauth/start``: the panel names its callback (``<origin>/oauth/callback``);
  MIA makes a PKCE pair (S256) and a one-time ``state`` and answers the provider's consent URL. The pending
  sign-in is an ``oauth`` row of ``human_links`` with its verifier sealed in the vault
  (``mia.manage.user_oauth``, P17.08), so a restart does not lose it; it is usable for 15 minutes. The
  callback must be on a loopback host over http (a local install) or under the configured public URL over
  https (S-09).
- ``POST /api/oauth/complete``: the panel's callback page hands back ``state`` and ``code``; the pending
  sign-in is used once, the connector trades the code (with the verifier and the same redirect URI) for a
  refresh token, and the token joins the sealed credential (never shown again, U-08). The connection's
  status becomes ``untested`` until the next test. A sign-in started from an agent's credential page
  (``connection_credential_link``, P17.08) is then tested at once (the panel's Test) and its outcome
  (``saved_and_tested`` or ``saved_test_failed``) is recorded on the agent's link; a refused code leaves the
  agent's link open so the human can start again from the same page. The agent's link is used up before the
  token is saved, so a second sign-in started from the same page (another tab) saves nothing (P17 review r1).

**Enable writes (P9.05, D-13):** ``oauth/start`` with ``purpose: "write"`` (an ad network of the action
catalog only) runs the same sign-in for a user that may change the account; its token is sealed as the
separate write record ``connection_write.<id>`` (the OAuth client fields copied from the read credential)
and the read credential and the connection's status stay as they were.

The session cookie is ``SameSite=Strict``, so the provider's redirect lands on the panel's callback page (no
API call), and the page's same-site request carries the session and the CSRF token as usual.
"""

import asyncio
import json
from typing import Annotated, Final, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import UserOAuthConnector, readable_error
from mia.connectors.base.errors import ConnectorError, TransientError
from mia.connectors.base.spec import AuthType
from mia.manage import user_oauth
from mia.manage.connections import CALL_TIMEOUT_SECONDS, load_credential, run_connection_test
from mia.panel_api.auth import require_session
from mia.panel_api.connections import panel_now, source_connectors, state_engine, vault_of
from mia.panel_api.sources import CardError
from mia.state.connections import credential_record_id, record_credential_fields, write_credential_record_id
from mia.state.demo import DemoConnectionError, refuse_demo_credential
from mia.state.human_links import DEFAULT_TTL, HumanLinkStore
from mia.state.projects import ProjectStore
from mia.state.settings import public_url
from mia.vault import REDACTOR, Secret

__all__ = [
    "CALLBACK_PATH",
    "PENDING_TTL",
    "OAuthStartResult",
    "check_redirect_uri",
    "oauth_connector",
    "router",
]

CALLBACK_PATH: Final = "/oauth/callback"
PENDING_TTL: Final = DEFAULT_TTL
"""How long a started sign-in stays usable (a ``human_links`` row)."""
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


def oauth_connector(request: Request, source: str) -> UserOAuthConnector:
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
    try:
        refuse_demo_credential(state_engine(request), connection_id)  # P22.06: no sign-in for a demo one
    except DemoConnectionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    connector = oauth_connector(request, connection.source)
    if body.purpose == "write" and connection.source not in PLATFORMS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{connection.source} has no write actions")
    redirect = check_redirect_uri(body.redirect_uri, public_url(state_engine(request)))
    credential = _credential(request, connection_id)
    try:
        url = user_oauth.start(
            state_engine(request),
            vault_of(request),
            connector,
            connection_id,
            credential,
            redirect,
            now=panel_now(request),
            purpose=body.purpose,
        )
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, REDACTOR.redact(str(exc))) from None
    return OAuthStartResult(authorization_url=url)


@router.post("/oauth/complete", operation_id="completeOAuthSignIn")
async def complete_sign_in(body: OAuthComplete, request: Request) -> OAuthCompleteResult:
    """Trade the code of a started sign-in (once) for the refresh token and seal it into the credential."""
    REDACTOR.register(body.state)
    pending = user_oauth.take(state_engine(request), vault_of(request), body.state, now=panel_now(request))
    if pending is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "this sign-in is unknown, used or expired; start it again"
        )
    store = ProjectStore(state_engine(request))
    connection = next(
        (c for c in store.snapshot().connections if c.connection_id == pending.connection_id), None
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {pending.connection_id} does not exist")
    connector = oauth_connector(request, connection.source)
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
        if pending.agent_link is not None and not _use_agent_link(request, pending.agent_link):
            # P17 review r1: another tab's sign-in from the same page used the single-use link up and saved
            # its token, which the agent's outcome describes; this one saves nothing
            return OAuthCompleteResult(
                ok=False,
                connection_id=connection.connection_id,
                error=CardError(
                    kind="link_used",
                    reason="this credential page was already used or ran out; nothing was saved. Ask the "
                    "agent for a new link to sign in again",
                    fix_url=None,
                ),
            )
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
        if pending.agent_link is not None:
            await _test_for_agent(request, pending.agent_link, connection.connection_id)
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


def _use_agent_link(request: Request, agent_link: str) -> bool:
    """P17.08: a sign-in started from an agent's credential page uses that single-use link up, before its
    token is saved (P17 review r1); False when it ran out or another sign-in used it meanwhile."""
    links = HumanLinkStore(state_engine(request))
    now = panel_now(request)
    return links.consume_hash(agent_link, purpose=user_oauth.OAUTH_PURPOSE, now=now) is not None


async def _test_for_agent(request: Request, agent_link: str, connection_id: str) -> None:
    """P17.08: tests the credential a sign-in from an agent's credential page saved (its link already used
    up, ``_use_agent_link``) with the panel's Test and records the outcome the agent's retry reads; never the
    code or the token."""
    engine = state_engine(request)
    now = panel_now(request)
    links = HumanLinkStore(engine)
    saved = next(c for c in ProjectStore(engine).snapshot().connections if c.connection_id == connection_id)
    connector = source_connectors(request).get(saved.source)
    credential = load_credential(vault_of(request), connection_id)  # registers each value with the redactor
    if connector is None or credential is None:
        links.record_outcome_hash(
            agent_link, "saved_test_failed", reason=f"MIA cannot test {saved.source} in this build"
        )
        return
    outcome = await run_connection_test(
        engine,
        connector,
        saved,
        credential,
        pulls_connectors=getattr(request.app.state, "pulls_connectors", False) is True,
        now=now,
        recovery=getattr(request.app.state, "auth_recovery", None),
    )
    if outcome.error is None:
        links.record_outcome_hash(agent_link, "saved_and_tested")
    else:
        reason = f"{outcome.error.kind}: {outcome.error.reason}"
        links.record_outcome_hash(agent_link, "saved_test_failed", reason=reason)
