# SPDX-License-Identifier: AGPL-3.0-only

"""Setup wizard endpoints (P2.03, docs/panel/panel.md#setup-wizard-first-launch). Every route needs a session.

Steps 1-2 (welcome, admin password, optional TOTP) use ``/api/auth/*``. This router serves the rest:

- ``GET /api/setup``: the wizard's progress (master key backup, mode, demo load, first project, completion).
- ``POST /api/setup/master-key``: the key file MIA generated (``Cache-Control: no-store``), contract B
  (ADR-0034): served until the owner confirms or the wizard completes; a download after the first serve needs
  re-authentication (403 without); 410 when closed or for a key the owner supplied.
- ``POST /api/setup/master-key/confirm``: the owner saved the key file; closes the download.
- ``POST /api/setup/mode``: right after the key (P13.22), "demo" starts loading the demo data set in the
  background (the same steps as ``mia demo`` + ``mia rebuild-warehouse``; this process is the writer, T-01)
  and needs no project of the owner's; "connect" goes on to the first project and its sources.
- ``POST /api/setup/project``: the first project (name and aliases) of the "connect" path; refused in demo
  mode, so the demo path never leaves an empty project behind.
- ``POST /api/setup/complete``: the wizard is done.

Step 8 (connect your agent) creates its token through the MCP tab's ``POST /api/mcp/tokens`` (P2.12).
"""

from collections.abc import Callable
from typing import Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.manage.setup import (
    ALIASES_MAX,
    NAME_MAX,
    DemoLoader,
    DemoState,
    MasterKeyState,
    SetupError,
    SetupState,
    load_demo,
    setup_state,
)
from mia.manage.setup import (
    choose_mode as _choose_mode,
)
from mia.manage.setup import (
    complete_setup as _complete_setup,
)
from mia.manage.setup import (
    create_first_project as _create_first_project,
)
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.security import PASSWORD_MAX
from mia.state.setup import confirm_master_key_backup, mark_master_key_served, master_key_backup
from mia.vault import LoadedMasterKey

__all__ = ["DemoLoader", "DemoState", "MasterKeyState", "SetupState", "load_demo", "router"]

KEY_FILE_NAME: Final = "mia_master_key"


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MasterKeyDownload(_Body):
    """Re-authentication for a download after the first serve: the password, or a TOTP code with TOTP on."""

    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)


class ModeChoice(_Body):
    mode: Literal["demo", "connect"]


class FirstProject(_Body):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    aliases: list[str] = Field(default_factory=list, max_length=ALIASES_MAX)


# --- helpers ---------------------------------------------------------------------------------------------


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def _master_key(request: Request) -> LoadedMasterKey:
    loaded = getattr(request.app.state, "master_key", None)
    if not isinstance(loaded, LoadedMasterKey):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return loaded


def _loader(request: Request) -> DemoLoader:
    loader = getattr(request.app.state, "demo_loader", None)
    if not isinstance(loader, DemoLoader):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return loader


def _state(request: Request) -> SetupState:
    return setup_state(_engine(request), _master_key(request).key, _loader(request))


def _run(request: Request, step: Callable[..., SetupState], *args: object) -> SetupState:
    """A shared wizard step (``mia.manage.setup``); its refusal becomes the same HTTP status and reason."""
    try:
        return step(_engine(request), _master_key(request).key, _loader(request), *args)
    except SetupError as exc:
        raise HTTPException(exc.status, exc.message) from None


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/setup", tags=["setup"], dependencies=[Depends(require_session)])

_GONE: Final = (
    "the master key can no longer be downloaded: the backup was confirmed, the setup is complete, or you"
    " supplied the key"
)

_KEY_RESPONSES: dict[int | str, dict[str, object]] = {
    200: {
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        "description": "The master key file (32 raw bytes).",
    },
    403: {"description": "A download after the first serve needs the password or a TOTP code."},
    410: {"description": "Confirmed, the setup is complete, or the key was supplied by the owner."},
}


def _require_downloadable(request: Request) -> tuple[Engine, str]:
    engine = _engine(request)
    key_id = _master_key(request).key.key_id
    if not master_key_backup(engine, key_id).downloadable:
        raise HTTPException(status.HTTP_410_GONE, _GONE)
    return engine, key_id


@router.get("", operation_id="getSetupState")
async def get_setup_state(request: Request) -> SetupState:
    """Where the wizard stands; the panel resumes from here after a reload."""
    return _state(request)


@router.post(
    "/master-key",
    operation_id="downloadMasterKey",
    response_class=Response,
    responses=_KEY_RESPONSES,
)
async def download_master_key(request: Request, body: MasterKeyDownload | None = None) -> Response:
    """The generated master key file until it is confirmed. Restore it as ``/run/secrets/mia_master_key``.

    The first serve needs only the session; any later one needs the password or a TOTP code (ADR-0034).
    """
    engine, key_id = _require_downloadable(request)
    if not mark_master_key_served(engine, key_id):
        # served before (or by a concurrent request): a stolen cookie alone cannot fetch another copy
        reauthenticate(request, body.password if body else None, body.totp_code if body else None)
        engine, key_id = _require_downloadable(request)
    return Response(
        content=_master_key(request).key.material(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{KEY_FILE_NAME}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/master-key/confirm",
    operation_id="confirmMasterKeyBackup",
    responses={410: {"description": "Already confirmed, the setup is complete, or the key was supplied."}},
)
async def confirm_master_key(request: Request) -> SetupState:
    """The owner saved the key file: close the download (a compare-and-set; one confirm wins)."""
    engine, key_id = _require_downloadable(request)
    if not confirm_master_key_backup(engine, key_id):
        raise HTTPException(status.HTTP_410_GONE, _GONE)
    return _state(request)


@router.post("/mode", operation_id="chooseSetupMode")
async def choose_mode(body: ModeChoice, request: Request) -> SetupState:
    """Demo data or the owner's own apps; "demo" starts the demo load (poll the state) (P13.22, V-13).

    The choice can change until the demo data starts loading; Back in the wizard never deletes anything.
    """
    return _run(request, _choose_mode, body.mode)


@router.post("/project", operation_id="createFirstProject", status_code=status.HTTP_201_CREATED)
async def create_first_project(body: FirstProject, request: Request) -> SetupState:
    """The first project (name and aliases) of the "connect" path; demo mode creates none (P13.22)."""
    return _run(request, _create_first_project, body.name, body.aliases)


@router.post("/complete", operation_id="completeSetup")
async def complete_setup(request: Request) -> SetupState:
    """Finish the wizard; needs the demo data loaded or the first project created."""
    return _run(request, _complete_setup)
