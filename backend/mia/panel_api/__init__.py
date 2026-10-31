# SPDX-License-Identifier: AGPL-3.0-only

"""Panel REST API (P2.01): every panel endpoint lives under ``/api``; the SPA calls it through the TypeScript
client generated from this API's OpenAPI document (``panel/openapi.json`` -> ``src/api/schema.d.ts``).

Only ``auth.PUBLIC_ROUTES`` answer without a session; every other route depends on ``auth.require_session``
(P2.02, S-06)."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from mia import __version__
from mia.panel_api import auth, projects, setup

__all__ = ["API_PREFIX", "SystemInfo", "router"]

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
