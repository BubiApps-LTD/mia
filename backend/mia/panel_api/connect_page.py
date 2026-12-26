# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use credential page an agent sends the human to (P16.11, ADR-0043, docs/panel/panel.md).

MCP ``connection_credential_link`` makes a ``credential`` link (``mia.state.human_links``) and asks the human
to open ``/connect/<link>``. The key is typed there, in the human's browser on the MIA origin, and never
passes through the agent or the LLM (U-08/S-01).

- ``GET /connect/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``). It is the panel SPA's
  ``index.html`` (or a plain notice when the panel is not built) and carries nothing of the link: no form, no
  connection. The SPA shows the panel sign-in (password, plus TOTP when on) first when there is no session.
- ``GET /api/connect/{link_id}``: the form, behind ``require_session``: the connection, its project and the
  connector's credential fields from ``connector.yaml``. The link is checked (unused, unexpired, purpose
  ``credential``) and so is its binding (the connection is still bound to or owned by the link's project,
  U-09); it is not used up.
- ``POST /api/connect/{link_id}``: the submit, behind ``require_session`` with the CSRF header. The values are
  validated first (a refused form leaves the link usable), then the link is used up by a compare-and-set, the
  key is saved with ``mia.manage.connections.replace_credential`` (the code of ``PUT
  /api/connections/{id}/credential``) and tested with ``run_connection_test`` (the panel's Test, P16.04). The
  outcome (``saved_and_tested`` or ``saved_test_failed`` with the redacted reason) is recorded on the link for
  the agent's retry.

GitHub (P17.04) has no ``connector.yaml``: its form is one PAT field, and the submit tests the token on GitHub
before anything is saved (``mia.panel_api.github.tested_token``, the code of ``POST /api/github/connections``
and ``PUT /api/github/connections/{id}/token``). A refused token is a 422 with the readable reason and keeps
the link; an accepted one uses the link up, is sealed, sets the token's expiry and makes the connection
``active``. A link without a project is for a new account-level connection no project has claimed yet (MCP
makes one only for an all-projects token); it opens only while the connection has no binding.

An OAuth source (``auth.type: oauth2_user``, P17.08) gets an ``oauth`` link instead: the form offers the
OAuth client fields (never the field the sign-in fills) and ``sign_in: true``, and
``POST /api/connect/{link_id}/oauth/start`` saves the client fields when given (``replace_credential``), then
starts the provider sign-in like the panel's ``startOAuthSignIn`` (``mia.manage.user_oauth.start``) and
answers the consent URL the page redirects to. The link is not used up there: the provider returns to
``/oauth/callback``, ``POST /api/oauth/complete`` finishes the sign-in under the human's session, uses the
link up, tests the credential and records the outcome for the agent. The pending sign-in survives a restart.

A write-key link (P17.10, D-13) is a ``credential`` link marked ``WRITE_KEY_MARK``, made by MCP
``connection_credential_link(purpose="write")`` for an ad network of the action catalog. Its form is the
connector's credential form with ``write_key: true``; the submit runs the panel's "Enable writes" steps
(``mia.manage.write_credentials``): the key is tested first (a refusal is a 422 that keeps the link), then the
link is used up and the key sealed as the write record ``connection_write.<id>``; the read credential is never
touched. Enabling writes stays a human act on this page and never reaches MCP.

Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``; no answer echoes a
value. An unknown, used, expired or unbound link is a 404 with one message, so the page never says which.
"""

from pathlib import Path
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response as StarletteResponse

from mia.connectors.base.errors import ConnectorError
from mia.connectors.github.api import PERMISSIONS as GITHUB_PERMISSIONS
from mia.manage import user_oauth
from mia.manage.connections import load_credential, replace_credential, run_connection_test
from mia.manage.sources import GITHUB_SOURCE
from mia.manage.write_credentials import (
    WriteCredentialRefusedError,
    check_write_credential,
    store_write_credential,
    write_key_refusal,
)
from mia.panel_api.actions import requester_name
from mia.panel_api.auth import require_session
from mia.panel_api.connections import (
    connector_specs,
    panel_now,
    source_connectors,
    state_engine,
    vault_of,
)
from mia.panel_api.forms import CredentialField, credential_fields, validate_credential
from mia.panel_api.github import seal_token, tested_token
from mia.panel_api.user_oauth import OAuthStartResult, check_redirect_uri, oauth_connector
from mia.state.connections import credential_record_id
from mia.state.demo import DemoConnectionError, refuse_demo_credential
from mia.state.human_links import WRITE_KEY_MARK, HumanLink, HumanLinkStore
from mia.state.projects import Connection, ProjectNotFoundError, ProjectSnapshot, ProjectStore
from mia.state.settings import public_url
from mia.vault import REDACTOR

__all__ = ["CONNECT_HEADERS", "router", "shell_router"]

CONNECT_HEADERS: Final = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
_NOT_BUILT: Final = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>MIA</title></head><body>'
    "<p>The MIA panel is not built on this server, so this page cannot open. Enter the key in the MIA panel "
    "instead.</p></body></html>"
)

MAX_GITHUB_TOKEN: Final = 300
GITHUB_TOKEN_FIELD: Final = CredentialField(
    name="token",
    title="Fine-grained personal access token",
    description=f"Starts with github_pat_. Repository access: the app's repositories; {GITHUB_PERMISSIONS}.",
    required=True,
    multiline=False,
    secret=True,
    options=None,
)
"""GitHub's form (P17.04): GitHub has no connector.yaml, so the page offers the panel's PAT field."""

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectForm(_Body):
    """What the page shows before the key is typed: never a saved value (U-08)."""

    connection_id: str
    display_name: str
    source: str
    source_name: str
    project_id: str
    project_name: str
    credential_set: bool
    """Whether a key is saved already (the new one replaces it)."""
    fields: list[CredentialField]
    expires_at: str
    sign_in: bool = False
    """P17.08: an OAuth source; the page starts the provider sign-in instead of saving a key."""
    write_key: bool = False
    """P17.10: the connection's write key (D-13); it is saved as the write record, the read key stays."""
    requester: str
    """P24.07 (J-40): the agent that made the link, by its token's or OAuth client's name (untrusted)."""


class ConnectSubmit(_Body):
    values: dict[str, str] = Field(max_length=32)


class ConnectSignInStart(_Body):
    values: dict[str, str] = Field(default_factory=dict, max_length=32)
    """The OAuth client fields; empty to sign in with the saved ones."""
    redirect_uri: str = Field(min_length=1, max_length=500)
    """The panel's callback page: ``<origin>/oauth/callback``."""


class ConnectOutcome(_Body):
    """What the human sees after the submit; the agent learns only ``outcome`` (and the reason)."""

    outcome: str
    """``saved_and_tested`` or ``saved_test_failed``."""
    status: str
    reason: str | None
    """Why the test failed, from the source (redacted)."""
    fix_url: str | None


# --- the public shell ------------------------------------------------------------------------------------

shell_router = APIRouter(tags=["connect"])


@shell_router.get("/connect/{link_id}", operation_id="connectPageShell", response_model=None)
async def connect_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which signs the human in before it asks for the form."""
    del link_id  # the shell is the same for every link; the form comes from the session-guarded API
    folder = getattr(request.app.state, "panel_dir", None)
    index = Path(folder) / "index.html" if folder is not None else None
    if index is not None and index.is_file():
        return FileResponse(index, headers=CONNECT_HEADERS, media_type="text/html")
    return HTMLResponse(_NOT_BUILT, headers=CONNECT_HEADERS)


# --- the session-guarded form ----------------------------------------------------------------------------

router = APIRouter(prefix="/connect", tags=["connect"], dependencies=[Depends(require_session)])


def _bound(snapshot: ProjectSnapshot, link: HumanLink) -> Connection | None:
    """The link's connection while it is still bound to or owned by the link's project (U-09).

    A link without a project (P17.04) is for a new account-level connection no project has claimed yet; MCP
    makes it only for an all-projects token, and it opens only while the connection has no binding."""
    project = link.project_id
    if link.subject is None:
        return None
    if project is None:
        return next(
            (
                c
                for c in snapshot.connections
                if c.connection_id == link.subject
                and c.level == "account"
                and all(b.connection_id != c.connection_id for b in snapshot.bindings)
            ),
            None,
        )
    if snapshot.project(project) is None:
        return None
    bound = {b.connection_id for b in snapshot.bindings if b.project_id == project}
    bound |= {c.connection_id for c in snapshot.connections if c.owner_project_id == project}
    return next(
        (c for c in snapshot.connections if c.connection_id == link.subject and c.connection_id in bound),
        None,
    )


def _open(
    request: Request, link_id: str, purposes: tuple[str, ...] = ("credential",)
) -> tuple[HumanLink, Connection, ProjectSnapshot]:
    links = HumanLinkStore(state_engine(request))
    now = panel_now(request)
    link = next(
        (found for p in purposes if (found := links.live(link_id, purpose=p, now=now)) is not None), None
    )
    if link is None or link.principal.startswith(user_oauth.SIGN_IN_PREFIX):  # a started sign-in is no page
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    snapshot = ProjectStore(state_engine(request)).snapshot()
    connection = _bound(snapshot, link)
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    return link, connection, snapshot


@router.get("/{link_id}", operation_id="getConnectForm")
async def connect_form(link_id: LinkId, request: Request, response: Response) -> ConnectForm:
    """The connection and its credential form; the link is checked, not used up."""
    response.headers.update(CONNECT_HEADERS)
    link, connection, snapshot = _open(request, link_id, ("credential", user_oauth.OAUTH_PURPOSE))
    sign_in = link.purpose == user_oauth.OAUTH_PURPOSE
    write_key = link.payload_digest == WRITE_KEY_MARK
    if write_key:
        refusal = write_key_refusal(connection.source, connector_specs(request).get(connection.source))
        if refusal is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, refusal)
    if connection.source == GITHUB_SOURCE:
        source_name, fields = "GitHub", [GITHUB_TOKEN_FIELD]
    else:
        spec = connector_specs(request).get(connection.source)
        if spec is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"the connector for {connection.source} has not shipped"
            )
        source_name, fields = spec.display_name, credential_fields(spec)
        if sign_in:
            fields = [f for f in fields if f.name != spec.auth.sign_in_field]
    project = snapshot.project(link.project_id or "")
    return ConnectForm(
        connection_id=connection.connection_id,
        display_name=connection.display_name,
        source=connection.source,
        source_name=source_name,
        project_id=link.project_id or "",
        project_name=project.name if project is not None else "",
        credential_set=False
        if write_key
        else vault_of(request).exists(credential_record_id(connection.connection_id)),
        fields=fields,
        expires_at=link.expires_at,
        sign_in=sign_in,
        write_key=write_key,
        requester=requester_name(state_engine(request), link.principal),
    )


@router.post("/{link_id}/oauth/start", operation_id="startConnectSignIn")
async def connect_sign_in(
    link_id: LinkId, body: ConnectSignInStart, request: Request, response: Response
) -> OAuthStartResult:
    """P17.08: save the OAuth client when given and start the provider sign-in for an ``oauth`` link; the
    link stays open until the callback finishes the sign-in."""
    response.headers.update(CONNECT_HEADERS)
    link, connection, _ = _open(request, link_id, (user_oauth.OAUTH_PURPOSE,))
    connector = oauth_connector(request, connection.source)
    spec = source_connectors(request)[connection.source].spec
    engine = state_engine(request)
    redirect = check_redirect_uri(body.redirect_uri, public_url(engine))
    vault = vault_of(request)
    if body.values:
        if spec.auth.sign_in_field in body.values:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"{spec.auth.sign_in_field} is filled by the sign-in"
            )
        values = validate_credential(spec, body.values)  # a 422 names fields, keeps the link
        try:
            replace_credential(engine, vault, connection.connection_id, values)
        except ProjectNotFoundError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE) from None
        except DemoConnectionError as exc:  # P22.06
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    credential = load_credential(vault, connection.connection_id)
    if credential is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "enter the OAuth client ID and secret first"
        )
    try:
        url = user_oauth.start(
            engine,
            vault,
            connector,
            connection.connection_id,
            credential,
            redirect,
            now=panel_now(request),
            agent_link=link,
        )
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, REDACTOR.redact(str(exc))) from None
    return OAuthStartResult(authorization_url=url)


@router.post("/{link_id}", operation_id="submitConnectForm")
async def connect_submit(
    link_id: LinkId, body: ConnectSubmit, request: Request, response: Response
) -> ConnectOutcome:
    """Save the typed key once and test it; the link is used up and its outcome kept for the agent."""
    response.headers.update(CONNECT_HEADERS)
    link, connection, _ = _open(request, link_id)
    if link.payload_digest == WRITE_KEY_MARK:
        return await _submit_write_key(request, link_id, connection, body)
    if connection.source == GITHUB_SOURCE:
        return await _submit_github(request, link_id, connection, body)
    spec = connector_specs(request).get(connection.source)
    if spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {connection.source} has not shipped"
        )
    values = validate_credential(spec, body.values)  # a 422 names fields, never values, and keeps the link
    engine = state_engine(request)
    links = HumanLinkStore(engine)
    if links.consume(link_id, purpose="credential", now=panel_now(request)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)  # used in between: single use
    vault = vault_of(request)
    try:
        replace_credential(engine, vault, connection.connection_id, values)
    except ProjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE) from None
    except DemoConnectionError as exc:  # P22.06
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    connector = source_connectors(request).get(connection.source)
    credential = load_credential(vault, connection.connection_id)  # registers each value with the redactor
    saved = next(
        c for c in ProjectStore(engine).snapshot().connections if c.connection_id == connection.connection_id
    )
    if connector is None or credential is None:
        reason = f"MIA cannot test {spec.display_name} in this build"
        links.record_outcome(link_id, "saved_test_failed", reason=reason)
        return ConnectOutcome(outcome="saved_test_failed", status=saved.status, reason=reason, fix_url=None)
    outcome = await run_connection_test(
        engine,
        connector,
        saved,
        credential,
        pulls_connectors=getattr(request.app.state, "pulls_connectors", False) is True,
        now=panel_now(request),
        recovery=getattr(request.app.state, "auth_recovery", None),
    )
    error = outcome.error
    if error is None:
        links.record_outcome(link_id, "saved_and_tested")
        return ConnectOutcome(outcome="saved_and_tested", status=outcome.status, reason=None, fix_url=None)
    reason = f"{error.kind}: {error.reason}"
    links.record_outcome(link_id, "saved_test_failed", reason=reason)
    return ConnectOutcome(
        outcome="saved_test_failed", status=outcome.status, reason=reason, fix_url=error.fix_url
    )


async def _submit_write_key(
    request: Request, link_id: str, connection: Connection, body: ConnectSubmit
) -> ConnectOutcome:
    """The write key (P17.10, D-13), like the panel's "Enable writes": tested before anything is saved, a
    refused key is a 422 with the readable reason and keeps the link; an accepted one uses the link up and
    is sealed as the write record only (``mia.manage.write_credentials``). The read credential stays."""
    try:
        refuse_demo_credential(state_engine(request), connection.connection_id)  # P22.06
    except DemoConnectionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    spec = connector_specs(request).get(connection.source)
    refusal = write_key_refusal(connection.source, spec)
    if refusal is not None or spec is None:
        raise HTTPException(status.HTTP_409_CONFLICT, refusal or connection.source)
    values = validate_credential(spec, body.values)  # a 422 names fields, never values, and keeps the link
    try:
        await check_write_credential(source_connectors(request).get(connection.source), spec, values)
    except WriteCredentialRefusedError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    links = HumanLinkStore(state_engine(request))
    if links.consume(link_id, purpose="credential", now=panel_now(request)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)  # used in between: single use
    store_write_credential(vault_of(request), connection.connection_id, values)
    links.record_outcome(link_id, "saved_and_tested")
    return ConnectOutcome(outcome="saved_and_tested", status=connection.status, reason=None, fix_url=None)


async def _submit_github(
    request: Request, link_id: str, connection: Connection, body: ConnectSubmit
) -> ConnectOutcome:
    """The PAT form (P17.04): tested on GitHub before anything is saved, like ``POST
    /api/github/connections``; a refused token is a 422 with the readable reason and keeps the link."""
    unknown = sorted(set(body.values) - {GITHUB_TOKEN_FIELD.name})
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown credential fields: {', '.join(unknown)}"
        )
    token = body.values.get(GITHUB_TOKEN_FIELD.name, "").strip()
    if not token or len(token) > MAX_GITHUB_TOKEN:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the token field is required")
    check = await tested_token(request, token)
    engine = state_engine(request)
    links = HumanLinkStore(engine)
    if links.consume(link_id, purpose="credential", now=panel_now(request)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)  # used in between: single use
    try:
        ProjectStore(engine).renew_connection(
            connection.connection_id, status="active", expires_at=check.expires_at
        )
    except ProjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE) from None
    seal_token(request, connection.connection_id, token)
    links.record_outcome(link_id, "saved_and_tested")
    return ConnectOutcome(outcome="saved_and_tested", status="active", reason=None, fix_url=None)
