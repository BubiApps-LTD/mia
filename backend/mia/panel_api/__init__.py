# SPDX-License-Identifier: AGPL-3.0-only

"""Panel REST API (P2.01): every panel endpoint lives under ``/api``; the SPA calls it through the TypeScript
client generated from this API's OpenAPI document (``panel/openapi.json`` -> ``src/api/schema.d.ts``).

Only ``auth.PUBLIC_ROUTES`` answer without a session; every other route depends on ``auth.require_session``
(P2.02, S-06)."""

from typing import Final

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from mia import __version__
from mia.panel_api import (
    actions,
    activity,
    admin_setup_page,
    agents,
    auth,
    confirm_page,
    connect_page,
    connections,
    data,
    github,
    human_requests,
    memory,
    oauth_clients,
    projects,
    reveal_page,
    review_page,
    settings,
    setup,
    sources,
    system,
    unassigned,
    user_oauth,
    write_credentials,
)

__all__ = ["API_PREFIX", "SystemInfo", "router", "validation_error"]

API_PREFIX = "/api"

router = APIRouter(prefix=API_PREFIX, tags=["panel"])


class SystemInfo(BaseModel):
    """What the panel shows before anything is configured: the product and its version."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: str


@router.get("/system", operation_id="getSystemInfo")
async def system_info() -> SystemInfo:
    """The product name and the running version (no secret, no project data)."""
    return SystemInfo(name="MIA", version=__version__)


# P2.02 (S-06): login, setup and session management; every later router depends on auth.require_session.
router.include_router(auth.router)
router.include_router(auth.session_router)
# P2.03: the setup wizard (steps 3-9; steps 1-2 are the auth routes above).
router.include_router(setup.router)
# P2.04: the Projects page (projects, apps, source bindings).
router.include_router(projects.router)
# P2.05: the Connections page (credentials replace-only, streams, backfill progress, errors).
router.include_router(connections.router)
# P2.06: source cards (guide, generated credential form, test, discovery).
router.include_router(sources.router)
# P4.08: sign in with the user's own OAuth client (oauth2_user sources: PKCE, refresh token).
router.include_router(user_oauth.router)
# P2.07: the Unassigned page (campaigns, store apps and ad units of no project, one-click assignment).
router.include_router(unassigned.router)
# P2.08: the Data page (catalog, column dictionary, preview, freshness, meta.gaps, SQL console).
router.include_router(data.router)
# P2.09: the Settings page (public URL, backups, retention, security, update check, logs, about).
router.include_router(settings.router)
# P2.12: the MCP tab (tokens: create, list, revoke; recent calls); wizard step 8 uses the same routes.
router.include_router(agents.router)
# P24.09: the System & security page's doctor report (the MCP tool system_doctor's body).
router.include_router(system.router)
# P24.03: the Activity page (one stream of agent, human, memory, source and access events; export).
router.include_router(activity.router)
# P24.10: the Connections page's open key, sign-in and review requests (the MCP tool human_requests_list).
router.include_router(human_requests.router)
# P10.02: the MCP tab's OAuth section (pre-registered clients, the DCR switch, live grants).
router.include_router(oauth_clients.router)
# P8.01: GitHub connections (fine-grained PATs) and the project ↔ repo binding; wizard step 7 uses them.
router.include_router(github.router)
# P9.04: the Actions page (review, approve with re-authentication, approve all, undo, guardrail settings).
router.include_router(actions.router)
# P9.05 (D-13): "Enable writes" per ad network connection (a separate write credential).
router.include_router(write_credentials.router)
# P16.11 (ADR-0043): the single-use credential page an agent's connection_credential_link opens.
router.include_router(connect_page.router)
# P16.22: the single-use page where the human confirms an irreversible job an agent asked for.
router.include_router(confirm_page.router)
# P17.21: the single-use page where the human creates the agent token an agent asked for (shown once).
router.include_router(reveal_page.router)
# P17.27: the single-use page where the human approves (after re-authentication) or rejects one action.
router.include_router(review_page.router)
# P16.15: the single-use admin setup page an agent's setup_admin_link opens (no session until the password).
router.include_router(admin_setup_page.router)
# P18.16: project memory (the note operations of the memory tools, on the same MemoryService).
router.include_router(memory.router)


KEY_MISMATCH_DETAIL: Final = (
    "the master key was changed with `mia rotate-key` and MIA still runs with another key; nothing was "
    "changed. Restart MIA with the new master key, then try again"
)


async def key_mismatch_error(request: Request, exc: Exception) -> JSONResponse:
    """A 503 with the way out when a vault record is wrapped by another master key (P24.98).

    Never names the record or a key ID: the sign-in route is public."""
    return JSONResponse({"detail": KEY_MISMATCH_DETAIL}, status_code=503)


async def validation_error(request: Request, exc: Exception) -> JSONResponse:
    """A 422 that names the location and the problem but never echoes the input (U-08, S-01).

    FastAPI's default answer repeats the rejected value; a password or a credential sent in a wrong shape
    would come straight back. Registered on the app for every route.
    """
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    detail = [{k: v for k, v in e.items() if k in ("type", "loc", "msg")} for e in errors]
    return JSONResponse({"detail": jsonable_encoder(detail)}, status_code=422)
