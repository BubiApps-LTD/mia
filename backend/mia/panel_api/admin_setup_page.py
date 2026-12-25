# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use admin setup page an agent sends the human to (P16.15, ADR-0045 M33 option 2).

MCP ``setup_admin_link`` (only the setup token of ``mia setup-token`` may call it) makes an
``admin_setup`` link (60 minutes, ``mia.state.human_links``) bound to the principal ``setup`` and to the hash
of the live setup token, and asks the human to open ``/admin-setup/<link>``. The password, the TOTP secret
and the encryption key stay between the human's browser and MIA and never pass through the agent or the LLM
(U-08/S-01).

This is the only page authenticated by its link and a live setup-principal token instead of the panel session,
and only until the admin password exists:

- ``GET /admin-setup/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``): the panel SPA's
  ``index.html`` (a plain notice when the panel is not built). It carries nothing of the link.
- ``GET /api/admin-setup/{link_id}``: public. The link's state for the page: open while the link is unused
  and unexpired, the setup token that made it is still the live one (not expired, not replaced, setup not
  complete) and no admin password exists. It is checked, not used up. P24.95: once the page has set the
  password, the browser it signed in keeps the page (a reload, a second tab) until the setup wizard is
  complete: the used link answers ``password_set: true`` to a request with a live panel session, so the page
  goes on with the steps the session may run anyway. The link alone, without the session, stays a 404.
- ``POST /api/admin-setup/{link_id}``: public, same-origin. Sets the admin password
  (``PanelAuth.set_initial_password``: a refused password is a 422 that keeps the link), then uses the link up
  by a compare-and-set and signs the browser in (the session cookie, as ``POST /api/auth/setup``).

From then on the page goes on under that session with the panel's own routes: TOTP enrolment
(``/api/auth/totp/setup`` and ``/enable``) and the encryption key download and confirm
(``/api/setup/master-key`` and ``/confirm``), so ADR-0034 contract B holds unchanged (the first serve needs no
re-authentication, a later one does). The link alone never opens anything after the password exists. The
agent's retry learns only the outcome (``mia.mcp.setup_tools``): ``done`` once the password is set and the
key backup confirmed.

The link ID is registered with the log redactor when ``setup_admin_link`` makes it and again whenever a
route here sees it live, before the access log line holding the path is written, so no log line holds it
(S-01). Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``. An unknown,
used, expired or orphaned link is one 404, so the page never says which.
"""

from typing import Annotated, Final

import anyio.to_thread
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response as StarletteResponse

from mia.panel_api.auth import (
    AuthStatus,
    _auth,
    _require_same_origin,
    _set_session_cookie,
    _status,
    admin_setup_link_live,
)
from mia.panel_api.connect_page import CONNECT_HEADERS, connect_shell
from mia.panel_api.connections import panel_now, state_engine
from mia.panel_api.security import PASSWORD_MAX, SESSION_COOKIE, AuthError
from mia.state.human_links import HumanLinkStore
from mia.state.setup import setup_completed
from mia.vault import REDACTOR

__all__ = ["ADMIN_SETUP_HEADERS", "router", "shell_router"]

ADMIN_SETUP_HEADERS: Final = CONNECT_HEADERS
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
PURPOSE: Final = "admin_setup"

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AdminSetupForm(_Body):
    """What the page needs before the password exists: nothing of the link, nothing secret."""

    password_set: bool
    """False while the link opens the password step; true only for the signed-in browser that used the link,
    which keeps the page until the setup wizard is complete (P24.95)."""
    expires_at: str
    """When the link stops working, UTC (for a used link: when it would have)."""


class AdminPassword(_Body):
    password: str = Field(max_length=PASSWORD_MAX)


shell_router = APIRouter(tags=["admin-setup"])


@shell_router.get("/admin-setup/{link_id}", operation_id="adminSetupPageShell", response_model=None)
async def admin_setup_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which asks the API whether the link still opens."""
    await anyio.to_thread.run_sync(_unlogged, request, link_id)
    await anyio.to_thread.run_sync(_kept, request, link_id)  # a reload of a kept page (P24.95): unlogged too
    return await connect_shell(link_id, request)


def _unlogged(request: Request, link_id: str) -> None:
    """Teach the log redactor a live link before the access log line holding its path is written (S-01).

    The link alone claims the first admin account until the password exists, so no log line may hold it.
    ``setup_admin_link`` registers it when it makes it; this covers a restart in between. An unknown, used or
    expired link is not registered, so a public caller cannot grow the redactor."""
    live = HumanLinkStore(state_engine(request)).live(link_id, purpose=PURPOSE, now=panel_now(request))
    if live is not None:
        REDACTOR.register(link_id)


router = APIRouter(prefix="/admin-setup", tags=["admin-setup"])


def _open(request: Request, link_id: str) -> str:
    """The link's expiry while it opens the page; a 404 otherwise."""
    _unlogged(request, link_id)
    engine = state_engine(request)
    now = panel_now(request)
    auth = _auth(request)
    if not auth.setup_required() or not admin_setup_link_live(engine, link_id, now):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    link = HumanLinkStore(engine).live(link_id, purpose=PURPOSE, now=now)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    return link.expires_at


def _kept(request: Request, link_id: str) -> str | None:
    """The used link's expiry while the signed-in session keeps its page (P24.95), else ``None``.

    Kept while the admin password exists, the request carries a live panel session, the setup wizard is not
    complete and the link is a used ``admin_setup`` link. A session reaches every step left on the page
    through the panel's own routes anyway; the link adds only where to go on."""
    auth = _auth(request)
    engine = state_engine(request)
    if auth.setup_required() or auth.authenticate(request.cookies.get(SESSION_COOKIE)) is None:
        return None
    if setup_completed(engine):
        return None
    found = HumanLinkStore(engine).state(link_id, now=panel_now(request))
    if found is None or found.link.purpose != PURPOSE or not found.used:
        return None
    REDACTOR.register(link_id)  # spent, but still kept out of every log line (S-01); only a session gets here
    return found.link.expires_at


def _form(request: Request, link_id: str) -> AdminSetupForm:
    kept = _kept(request, link_id)
    if kept is not None:
        return AdminSetupForm(password_set=True, expires_at=kept)
    return AdminSetupForm(password_set=False, expires_at=_open(request, link_id))


@router.get("/{link_id}", operation_id="getAdminSetupForm")
async def admin_setup_form(link_id: LinkId, request: Request, response: Response) -> AdminSetupForm:
    """Whether the link still opens the page, or the signed-in session keeps it (P24.95); never used up."""
    response.headers.update(ADMIN_SETUP_HEADERS)
    return await anyio.to_thread.run_sync(_form, request, link_id)


@router.post("/{link_id}", operation_id="submitAdminSetupPassword", status_code=status.HTTP_201_CREATED)
async def admin_setup_password(
    link_id: LinkId, body: AdminPassword, request: Request, response: Response
) -> AuthStatus:
    """Set the admin password once and sign the browser in; the link is used up."""
    response.headers.update(ADMIN_SETUP_HEADERS)
    _require_same_origin(request)
    await anyio.to_thread.run_sync(_open, request, link_id)
    auth = _auth(request)
    try:
        await anyio.to_thread.run_sync(auth.set_initial_password, body.password)
    except AuthError as exc:
        if not auth.setup_required():  # set in between, by another request: this link opens nothing now
            raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE) from None
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    # the password is set by this request (set_initial_password is a first-insert-wins); the link is spent
    HumanLinkStore(state_engine(request)).consume(link_id, purpose=PURPOSE, now=panel_now(request))
    token, _ = auth.create_session(request.headers.get("user-agent"))
    _set_session_cookie(request, response, auth, token)
    return _status(auth, token)
