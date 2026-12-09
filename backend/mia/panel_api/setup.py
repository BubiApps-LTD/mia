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

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.datadir import WAREHOUSE_FILE
from mia.demo.generator import write_demo
from mia.lake.compaction import release_replaced
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.security import PASSWORD_MAX
from mia.state.action_log import applied_changes
from mia.state.generations import GenerationStore
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectModelError, ProjectStore
from mia.state.setup import (
    confirm_master_key_backup,
    mark_completed,
    mark_master_key_served,
    master_key_backup,
    set_demo_status,
    set_mode,
    set_project,
    setup_progress,
)
from mia.vault import LoadedMasterKey
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import lake_files_in_use, rebuild_warehouse

__all__ = ["DemoLoader", "router"]

log = logging.getLogger("mia.panel.setup")

KEY_FILE_NAME: Final = "mia_master_key"
_INTERRUPTED: Final = "the demo load was interrupted (the service restarted); start it again"


# --- the demo load ---------------------------------------------------------------------------------------


def load_demo(folder: Path, engine: Engine) -> int:
    """``mia demo`` + ``mia rebuild-warehouse`` in this (the writer) process; returns the generation.

    Idempotent: pulls already in the lake and projects already registered are kept.
    """
    store = ProjectStore(engine)
    write_demo(folder, store)
    result = rebuild_warehouse(
        folder / "lake",
        folder / WAREHOUSE_FILE,
        load_models(models_dir()),
        load_catalog(catalog_dir()),
        store.snapshot(),
        actions=applied_changes(engine),
        live_reads=live_reads(engine),
    )
    generation = publish_warehouse(result.path, folder, GenerationStore(engine))
    in_use = lake_files_in_use(folder)
    if in_use is not None:
        release_replaced(folder / "lake", in_use)
    return generation.n


class DemoLoader:
    """Runs one demo load at a time on a background thread; the outcome is kept in ``setup.demo``.

    ``warm`` runs after a successful load and before "done" (P11 review r1): the first panel read of the new
    generation starts the query worker and loads the generation's metadata, seconds on a loaded host, so the
    loader pays that here and Projects answers at once after the wizard. A failed warm-up is only logged.
    """

    def __init__(
        self,
        folder: Path,
        load: Callable[[Path, Engine], object] = load_demo,
        warm: Callable[[], object] | None = None,
    ) -> None:
        self._folder = folder
        self._load = load
        self._warm = warm
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, engine: Engine) -> bool:
        """Start a load unless one is running; ``False`` when one already was."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            set_demo_status(engine, "running")
            self._thread = threading.Thread(
                target=self._run, args=(engine,), name="mia-demo-load", daemon=True
            )
            self._thread.start()
            return True

    def _run(self, engine: Engine) -> None:
        try:
            self._load(self._folder, engine)
        except Exception as exc:  # the owner sees why and can start it again
            log.exception("demo load failed")
            set_demo_status(engine, "failed", f"{type(exc).__name__}: {exc}")
        else:
            if self._warm is not None:
                try:
                    self._warm()
                except Exception:  # the data is published; the panel's own read retries the warm-up
                    log.exception("warming the panel reads after the demo load failed")
            set_demo_status(engine, "done")

    def join(self, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MasterKeyState(_Body):
    key_id: str
    generated: bool
    """MIA generated the key on first start (the owner did not supply it)."""
    downloadable: bool
    """The download is open: not confirmed and the wizard not complete."""
    served_at: str | None
    """When the key file was first served; a download after it needs re-authentication."""
    downloaded_at: str | None
    """When the owner confirmed the backup; the download is closed from then on."""


class DemoState(_Body):
    status: Literal["idle", "running", "done", "failed"]
    error: str | None


class SetupState(_Body):
    master_key: MasterKeyState
    mode: Literal["demo", "connect"] | None
    demo: DemoState
    project_id: str | None
    completed: bool
    completed_at: str | None


class MasterKeyDownload(_Body):
    """Re-authentication for a download after the first serve: the password, or a TOTP code with TOTP on."""

    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)


class ModeChoice(_Body):
    mode: Literal["demo", "connect"]


class FirstProject(_Body):
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=50)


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
    engine = _engine(request)
    key = _master_key(request).key
    backup = master_key_backup(engine, key.key_id)
    progress = setup_progress(engine)
    demo_status = progress.demo_status or "idle"
    demo_error = progress.demo_error
    if demo_status == "running" and not _loader(request).running():
        demo_status, demo_error = "failed", _INTERRUPTED
    return SetupState(
        master_key=MasterKeyState(
            key_id=key.key_id,
            generated=backup.generated,
            downloadable=backup.downloadable,
            served_at=backup.served_at,
            downloaded_at=backup.downloaded_at,
        ),
        mode=progress.mode,  # type: ignore[arg-type]  # setup_progress admits only MODES
        demo=DemoState(status=demo_status, error=demo_error),  # type: ignore[arg-type]
        project_id=progress.project_id,
        completed=progress.completed_at is not None,
        completed_at=progress.completed_at,
    )


def _require_open(state: SetupState) -> None:
    if state.completed:
        raise HTTPException(status.HTTP_409_CONFLICT, "the setup wizard is already complete")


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
    state = _state(request)
    _require_open(state)
    if state.mode is not None and state.mode != body.mode and state.demo.status in {"running", "done"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"setup already continues in {state.mode} mode")
    engine = _engine(request)
    set_mode(engine, body.mode)
    if body.mode == "demo" and state.demo.status not in {"running", "done"}:
        _loader(request).start(engine)
    return _state(request)


@router.post("/project", operation_id="createFirstProject", status_code=status.HTTP_201_CREATED)
async def create_first_project(body: FirstProject, request: Request) -> SetupState:
    """The first project (name and aliases) of the "connect" path; demo mode creates none (P13.22)."""
    state = _state(request)
    _require_open(state)
    if state.project_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "the first project already exists")
    if state.mode == "demo":
        raise HTTPException(status.HTTP_409_CONFLICT, "demo mode brings its own projects")
    engine = _engine(request)
    try:
        project_id = ProjectStore(engine).create_project(body.name, aliases=body.aliases)
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    set_project(engine, project_id)
    return _state(request)


@router.post("/complete", operation_id="completeSetup")
async def complete_setup(request: Request) -> SetupState:
    """Finish the wizard; needs the demo data loaded or the first project created."""
    state = _state(request)
    if state.completed:
        return state
    if state.mode == "demo" and state.demo.status != "done":
        raise HTTPException(status.HTTP_409_CONFLICT, "the demo data is not loaded yet")
    if state.mode == "connect" and state.project_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "create the first project first")
    if state.mode is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "choose demo data or a source first")
    mark_completed(_engine(request))
    return _state(request)
