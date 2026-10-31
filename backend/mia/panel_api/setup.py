# SPDX-License-Identifier: AGPL-3.0-only

"""Setup wizard endpoints (P2.03, docs/panel/panel.md#setup-wizard-first-launch). Every route needs a session.

Steps 1-2 (welcome, admin password, optional TOTP) use ``/api/auth/*``. This router serves the rest:

- ``GET /api/setup``: the wizard's progress (master key backup, mode, demo load, first project, completion).
- ``POST /api/setup/master-key``: the key file MIA generated, **once** (410 afterwards or for a key the owner
  supplied); ``Cache-Control: no-store``.
- ``POST /api/setup/mode``: "demo" starts loading the demo data set in the background (the same steps as
  ``mia demo`` + ``mia rebuild-warehouse``; this process is the writer, T-01); "connect" asks for a project.
- ``POST /api/setup/project``: the first project in connect mode (name and aliases).
- ``POST /api/setup/agent-token``: a read token for all projects with the client snippets, shown once.
- ``POST /api/setup/complete``: the wizard is done.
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
from mia.mcp.tokens import TokenError, TokenStore, client_snippets, endpoint_url
from mia.panel_api.auth import require_session
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectModelError, ProjectStore
from mia.state.settings import public_url
from mia.state.setup import (
    claim_master_key_download,
    mark_completed,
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
    )
    generation = publish_warehouse(result.path, folder, GenerationStore(engine))
    in_use = lake_files_in_use(folder)
    if in_use is not None:
        release_replaced(folder / "lake", in_use)
    return generation.n


class DemoLoader:
    """Runs one demo load at a time on a background thread; the outcome is kept in ``setup.demo``."""

    def __init__(self, folder: Path, load: Callable[[Path, Engine], object] = load_demo) -> None:
        self._folder = folder
        self._load = load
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
    """The one-time download is still available."""
    downloaded_at: str | None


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


class ModeChoice(_Body):
    mode: Literal["demo", "connect"]


class FirstProject(_Body):
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=50)


class AgentTokenRequest(_Body):
    name: str = Field(default="setup wizard", min_length=1, max_length=100)


class AgentToken(_Body):
    """Shown once: only the token's hash is stored."""

    token_id: str
    name: str
    token: str
    endpoint: str
    public_url: str | None
    snippets: dict[str, str]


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

_KEY_RESPONSES: dict[int | str, dict[str, object]] = {
    200: {
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        "description": "The master key file (32 raw bytes), served once.",
    },
    410: {"description": "Already downloaded, or the key was supplied by the owner."},
}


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
async def download_master_key(request: Request) -> Response:
    """The generated master key file, exactly once. Restore it as ``/run/secrets/mia_master_key``."""
    engine = _engine(request)
    key = _master_key(request).key
    if not claim_master_key_download(engine, key.key_id):
        raise HTTPException(
            status.HTTP_410_GONE,
            "the master key can no longer be downloaded: it was downloaded already or you supplied it",
        )
    return Response(
        content=key.material(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{KEY_FILE_NAME}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/mode", operation_id="chooseSetupMode")
async def choose_mode(body: ModeChoice, request: Request) -> SetupState:
    """Demo data or a real source. "demo" starts the demo load (poll ``GET /api/setup``)."""
    state = _state(request)
    _require_open(state)
    if state.mode is not None and state.mode != body.mode:
        started = state.project_id is not None or state.demo.status in {"running", "done"}
        if started:
            raise HTTPException(status.HTTP_409_CONFLICT, f"setup already continues in {state.mode} mode")
    engine = _engine(request)
    set_mode(engine, body.mode)
    if body.mode == "demo" and state.demo.status not in {"running", "done"}:
        _loader(request).start(engine)
    return _state(request)


@router.post("/project", operation_id="createFirstProject", status_code=status.HTTP_201_CREATED)
async def create_first_project(body: FirstProject, request: Request) -> SetupState:
    """Connect mode: the first project (name and aliases)."""
    state = _state(request)
    _require_open(state)
    if state.mode != "connect":
        raise HTTPException(status.HTTP_409_CONFLICT, 'choose "connect a source" first')
    if state.project_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "the first project already exists")
    engine = _engine(request)
    try:
        project_id = ProjectStore(engine).create_project(body.name, aliases=body.aliases)
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    set_project(engine, project_id)
    return _state(request)


@router.post("/agent-token", operation_id="createSetupAgentToken", status_code=status.HTTP_201_CREATED)
async def create_agent_token(body: AgentTokenRequest, request: Request, response: Response) -> AgentToken:
    """A read token for all projects and the ready-to-paste client configuration, shown once."""
    _require_open(_state(request))
    engine = _engine(request)
    try:
        issued = TokenStore(engine).create(body.name, scopes=["read"])
    except TokenError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    configured = public_url(engine)
    url = endpoint_url(configured)
    return AgentToken(
        token_id=issued.info.token_id,
        name=issued.info.name,
        token=issued.token,
        endpoint=url,
        public_url=configured,
        snippets=dict(client_snippets(url, issued.token)),
    )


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
