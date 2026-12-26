# SPDX-License-Identifier: AGPL-3.0-only

"""Panel auth endpoints and the session guard of every other panel endpoint (P2.02, S-06).

Public: ``GET /api/auth/status``, ``POST /api/auth/setup`` (first launch only), ``POST /api/auth/login``.
``POST /api/auth/setup`` is not first-come (P16.15, ADR-0045 M33 option 2): it needs a one-time code, the
token ``mia setup-token`` printed on the server or the ID of a live ``admin_setup`` link; without one, or
with a wrong one, it is a 403 that counts toward the login rate limit. No loopback exception: ``_client``
reads only the socket peer, so a reverse proxy on the same host would look like loopback.
Everything else under ``/api`` except ``GET /api/system`` depends on ``require_session``: a live server-side
session from the ``mia_session`` cookie, and on a state-changing method also a same-origin request carrying
the session's CSRF token in ``X-CSRF-Token``. The cookie is ``HttpOnly``, ``SameSite=Strict``, ``Path=/``
and ``Secure`` on HTTPS (the request is HTTPS or arrives at the configured public URL, S-09).
"""

import hmac
from datetime import UTC, datetime
from typing import Annotated, Final
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.panel_api.security import (
    CSRF_HEADER,
    PASSWORD_MAX,
    SESSION_COOKIE,
    SESSION_LIFETIME,
    AuthError,
    PanelAuth,
    PanelSession,
    csrf_token,
)
from mia.state.human_links import HumanLinkStore
from mia.state.settings import public_url

__all__ = [
    "PUBLIC_ROUTES",
    "SETUP_CODE_REFUSED",
    "admin_setup_link_live",
    "reauthenticate",
    "require_session",
    "router",
    "session_router",
]

_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
_BAD_LOGIN: Final = "wrong password or code"
SETUP_CODE_REFUSED: Final = (
    "enter the setup code: run `mia setup-token` on the MIA server and type the code it prints"
)
# The only panel routes reachable without a session (tests/gates/test_panel_security.py keeps this honest).
PUBLIC_ROUTES: Final = frozenset(
    {
        ("GET", "/api/system"),
        ("GET", "/api/auth/status"),
        ("POST", "/api/auth/setup"),
        ("POST", "/api/auth/login"),
        # P16.11 (ADR-0043): the shell of the single-use credential page; its form and submit need a session
        ("GET", "/connect/{link_id}"),
        # P16.22: the shell of the single-use confirm page; its request and submit need a session
        ("GET", "/confirm/{link_id}"),
        # P17.21: the shell of the single-use token reveal page; its request and the reveal need a session
        ("GET", "/reveal/{link_id}"),
        # P17.27: the shell of the single-use action review page; its action and the decision need a session
        ("GET", "/review/{link_id}"),
        # P16.15: the single-use admin setup page, authenticated by its link and the live setup token until
        # the admin password exists; TOTP and the key backup then go on under the session it starts
        ("GET", "/admin-setup/{link_id}"),
        ("GET", "/api/admin-setup/{link_id}"),
        ("POST", "/api/admin-setup/{link_id}"),
    }
)


# --- request and response bodies ------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthStatus(_Body):
    """What the panel needs to route: setup, login or the app; the CSRF token of the current session."""

    setup_required: bool
    authenticated: bool
    totp_enabled: bool
    csrf_token: str | None


class PasswordSetup(_Body):
    password: str = Field(max_length=PASSWORD_MAX)
    code: str | None = Field(default=None, max_length=128)
    """The one-time code: the token ``mia setup-token`` printed, or a live admin setup link's ID (P16.15)."""


class LoginRequest(_Body):
    password: str = Field(max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)


class PasswordConfirm(_Body):
    password: str = Field(max_length=PASSWORD_MAX)


class PasswordChange(_Body):
    current_password: str = Field(max_length=PASSWORD_MAX)
    new_password: str = Field(max_length=PASSWORD_MAX)


class TotpCode(_Body):
    code: str = Field(max_length=16)


class TotpDisable(_Body):
    password: str = Field(max_length=PASSWORD_MAX)
    code: str = Field(max_length=16)


class TotpEnrollmentInfo(_Body):
    """Shown once while enabling TOTP: the secret for the authenticator app and its ``otpauth://`` URI."""

    secret: str
    otpauth_uri: str


class SessionInfo(_Body):
    session_id: str
    created_at: str
    last_seen_at: str
    expires_at: str
    user_agent: str | None
    current: bool


# --- helpers ---------------------------------------------------------------------------------------------


def _auth(request: Request) -> PanelAuth:
    auth = getattr(request.app.state, "panel_auth", None)
    if not isinstance(auth, PanelAuth):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return auth


def _client(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def _same_origin(request: Request) -> bool:
    """Refuse a browser's cross-site request: ``Sec-Fetch-Site`` and ``Origin`` must agree with ``Host``."""
    if request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    host = request.headers.get("host", "")
    return origin != "null" and urlsplit(origin).netloc.lower() == host.lower()


def _require_same_origin(request: Request) -> None:
    if not _same_origin(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "cross-origin request refused")


def _secure(request: Request, auth: PanelAuth) -> bool:
    if request.url.scheme == "https":
        return True
    configured = public_url(auth.engine)
    return (
        configured is not None
        and urlsplit(configured).netloc.lower() == request.headers.get("host", "").lower()
    )


def _set_session_cookie(request: Request, response: Response, auth: PanelAuth, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        path="/",
        httponly=True,
        secure=_secure(request, auth),
        samesite="strict",
    )


def _clear_session_cookie(request: Request, response: Response, auth: PanelAuth) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, secure=_secure(request, auth), samesite="strict"
    )


def _check_rate_limit(auth: PanelAuth, client: str) -> None:
    wait = auth.limiter.retry_after(client)
    if wait > 0:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "too many failed attempts", headers={"Retry-After": str(wait)}
        )


def _confirm_password(request: Request, auth: PanelAuth, password: str) -> None:
    """Re-authentication for sensitive changes; counts toward the login rate limit."""
    client = _client(request)
    _check_rate_limit(auth, client)
    if not auth.verify_password(password):
        auth.limiter.failure(client)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong password")


def reauthenticate(
    request: Request, password: str | None, code: str | None, *, both_factors: bool = False
) -> None:
    """Re-authentication for a high-risk step (P9.04): the password, or a current TOTP code when TOTP is on.

    With ``both_factors`` (P24.51, ADR-0044 decision (d): an ad approval in the panel or on a review link and
    an irreversible job on /confirm) and TOTP on, the password AND a current code are required; with TOTP off,
    the password. Every attempt counts toward the login rate limit; a wrong or missing value is a 403."""
    auth = _auth(request)
    client = _client(request)
    _check_rate_limit(auth, client)
    if both_factors:
        totp = auth.totp_enabled()
        if not password or (totp and not code):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "this action needs re-authentication: enter your password and your authenticator code"
                if totp
                else "this action needs re-authentication: enter your password",
            )
        if not auth.verify_password(password):
            auth.limiter.failure(client)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong password")
        if totp and not auth.verify_totp(code or ""):
            auth.limiter.failure(client)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong code")
        return
    if password:
        if not auth.verify_password(password):
            auth.limiter.failure(client)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong password")
        return
    if code:
        if not auth.totp_enabled():
            raise HTTPException(status.HTTP_403_FORBIDDEN, "TOTP is not enabled; confirm with the password")
        if not auth.verify_totp(code):
            auth.limiter.failure(client)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong code")
        return
    raise HTTPException(
        status.HTTP_403_FORBIDDEN, "this action needs re-authentication: enter the password or a TOTP code"
    )


def _panel_now(request: Request) -> datetime:
    """The panel's clock (``app.state.clock`` in tests), as ``mia.panel_api.connections.panel_now``."""
    clock = getattr(request.app.state, "clock", None)
    return clock() if callable(clock) else datetime.now(UTC)


def admin_setup_link_live(engine: Engine, link_id: str, now: datetime) -> bool:
    """A live ``admin_setup`` link whose setup-principal token is still live (P16.15): the ``mia setup-token``
    token or a helper setup token (P21.03)."""
    from mia.mcp.tokens import live_setup_principal  # the panel reads the token's state, never the token

    link = HumanLinkStore(engine).live(link_id, purpose="admin_setup", now=now)
    if link is None or link.payload_digest is None:
        return False
    return live_setup_principal(engine, link.payload_digest)


def _setup_code(auth: PanelAuth, code: str | None, now: datetime) -> str | None:
    """``token`` for a live setup-principal token (the ``mia setup-token`` token or a helper setup token of
    P21.03), ``link`` for a live admin setup link, else ``None``."""
    from mia.mcp.tokens import SETUP_TOKEN_PREFIX, TOKEN_PREFIX, SetupTokenStore, TokenStore

    if not code:
        return None
    if code.startswith(SETUP_TOKEN_PREFIX):
        return "token" if SetupTokenStore(auth.engine).verify(code) is not None else None
    if code.startswith(TOKEN_PREFIX):
        helper = TokenStore(auth.engine).verify(code)
        return "token" if helper is not None and helper.bootstrap else None
    return "link" if admin_setup_link_live(auth.engine, code, now) else None


def require_session(request: Request) -> PanelSession:
    """The guard of every non-public panel endpoint: a live session, plus CSRF on state-changing methods."""
    auth = _auth(request)
    token = request.cookies.get(SESSION_COOKIE)
    session = auth.authenticate(token)
    if session is None or token is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "login required")
    if request.method not in _SAFE_METHODS:
        _require_same_origin(request)
        presented = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(presented.encode(), csrf_token(token).encode()):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or wrong CSRF token")
    return session


Session = Annotated[PanelSession, Depends(require_session)]

# --- public routes ---------------------------------------------------------------------------------------

router = APIRouter(prefix="/auth", tags=["auth"])


def _status(auth: PanelAuth, token: str | None) -> AuthStatus:
    session = auth.authenticate(token)
    return AuthStatus(
        setup_required=auth.setup_required(),
        authenticated=session is not None,
        totp_enabled=auth.totp_enabled(),
        csrf_token=csrf_token(token) if session is not None and token is not None else None,
    )


@router.get("/status", operation_id="getAuthStatus")
async def auth_status(request: Request) -> AuthStatus:
    """Whether the admin password is set, whether this browser has a session, and its CSRF token."""
    return _status(_auth(request), request.cookies.get(SESSION_COOKIE))


@router.post("/setup", operation_id="setupAdmin", status_code=status.HTTP_201_CREATED)
async def setup(body: PasswordSetup, request: Request, response: Response) -> AuthStatus:
    """First launch: set the admin password and log in. Refused (409) once a password exists.

    Needs the one-time ``code`` (P16.15): the token ``mia setup-token`` printed, or a live admin setup link's
    ID; a missing or wrong code is a 403 (rate-limited like a login)."""
    _require_same_origin(request)
    auth = _auth(request)
    if not auth.setup_required():
        raise HTTPException(status.HTTP_409_CONFLICT, "the admin password is already set")
    client = _client(request)
    _check_rate_limit(auth, client)
    now = _panel_now(request)
    kind = await anyio.to_thread.run_sync(_setup_code, auth, body.code, now)
    if kind is None:
        auth.limiter.failure(client)
        raise HTTPException(status.HTTP_403_FORBIDDEN, SETUP_CODE_REFUSED)
    try:
        auth.set_initial_password(body.password)
    except AuthError as exc:
        if not auth.setup_required():
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    auth.limiter.success(client)
    if kind == "link" and body.code is not None:
        HumanLinkStore(auth.engine).consume(body.code, purpose="admin_setup", now=now)
    token, _ = auth.create_session(request.headers.get("user-agent"))
    _set_session_cookie(request, response, auth, token)
    return _status(auth, token)


@router.post("/login", operation_id="login")
async def login(body: LoginRequest, request: Request, response: Response) -> AuthStatus:
    """Password (and TOTP code when enabled) -> a new session cookie. Rate-limited per client (429)."""
    _require_same_origin(request)
    auth = _auth(request)
    client = _client(request)
    _check_rate_limit(auth, client)
    if auth.setup_required():
        raise HTTPException(status.HTTP_409_CONFLICT, "set the admin password first")
    credential = auth.check_password(body.password)
    accepted = credential is not None
    if accepted and auth.totp_enabled():
        accepted = body.totp_code is not None and auth.verify_totp(body.totp_code)
    if not accepted:
        auth.limiter.failure(client)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _BAD_LOGIN)
    try:
        # Bound to the password version checked above: a reset or change in between refuses the session.
        token, _ = auth.create_session(request.headers.get("user-agent"), credential)
    except AuthError:
        auth.limiter.failure(client)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _BAD_LOGIN) from None
    auth.limiter.success(client)
    _set_session_cookie(request, response, auth, token)
    return _status(auth, token)


# --- session routes --------------------------------------------------------------------------------------

session_router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(require_session)])


@session_router.post("/logout", operation_id="logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(session: Session, request: Request, response: Response) -> None:
    """End this session on the server and clear the cookie."""
    auth = _auth(request)
    auth.revoke(session.session_id)
    _clear_session_cookie(request, response, auth)


@session_router.get("/sessions", operation_id="listSessions")
async def list_sessions(session: Session, request: Request) -> list[SessionInfo]:
    """Live sessions, newest first; ``current`` marks this browser's."""
    return [
        SessionInfo(
            session_id=s.session_id,
            created_at=s.created_at,
            last_seen_at=s.last_seen_at,
            expires_at=s.expires_at,
            user_agent=s.user_agent,
            current=s.session_id == session.session_id,
        )
        for s in _auth(request).sessions()
    ]


@session_router.delete(
    "/sessions/{session_id}", operation_id="revokeSession", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_session(session_id: str, session: Session, request: Request, response: Response) -> None:
    """Revoke one session; revoking the current one also clears its cookie."""
    auth = _auth(request)
    if not auth.revoke(session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such live session")
    if session_id == session.session_id:
        _clear_session_cookie(request, response, auth)


@session_router.post("/password", operation_id="changePassword")
async def change_password(
    body: PasswordChange, session: Session, request: Request, response: Response
) -> AuthStatus:
    """Change the password; every session is revoked and this browser gets a fresh one."""
    auth = _auth(request)
    _confirm_password(request, auth, body.current_password)
    try:
        credential = auth.change_password(body.new_password)
        token, _ = auth.create_session(request.headers.get("user-agent"), credential)
    except AuthError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    _set_session_cookie(request, response, auth, token)
    return _status(auth, token)


@session_router.post("/totp/setup", operation_id="beginTotp")
async def begin_totp(body: PasswordConfirm, session: Session, request: Request) -> TotpEnrollmentInfo:
    """Start enabling TOTP (password required); the secret is shown here once."""
    auth = _auth(request)
    _confirm_password(request, auth, body.password)
    if auth.totp_enabled():
        raise HTTPException(status.HTTP_409_CONFLICT, "TOTP is already enabled")
    enrollment = auth.begin_totp()
    return TotpEnrollmentInfo(secret=enrollment.secret, otpauth_uri=enrollment.otpauth_uri)


@session_router.post("/totp/enable", operation_id="enableTotp", status_code=status.HTTP_204_NO_CONTENT)
async def enable_totp(body: TotpCode, session: Session, request: Request) -> None:
    """Confirm the pending secret with a current code; from now on login asks for a code."""
    auth = _auth(request)
    if auth.totp_enabled():
        raise HTTPException(status.HTTP_409_CONFLICT, "TOTP is already enabled")
    try:
        auth.enable_totp(body.code)
    except AuthError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@session_router.post("/totp/disable", operation_id="disableTotp", status_code=status.HTTP_204_NO_CONTENT)
async def disable_totp(body: TotpDisable, session: Session, request: Request) -> None:
    """Turn TOTP off; needs the password and a current code."""
    auth = _auth(request)
    _confirm_password(request, auth, body.password)
    if not auth.totp_enabled():
        raise HTTPException(status.HTTP_409_CONFLICT, "TOTP is not enabled")
    if not auth.verify_totp(body.code):
        auth.limiter.failure(_client(request))
        raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong code")
    auth.disable_totp()
