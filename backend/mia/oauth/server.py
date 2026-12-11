# SPDX-License-Identifier: AGPL-3.0-only

"""The OAuth 2.1 authorization server routes and the MCP resource side (P10.01, S-03, S-09, ADR-0018).

Everything hangs on the ``server.public_url`` setting (``https://host[:port]``, S-09): the issuer is that URL
and the protected resource is ``<public URL>/mcp``. Without a public URL every OAuth route answers 404 and
only panel bearer tokens reach ``/mcp``.

- RFC 9728: ``GET /.well-known/oauth-protected-resource/mcp`` (resource, authorization server, scopes).
- RFC 8414: ``GET /.well-known/oauth-authorization-server`` with ``code_challenge_methods_supported``
  ``["S256"]`` and ``authorization_response_iss_parameter_supported`` (RFC 9207).
- ``401`` from ``/mcp`` carries ``WWW-Authenticate: Bearer resource_metadata="…"`` (``protect_mcp``), and so
  does a step-up ``403 insufficient_scope`` (P16.07).
- ``GET /oauth/authorize`` validates the request (known client, exact redirect URI, ``response_type=code``,
  PKCE ``S256``, scopes, RFC 8707 ``resource``) and shows the consent page; consent is the panel login: the
  ``POST`` needs the admin password (and the TOTP code when TOTP is on) and counts toward the login rate
  limit. The consent page offers an optional project selection (P17.23, U-09): every project by default,
  or only the chosen ones (repeated ``project`` fields with ``project_access=chosen``), which the grant
  keeps through every refresh. The redirect carries ``code``, ``state`` and ``iss`` (RFC 9207); errors after
  the client and its redirect URI are trusted go back to the client with ``iss`` too; anything earlier is
  shown, not redirected.
- ``POST /oauth/token``: ``authorization_code`` (PKCE verifier, redirect URI, client, resource) and
  ``refresh_token`` (rotation, replay revokes the grant). Public clients send only ``client_id``; a client
  with a secret authenticates with ``client_secret_basic`` or ``client_secret_post``.
- Client registration (P10.02, ``mia.oauth.registry``): CIMD (``client_id_metadata_document_supported``),
  panel pre-registration and, only while the ``oauth.dcr`` setting is on, ``POST /oauth/register`` (RFC 7591;
  ``registration_endpoint`` is published only then). The consent page names a CIMD client's host.
- ``OAuthTokenVerifier`` admits an OAuth access token only for the current resource URL (audience check), and
  passes every other token to the panel bearer verifier (P3.02).
"""

import base64
import binascii
import html
import json
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

import anyio.to_thread
from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from mcp.server.auth.provider import AccessToken, TokenVerifier
from sqlalchemy import Engine
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mia.oauth.cimd import METADATA_DOCUMENT
from mia.oauth.clients import ClientLookup, OAuthClient, no_clients, redirect_uri_allowed
from mia.oauth.registry import ClientRegistry, RegistrationError
from mia.oauth.store import ACCESS_PREFIX, SCOPES, GrantError, IssuedTokens, OAuthStore, parse_scopes
from mia.panel_api.security import PASSWORD_MAX, PanelAuth
from mia.state.settings import oauth_dcr_enabled, public_url

__all__ = [
    "AS_METADATA_PATH",
    "AUTHORIZE_PATH",
    "PRM_PATH",
    "REGISTER_PATH",
    "TOKEN_PATH",
    "OAuthTokenVerifier",
    "issuer",
    "protect_mcp",
    "resource_url",
    "router",
]

AS_METADATA_PATH: Final = "/.well-known/oauth-authorization-server"
PRM_PATH: Final = "/.well-known/oauth-protected-resource/mcp"
AUTHORIZE_PATH: Final = "/oauth/authorize"
TOKEN_PATH: Final = "/oauth/token"  # noqa: S105 - a path, not a secret
REGISTER_PATH: Final = "/oauth/register"
_REGISTER_BODY_MAX: Final = 16 * 1024
MCP_RESOURCE_PATH: Final = "/mcp"
_PARAM_MAX: Final = 2048
_NO_STORE: Final = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_PAGE_HEADERS: Final = {
    **_NO_STORE,
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}
_CORS: Final = {"Access-Control-Allow-Origin": "*"}
_AUTHORIZE_FIELDS: Final = (
    "response_type",
    "client_id",
    "redirect_uri",
    "state",
    "code_challenge",
    "code_challenge_method",
    "scope",
    "resource",
)

router = APIRouter(include_in_schema=False)


def issuer(engine: Engine | None) -> str | None:
    """The issuer identifier: the public URL (https only, S-09), or ``None`` (OAuth off)."""
    return public_url(engine) if engine is not None else None


def resource_url(base: str | None) -> str | None:
    return f"{base.rstrip('/')}{MCP_RESOURCE_PATH}" if base else None


def _engine(request: Request) -> Engine | None:
    engine = getattr(request.app.state, "state_engine", None)
    return engine if isinstance(engine, Engine) else None


def _issuer_or_404(request: Request) -> str | None:
    return issuer(_engine(request))


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not_found", "error_description": "OAuth needs the public HTTPS URL"}, 404)


# --- metadata -----------------------------------------------------------------------------------------------


def as_metadata(iss: str, dcr: bool = False) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "issuer": iss,
        "authorization_endpoint": iss + AUTHORIZE_PATH,
        "token_endpoint": iss + TOKEN_PATH,
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_basic", "client_secret_post"],
        "scopes_supported": list(SCOPES),
        "authorization_response_iss_parameter_supported": True,
        "client_id_metadata_document_supported": True,
    }
    if dcr:
        metadata["registration_endpoint"] = iss + REGISTER_PATH
    return metadata


def prm_metadata(iss: str) -> dict[str, Any]:
    return {
        "resource": resource_url(iss),
        "authorization_servers": [iss],
        "scopes_supported": list(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "MIA",
    }


SCOPE_LINES: Final = {
    "read": "read your data: browse tables and run queries",
    "sync": "request syncs and test connections; never changes anything at a source",
    "propose": "suggest ad changes (each waits for your approval in the panel) and request syncs",
    "memory": "Write project memory notes; changes to confirmed notes wait for your approval",
    "configure": "change MIA's setup: projects, apps, bindings and streams; never keys or tokens",
    "secrets": "send you MIA pages where you type a source key; it never sees the key",
    "admin": "manage agent tokens, OAuth clients, backups and retention",
}
"""One plain line per scope on the consent page (ADR-0045); a key for every scope in ``SCOPES``."""


@router.get(AS_METADATA_PATH)
async def authorization_server_metadata(request: Request) -> Response:
    iss = _issuer_or_404(request)
    if iss is None:
        return _not_found()
    engine = _engine(request)
    dcr = engine is not None and await anyio.to_thread.run_sync(oauth_dcr_enabled, engine)
    return JSONResponse(as_metadata(iss, dcr), headers=_CORS)


@router.get(PRM_PATH)
async def protected_resource_metadata(request: Request) -> Response:
    iss = _issuer_or_404(request)
    if iss is None:
        return _not_found()
    return JSONResponse(prm_metadata(iss), headers=_CORS)


@router.options(AS_METADATA_PATH)
@router.options(PRM_PATH)
@router.options(TOKEN_PATH)
@router.options(REGISTER_PATH)
async def preflight() -> Response:
    return Response(
        status_code=204,
        headers={
            **_CORS,
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version",
        },
    )


# --- authorization endpoint ---------------------------------------------------------------------------------


class _RefusedError(Exception):
    """A request refused before the client is trusted: shown, never redirected."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class _Validated:
    def __init__(
        self,
        client: OAuthClient,
        redirect_uri: str,
        state: str | None,
        challenge: str,
        scopes: tuple[str, ...],
        resource: str,
    ) -> None:
        self.client = client
        self.redirect_uri = redirect_uri
        self.state = state
        self.challenge = challenge
        self.scopes = scopes
        self.resource = resource


class _RedirectError(Exception):
    def __init__(self, redirect_uri: str, state: str | None, error: str, description: str) -> None:
        super().__init__(description)
        self.redirect_uri = redirect_uri
        self.state = state
        self.error = error
        self.description = description


def _lookup(request: Request) -> ClientLookup:
    lookup = getattr(request.app.state, "oauth_clients", None)
    return lookup if callable(lookup) else no_clients


def _redirect(redirect_uri: str, params: Mapping[str, str | None]) -> RedirectResponse:
    parts = urlsplit(redirect_uri)
    extra = urlencode({k: v for k, v in params.items() if v is not None})
    query = f"{parts.query}&{extra}" if parts.query else extra
    return RedirectResponse(urlunsplit(parts._replace(query=query)), status_code=303, headers=_NO_STORE)


async def _validate(request: Request, params: Mapping[str, str], iss: str) -> _Validated:
    if any(len(v) > _PARAM_MAX for v in params.values()):
        raise _RefusedError(400, "a request parameter is too long")
    client_id = params.get("client_id", "")
    client = await _lookup(request)(client_id) if client_id else None
    if client is None:
        raise _RefusedError(400, "unknown client")
    redirect_uri = params.get("redirect_uri") or (
        client.redirect_uris[0] if len(client.redirect_uris) == 1 else ""
    )
    if redirect_uri not in client.redirect_uris or not redirect_uri_allowed(redirect_uri):
        raise _RefusedError(400, "the redirect URI is not registered for this client")
    state = params.get("state") or None
    if params.get("response_type") != "code":
        raise _RedirectError(redirect_uri, state, "unsupported_response_type", "only response_type=code")
    challenge = params.get("code_challenge", "")
    if params.get("code_challenge_method") != "S256" or not 43 <= len(challenge) <= 128:
        raise _RedirectError(
            redirect_uri, state, "invalid_request", "PKCE with code_challenge_method=S256 is required"
        )
    try:
        scopes = parse_scopes(params.get("scope"))
    except GrantError as exc:
        raise _RedirectError(redirect_uri, state, exc.error, exc.description) from None
    expected = f"{iss.rstrip('/')}{MCP_RESOURCE_PATH}"
    resource = params.get("resource") or expected
    if resource.rstrip("/") != expected:
        raise _RedirectError(redirect_uri, state, "invalid_target", "unknown resource")
    return _Validated(client, redirect_uri, state, challenge, scopes, expected)


def _page(title: str, body: str, status: int = 200, headers: Mapping[str, str] | None = None) -> HTMLResponse:
    document = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem}"
        "label{display:block;margin:.8rem 0 .2rem}input{width:100%;padding:.4rem}"
        "button{margin:1rem .5rem 0 0;padding:.5rem 1rem}.error{color:#b00020}</style></head><body>"
        f"<h1>{html.escape(title)}</h1>{body}</body></html>"
    )
    return HTMLResponse(document, status_code=status, headers={**_PAGE_HEADERS, **(headers or {})})


def _project_choice(
    choices: list[tuple[str, str]],
    chosen: tuple[str, ...] | None,
    *,
    listed: bool = False,
    kept: tuple[str, ...] = (),
) -> str:
    """The optional project selection (P17.23): every project (default) or only the checked ones.

    The page is open to whoever holds a valid authorization request, so the project names and IDs are
    listed only once the panel password (and TOTP) was checked (``listed``, P17 review r1, U-09); before,
    the owner picks "only some projects" and chooses them after the password. A refused submit keeps the
    projects it sent (``kept``) as hidden fields, so the next password or code completes the consent in
    one step (P17 review R1-1); they are echoed as sent, never checked against the projects, so the
    refusal names nothing and tells nothing about which projects exist."""
    if not choices:
        return ""
    every = " checked" if chosen is None else ""
    only = "" if chosen is None else " checked"
    if not listed:
        held = kept if chosen is not None else ()
        keep = "".join(f'<input type="hidden" name="project" value="{html.escape(pid)}">' for pid in held)
        note = (
            f"<p>Your choice of {len(held)} project{'' if len(held) == 1 else 's'} is kept.</p>"
            if held
            else ""
        )
        return (
            "<fieldset><legend>Projects</legend>"
            f'<label><input type="radio" name="project_access" value="all"{every}> Every project (and the '
            "portfolio)</label>"
            f'<label><input type="radio" name="project_access" value="chosen"{only}> Only some projects '
            f"(you choose them after the password)</label>{keep}{note}</fieldset>"
        )
    picked = set(chosen or ())
    boxes = "".join(
        f'<label><input type="checkbox" name="project" value="{html.escape(pid)}"'
        f"{' checked' if pid in picked else ''}> {html.escape(name)} <small>({html.escape(pid)})</small>"
        "</label>"
        for pid, name in choices
    )
    return (
        "<fieldset><legend>Projects</legend>"
        f'<label><input type="radio" name="project_access" value="all"{every}> Every project (and the '
        "portfolio)</label>"
        f'<label><input type="radio" name="project_access" value="chosen"{only}> Only these projects:</label>'
        f"{boxes}</fieldset>"
    )


def _consent(
    params: Mapping[str, str],
    checked: _Validated,
    auth: PanelAuth,
    error: str | None = None,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
    *,
    choices: list[tuple[str, str]] | None = None,
    chosen: tuple[str, ...] | None = None,
    listed: bool = False,
    kept: tuple[str, ...] = (),
) -> HTMLResponse:
    hidden = "".join(
        f'<input type="hidden" name="{name}" value="{html.escape(params[name])}">'
        for name in _AUTHORIZE_FIELDS
        if params.get(name)
    )
    host = urlsplit(checked.redirect_uri).netloc
    origin = (
        f" (client metadata published by <strong>{html.escape(urlsplit(checked.client.client_id).netloc)}"
        "</strong>)"
        if checked.client.kind == METADATA_DOCUMENT
        else ""
    )
    scopes = "".join(
        f"<li><strong>{html.escape(scope)}</strong>: {html.escape(SCOPE_LINES[scope])}</li>"
        for scope in checked.scopes
    )
    totp = (
        '<label for="totp_code">Authenticator code</label>'
        '<input id="totp_code" name="totp_code" inputmode="numeric" autocomplete="one-time-code" '
        'maxlength="16">'
        if auth.totp_enabled()
        else ""
    )
    problem = f'<p class="error">{html.escape(error)}</p>' if error else ""
    body = (
        f"<p><strong>{html.escape(checked.client.name)}</strong>{origin} asks to use MIA with these "
        f"scopes:</p><ul>{scopes}</ul><p>After you allow it, you are sent back to "
        f"<strong>{html.escape(host)}</strong>.</p>"
        "<p>Enter the panel password to allow it.</p>"
        f'{problem}<form method="post" action="{AUTHORIZE_PATH}">{hidden}'
        f"{_project_choice(choices or [], chosen, listed=listed, kept=kept)}"
        '<label for="password">Panel password</label>'
        '<input id="password" name="password" type="password" autocomplete="current-password" '
        f'maxlength="{PASSWORD_MAX}">'
        f"{totp}"
        '<button type="submit" name="decision" value="allow">Allow</button>'
        '<button type="submit" name="decision" value="deny">Deny</button></form>'
    )
    return _page("Allow access to MIA", body, status, headers)


def _panel_auth(request: Request) -> PanelAuth | None:
    auth = getattr(request.app.state, "panel_auth", None)
    return auth if isinstance(auth, PanelAuth) else None


def _chosen_projects(
    params: Mapping[str, str], picked: list[str], choices: list[tuple[str, str]]
) -> tuple[str, ...] | None:
    """The projects the owner chose; ``None`` = every project. ``ValueError``: an empty or unknown choice."""
    if params.get("project_access", "all") != "chosen":
        return None
    chosen = tuple(sorted(set(picked)))
    if not chosen:
        raise ValueError("Choose at least one project, or allow every project.")
    if any(len(p) > _PARAM_MAX for p in chosen) or not set(chosen) <= {pid for pid, _ in choices}:
        raise ValueError("A chosen project does not exist; reload the page.")
    return chosen


async def _authorize(
    request: Request, params: Mapping[str, str], submit: bool, picked: list[str] | None = None
) -> Response:
    iss = _issuer_or_404(request)
    engine = _engine(request)
    auth = _panel_auth(request)
    if iss is None or engine is None or auth is None:
        return _not_found()
    try:
        checked = await _validate(request, params, iss)
    except _RefusedError as exc:
        return _page("Authorization refused", f'<p class="error">{html.escape(exc.message)}</p>', exc.status)
    except _RedirectError as exc:
        return _redirect(
            exc.redirect_uri,
            {"error": exc.error, "error_description": exc.description, "state": exc.state, "iss": iss},
        )
    if auth.setup_required():
        return _page("Authorization refused", '<p class="error">Finish the MIA setup first.</p>', 503)
    store = OAuthStore(engine)
    choices = await anyio.to_thread.run_sync(store.project_choices)
    if not submit:
        return _consent(params, checked, auth, choices=choices)
    origin = request.headers.get("origin")
    if (
        origin is not None
        and origin != iss
        and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
    ):
        return _page("Authorization refused", '<p class="error">cross-origin request refused</p>', 403)
    if params.get("decision") != "allow":
        return _redirect(
            checked.redirect_uri,
            {
                "error": "access_denied",
                "error_description": "the owner denied access",
                "state": checked.state,
                "iss": iss,
            },
        )
    wants_some = params.get("project_access", "all") == "chosen"
    unlisted = () if wants_some else None  # the radio stays as sent; no project is named before the password
    # a refusal keeps the projects the owner sent (hidden, unnamed): the next code completes the consent
    kept = tuple(sorted({p for p in picked or [] if len(p) <= _PARAM_MAX})) if wants_some else ()
    client_ip = request.client.host if request.client is not None else "unknown"
    wait = auth.limiter.retry_after(client_ip)
    if wait > 0:
        return _consent(
            params,
            checked,
            auth,
            "Too many failed attempts; try again later.",
            429,
            {"Retry-After": str(wait)},
            choices=choices,
            chosen=unlisted,
            kept=kept,
        )
    password = params.get("password", "")
    ok = len(password) <= PASSWORD_MAX and await anyio.to_thread.run_sync(auth.verify_password, password)
    if ok and auth.totp_enabled():
        ok = await anyio.to_thread.run_sync(auth.verify_totp, params.get("totp_code", ""))
    if not ok:
        auth.limiter.failure(client_ip)
        wrong = "Wrong password or code; a code works only once, so wait for the next one."
        if not auth.totp_enabled():
            wrong = "Wrong password."
        return _consent(params, checked, auth, wrong, 403, choices=choices, chosen=unlisted, kept=kept)
    auth.limiter.success(client_ip)
    try:
        chosen = _chosen_projects(params, picked or [], choices)
    except ValueError as exc:
        if wants_some and not picked:  # the owner asked for the list: shown now, after the password
            note = "Choose the projects, then enter the password again to allow."
            return _consent(params, checked, auth, note, 200, choices=choices, chosen=(), listed=True)
        return _consent(params, checked, auth, str(exc), 400, choices=choices, chosen=(), listed=True)
    try:
        code = await anyio.to_thread.run_sync(
            lambda: store.issue_code(
                client_id=checked.client.client_id,
                redirect_uri=checked.redirect_uri,
                code_challenge=checked.challenge,
                scopes=checked.scopes,
                resource=checked.resource,
                projects=chosen,
            )
        )
    except GrantError:  # a chosen project was deleted meanwhile
        fresh = await anyio.to_thread.run_sync(store.project_choices)
        return _consent(
            params,
            checked,
            auth,
            "A chosen project does not exist; choose again.",
            400,
            choices=fresh,
            chosen=(),
            listed=True,
        )
    return _redirect(checked.redirect_uri, {"code": code, "state": checked.state, "iss": iss})


def _single(items: list[tuple[str, str]]) -> dict[str, str] | None:
    """Request parameters; ``None`` when one is repeated (RFC 6749 §3.1: parameters must not repeat)."""
    out: dict[str, str] = {}
    for key, value in items:
        if key in out:
            return None
        out[key] = value
    return out


@router.get(AUTHORIZE_PATH)
async def authorize_get(request: Request) -> Response:
    params = _single(list(request.query_params.multi_items()))
    if params is None:
        return _page("Authorization refused", '<p class="error">a parameter is repeated</p>', 400)
    return await _authorize(request, params, submit=False)


@router.post(AUTHORIZE_PATH)
async def authorize_post(request: Request) -> Response:
    form = await request.form()
    items = [(k, v) for k, v in form.multi_items() if isinstance(v, str)]
    # ``project`` is the consent page's own multi-select (P17.23); every OAuth parameter must not repeat
    params = _single([(k, v) for k, v in items if k != "project"])
    if params is None:
        return _page("Authorization refused", '<p class="error">a parameter is repeated</p>', 400)
    picked = [v for k, v in items if k == "project"]
    return await _authorize(request, params, submit=True, picked=picked)


# --- token endpoint -----------------------------------------------------------------------------------------


def _token_error(
    error: str, description: str, status: int = 400, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status,
        headers={**_NO_STORE, **_CORS, **(headers or {})},
    )


def _basic(header: str | None) -> tuple[str, str] | None:
    if not header or not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    user, sep, secret = decoded.partition(":")
    return (unquote(user), unquote(secret)) if sep else None


async def _client_for_token(request: Request, params: Mapping[str, str]) -> OAuthClient | JSONResponse:
    basic = _basic(request.headers.get("authorization"))
    client_id = basic[0] if basic else params.get("client_id", "")
    if basic and params.get("client_id") not in (None, basic[0]):
        return _token_error("invalid_request", "client_id differs from the authenticated client")
    secret = basic[1] if basic else params.get("client_secret")
    client = await _lookup(request)(client_id) if client_id else None
    unauthorized = _token_error(
        "invalid_client",
        "client authentication failed",
        401,
        {"WWW-Authenticate": 'Basic realm="mia"'} if basic else None,
    )
    if client is None:
        return unauthorized
    if client.public:
        if secret:
            return unauthorized
    elif not client.secret_matches(secret):
        return unauthorized
    return client


def _tokens(issued: IssuedTokens) -> JSONResponse:
    return JSONResponse(
        {
            "access_token": issued.access_token,
            "token_type": "Bearer",
            "expires_in": issued.expires_in,
            "refresh_token": issued.refresh_token,
            "scope": " ".join(issued.scopes),
        },
        headers={**_NO_STORE, **_CORS},
    )


@router.post(TOKEN_PATH)
async def token(request: Request) -> Response:
    iss = _issuer_or_404(request)
    engine = _engine(request)
    if iss is None or engine is None:
        return _not_found()
    if not request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        return _token_error("invalid_request", "the body must be application/x-www-form-urlencoded")
    form = await request.form()
    params = _single([(k, v) for k, v in form.multi_items() if isinstance(v, str)])
    if params is None:
        return _token_error("invalid_request", "a parameter is repeated")
    if any(len(v) > _PARAM_MAX for v in params.values()):
        return _token_error("invalid_request", "a parameter is too long")
    client = await _client_for_token(request, params)
    if isinstance(client, JSONResponse):
        return client
    expected = resource_url(iss)
    resource = params.get("resource")
    if resource is not None and resource.rstrip("/") != expected:
        return _token_error("invalid_target", "unknown resource")
    resource = expected if resource is not None else None
    store = OAuthStore(engine)
    grant_type = params.get("grant_type")
    try:
        if grant_type == "authorization_code":
            code = params.get("code")
            if not code:
                return _token_error("invalid_request", "code is required")
            issued = await anyio.to_thread.run_sync(
                lambda: store.exchange_code(
                    code=code,
                    client_id=client.client_id,
                    redirect_uri=params.get("redirect_uri"),
                    code_verifier=params.get("code_verifier"),
                    resource=resource,
                )
            )
        elif grant_type == "refresh_token":
            refresh_token = params.get("refresh_token")
            if not refresh_token:
                return _token_error("invalid_request", "refresh_token is required")
            issued = await anyio.to_thread.run_sync(
                lambda: store.refresh(
                    refresh_token=refresh_token,
                    client_id=client.client_id,
                    scope=params.get("scope"),
                    resource=resource,
                )
            )
        else:
            return _token_error("unsupported_grant_type", "authorization_code or refresh_token")
    except GrantError as exc:
        return _token_error(exc.error, exc.description)
    return _tokens(issued)


# --- dynamic client registration (RFC 7591, opt-in) ---------------------------------------------------------


def _registration_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description}, status, headers={**_NO_STORE, **_CORS}
    )


_AUTH_METHODS: Final = ("none", "client_secret_basic", "client_secret_post")


@router.post(REGISTER_PATH)
async def register(request: Request) -> Response:
    """RFC 7591 registration: only while ``oauth.dcr`` is on (404 otherwise, like OAuth without a URL)."""
    iss = _issuer_or_404(request)
    engine = _engine(request)
    if iss is None or engine is None or not await anyio.to_thread.run_sync(oauth_dcr_enabled, engine):
        return _not_found()
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        return _registration_error("invalid_client_metadata", "the body must be application/json")
    body = await request.body()
    if len(body) > _REGISTER_BODY_MAX:
        return _registration_error("invalid_client_metadata", "the registration request is too large")
    try:
        metadata = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _registration_error("invalid_client_metadata", "the body is not JSON")
    if not isinstance(metadata, dict):
        return _registration_error("invalid_client_metadata", "the body is not a JSON object")
    method = metadata.get("token_endpoint_auth_method", "client_secret_basic")
    if method not in _AUTH_METHODS:
        return _registration_error(
            "invalid_client_metadata", f"token_endpoint_auth_method must be one of {', '.join(_AUTH_METHODS)}"
        )
    grant_types = metadata.get("grant_types", ["authorization_code"])
    if not isinstance(grant_types, list) or not set(grant_types) <= {"authorization_code", "refresh_token"}:
        return _registration_error(
            "invalid_client_metadata", "grant_types: authorization_code, refresh_token"
        )
    response_types = metadata.get("response_types", ["code"])
    if not isinstance(response_types, list) or not set(response_types) <= {"code"}:
        return _registration_error("invalid_client_metadata", "response_types: code")
    scope = metadata.get("scope")
    if scope is not None:
        try:
            if not isinstance(scope, str):
                raise GrantError("invalid_scope", "scope must be a string")
            parse_scopes(scope)
        except GrantError:
            return _registration_error("invalid_client_metadata", "scope: " + ", ".join(SCOPES))
    try:
        client, secret = await anyio.to_thread.run_sync(
            lambda: ClientRegistry(engine).register(
                name=metadata.get("client_name", "Dynamically registered client"),
                redirect_uris=metadata.get("redirect_uris"),
                confidential=method != "none",
                kind="dynamic",
            )
        )
    except RegistrationError as exc:
        return _registration_error(exc.error, exc.description)
    answer: dict[str, Any] = {
        "client_id": client.client_id,
        "client_id_issued_at": int(datetime.fromisoformat(client.created_at).timestamp()),
        "client_name": client.name,
        "redirect_uris": list(client.redirect_uris),
        "token_endpoint_auth_method": method,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    if secret is not None:
        answer["client_secret"] = secret
        answer["client_secret_expires_at"] = 0
    return JSONResponse(answer, 201, headers={**_NO_STORE, **_CORS})


# --- resource server side -----------------------------------------------------------------------------------


class OAuthTokenVerifier:
    """MCP ``TokenVerifier``: OAuth access tokens for the current resource, else the panel bearer verifier."""

    def __init__(self, bearer: TokenVerifier, engine: Callable[[], Engine | None]) -> None:
        self._bearer = bearer
        self._engine = engine

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith(ACCESS_PREFIX):
            return await self._bearer.verify_token(token)
        engine = self._engine()
        if engine is None:
            return None
        resource = resource_url(issuer(engine))
        verified = await anyio.to_thread.run_sync(OAuthStore(engine).verify, token, resource)
        if verified is not None:
            return verified
        # A panel token is ``mia_`` + 43 random characters, so about 1 in 262,144 also starts with
        # ``mia_at_``; the panel verifier checks its own hash table, so the fallback widens nothing.
        return await self._bearer.verify_token(token)


class protect_mcp:  # noqa: N801 - used like a function: protect_mcp(app, engine)
    """Wrap the MCP app: every ``401`` names the RFC 9728 metadata in ``WWW-Authenticate`` when OAuth is on.

    A class, not a function: Starlette treats a plain function endpoint as a request handler."""

    def __init__(self, app: ASGIApp, engine: Callable[[], Engine | None]) -> None:
        self._app = app
        self._engine = engine

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        current = self._engine() if scope["type"] == "http" else None
        iss = issuer(current) if current is not None else None
        if iss is None:
            await self._app(scope, receive, send)
            return
        presented = any(k.lower() == b"authorization" for k, _ in scope.get("headers", []))
        challenge = (
            ['error="invalid_token"', 'error_description="the access token is missing, invalid or expired"']
            if presented
            else []
        )
        challenge.append(f'resource_metadata="{iss}{PRM_PATH}"')
        value = ("Bearer " + ", ".join(challenge)).encode("ascii")

        metadata = f', resource_metadata="{iss}{PRM_PATH}"'.encode("ascii")

        async def send_with_challenge(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] == 401:
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"www-authenticate"]
                headers.append((b"www-authenticate", value))
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.start" and message["status"] == 403:
                # a step-up answer (P16.07, ``mia.mcp.server.ScopeStepUp``) also names the metadata
                step_up = (b"www-authenticate", b"insufficient_scope")
                headers = [
                    (k, v + metadata if k.lower() == step_up[0] and step_up[1] in v else v)
                    for k, v in message.get("headers", [])
                ]
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, send_with_challenge)
