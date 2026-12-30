# SPDX-License-Identifier: AGPL-3.0-only

"""The setup wizard's shared steps (P2.03, moved P16.13): the panel's ``/api/setup`` and MCP's ``setup_*``.

- ``setup_state`` is what ``GET /api/setup`` returns: the master key backup (its ``key_id`` and dates, never
  the key material), the mode, the demo load, the first project and the completion.
- ``choose_mode``, ``create_first_project`` and ``complete_setup`` are the wizard steps that carry no secret.
  They check the panel's preconditions and raise ``SetupError`` with the panel's status code and reason, so
  ``mia.panel_api.setup`` answers HTTP and ``mia.mcp.setup_tools`` a tool error with the same words.
- ``DemoLoader`` runs the demo load (``mia demo`` + ``mia rebuild-warehouse``) on a background thread of this
  process, the writer (T-01); its outcome is kept in ``setup.demo``.
- ``fix_demo_window`` fixes the dates the demo covers at the first load (P20.06, ADR-0059): by default the
  window ends yesterday (UTC), an ``end`` pins it, and every later load (a retry, ``mia demo`` on a later
  day) reuses the stored window, so it writes nothing new (V-08); an ``end`` that differs is refused.
- ``admin_auth`` is the agent-relevant part of ``GET /api/auth/status``: whether the admin password is set
  and whether TOTP is on (never a hash or a secret).
- ``finish_checklist`` is the panel's "Finish setting up" list (``panel/src/projects/overview-state.ts``,
  ``setupChecklist``) computed from the same state on the server.
"""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select

from mia.datadir import WAREHOUSE_FILE
from mia.demo.generator import API_VERSION as DEMO_API_VERSION
from mia.demo.generator import DEFAULT_MONTHS, TRUTHS_FILE, write_demo
from mia.demo.identity import DEFAULT_SEED
from mia.demo.questions import StarterQuestion, starter_questions
from mia.demo.window import (
    LEGACY_WINDOW,
    SEED_FIXED,
    WINDOW_FIXED,
    DemoWindowError,
    default_end,
    window_start,
)
from mia.lake.barrier import building
from mia.lake.compaction import release_replaced
from mia.lake.writer import LakeWriter
from mia.mcp.tokens import TokenStore
from mia.state.action_log import applied_changes
from mia.state.generations import GenerationStore
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectModelError, ProjectStore
from mia.state.records import SqliteRecordStore, credential_record_id
from mia.state.schema import oauth_grants, panel_admin
from mia.state.setup import (
    demo_seed,
    demo_window,
    mark_completed,
    master_key_backup,
    set_demo_seed,
    set_demo_status,
    set_demo_window,
    set_mode,
    set_project,
    setup_progress,
)
from mia.vault import MasterKey
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import lake_files_in_use, rebuild_warehouse

__all__ = [
    "AdminAuth",
    "ChecklistItem",
    "DemoLoader",
    "DemoState",
    "MasterKeyState",
    "SetupError",
    "SetupState",
    "admin_auth",
    "choose_mode",
    "complete_setup",
    "create_first_project",
    "existing_demo_window",
    "finish_checklist",
    "fix_demo_window",
    "load_demo",
    "setup_state",
]

log = logging.getLogger("mia.panel.setup")

INTERRUPTED: Final = "the demo load was interrupted (the service restarted); start it again"
NAME_MAX: Final = 200
ALIASES_MAX: Final = 50


class SetupError(Exception):
    """A wizard step refused: ``status`` is the panel's HTTP status, the message the panel's reason."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# --- the demo load ---------------------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(UTC)


def existing_demo_window(folder: Path) -> tuple[date, date] | None:
    """The window of a demo already in ``folder`` that ``state.sqlite`` does not record (P20 review r1, r2).

    The known truths file is written by every ``mia demo``: its ``window`` when it has one. Without one (a
    file written before P20.06, or no file at all: a backup restored without ``exports/``) the demo pulls in
    the lake (``api_version`` ``demo-v1``) tell it: the earliest window start and the latest window end they
    request are the demo window. A truths file with neither falls back to ``LEGACY_WINDOW`` (the fixed world
    of every demo written before P20.06). ``None`` when the folder holds no demo.
    """
    path = folder / TRUTHS_FILE
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _lake_demo_window(folder)
    except (OSError, ValueError):
        return _lake_demo_window(folder) or LEGACY_WINDOW
    span = doc.get("window") if isinstance(doc, dict) else None
    if not isinstance(span, dict):
        return _lake_demo_window(folder) or LEGACY_WINDOW
    try:
        start, end = date.fromisoformat(span["start"]), date.fromisoformat(span["end"])
    except (KeyError, TypeError, ValueError):
        return _lake_demo_window(folder) or LEGACY_WINDOW
    return (start, end) if start <= end else (_lake_demo_window(folder) or LEGACY_WINDOW)


def _lake_demo_window(folder: Path) -> tuple[date, date] | None:
    """The span the demo pulls in ``<folder>/lake`` request (first start, last end); ``None`` without any."""
    starts: list[date] = []
    ends: list[date] = []
    for record in LakeWriter(folder / "lake").pulls():
        if record.api_version != DEMO_API_VERSION:
            continue
        if record.window_start is not None:
            starts.append(record.window_start)
        if record.window_end is not None:
            ends.append(record.window_end)
    if not starts or not ends or min(starts) > max(ends):
        return None
    return min(starts), max(ends)


def fix_demo_window(
    engine: Engine, end: date | None, now: datetime, folder: Path | None = None
) -> tuple[date, date]:
    """The demo window (first day, last day): the stored one, else fixed now and stored.

    Without a stored window, a demo already in ``folder`` (``existing_demo_window``: a folder filled before
    P20.06, or one whose state lost the setting) keeps its window, so a rerun adds no second synthetic
    dataset; otherwise the window ends on ``end``, by default yesterday in UTC from ``now``. With a stored or
    existing window, ``end`` must be absent or equal to its end: the demo window is fixed at the first load
    (``DemoWindowError``). ``end`` is validated by the caller (``mia.demo.window.parse_end``).
    """
    stored = demo_window(engine)
    if stored is None and folder is not None:
        stored = existing_demo_window(folder)
        if stored is not None and (end is None or end == stored[1]):
            set_demo_window(engine, *stored)
    if stored is not None:
        if end is not None and end != stored[1]:
            raise DemoWindowError(WINDOW_FIXED)
        return stored
    last = default_end(now) if end is None else end
    window = (window_start(last, DEFAULT_MONTHS), last)
    set_demo_window(engine, *window)
    return window


def existing_demo_seed(folder: Path) -> int | None:
    """The seed of a demo already in ``folder`` that ``state.sqlite`` does not record.

    The known truths file's ``seed`` (every ``mia demo`` writes it), else ``DEFAULT_SEED`` when the lake holds
    demo pulls (a truths file lost or unreadable); ``None`` when the folder holds no demo."""
    try:
        doc = json.loads((folder / TRUTHS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    seed = doc.get("seed") if isinstance(doc, dict) else None
    if isinstance(seed, int) and not isinstance(seed, bool):
        return seed
    return DEFAULT_SEED if _lake_demo_window(folder) is not None else None


def fix_demo_seed(engine: Engine, seed: int | None, folder: Path | None = None) -> int:
    """The demo seed: the stored one, else the seed of a demo already in ``folder``, else ``seed`` (default
    ``DEFAULT_SEED``); stored on first use (P22 review r1).

    The panel's load and the demo sandbox read it, so a demo ``mia demo --seed`` wrote is reloaded and served
    with its own IDs. With a stored or existing seed, ``seed`` must be absent or equal to it
    (``DemoWindowError(SEED_FIXED)``): another seed over the same folder would register a second world.
    """
    stored = demo_seed(engine)
    if stored is None and folder is not None:
        stored = existing_demo_seed(folder)
    if stored is not None:
        if seed is not None and seed != stored:
            raise DemoWindowError(SEED_FIXED)
    else:
        stored = DEFAULT_SEED if seed is None else seed
    if demo_seed(engine) != stored:
        set_demo_seed(engine, stored)
    return stored


def load_demo(folder: Path, engine: Engine) -> int:
    """``mia demo`` + ``mia rebuild-warehouse`` in this (the writer) process; returns the generation.

    Idempotent: pulls already in the lake and projects already registered are kept, and the window is the
    stored one (``fix_demo_window``), so a retry on a later day writes nothing new.
    """
    store = ProjectStore(engine)
    _, end = fix_demo_window(engine, None, _utcnow(), folder)
    seed = fix_demo_seed(engine, None, folder)  # P22 review r1: the seed the first load (or mia demo) used
    write_demo(folder, store, seed=seed, end=end)
    with building(folder):  # P17 review r1: one build of mia.duckdb at a time (the publisher's too)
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
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._folder = folder
        self._load = load
        self._warm = warm
        self._clock = clock
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def folder(self) -> Path:
        """The data folder the demo is written to (its known truths: ``folder / TRUTHS_FILE``)."""
        return self._folder

    def running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, engine: Engine, end: date | None = None) -> bool:
        """Start a load unless one is running; ``False`` when one already was.

        The window is fixed first (``fix_demo_window``): a differing ``end`` raises ``DemoWindowError`` and
        starts no load.
        """
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            fix_demo_window(engine, end, self._clock(), self._folder)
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


# --- the state -------------------------------------------------------------------------------------------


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
    window_start: str | None = None
    """The first day the demo covers (YYYY-MM-DD, UTC); null until the first load fixes the window."""
    window_end: str | None = None
    """The last day the demo covers (YYYY-MM-DD, UTC): yesterday at the first load unless pinned."""


class SetupState(_Body):
    master_key: MasterKeyState
    mode: Literal["demo", "connect"] | None
    demo: DemoState
    project_id: str | None
    completed: bool
    completed_at: str | None
    starter_questions: list[StarterQuestion] = Field(
        description=(
            "What to ask the agent about the demo window, the list `mia demo` prints (P22.08); empty until "
            "the demo load is done and always empty on the connect path."
        ),
    )


def setup_state(engine: Engine, key: MasterKey, loader: DemoLoader) -> SetupState:
    """Where the wizard stands; a ``running`` demo load without a live loader thread was interrupted."""
    backup = master_key_backup(engine, key.key_id)
    progress = setup_progress(engine)
    demo_status = progress.demo_status or "idle"
    demo_error = progress.demo_error
    if demo_status == "running" and not loader.running():
        demo_status, demo_error = "failed", INTERRUPTED
    return SetupState(
        master_key=MasterKeyState(
            key_id=key.key_id,
            generated=backup.generated,
            downloadable=backup.downloadable,
            served_at=backup.served_at,
            downloaded_at=backup.downloaded_at,
        ),
        mode=progress.mode,  # type: ignore[arg-type]  # setup_progress admits only MODES
        demo=DemoState(
            status=demo_status,  # type: ignore[arg-type]
            error=demo_error,
            window_start=progress.demo_window[0].isoformat() if progress.demo_window else None,
            window_end=progress.demo_window[1].isoformat() if progress.demo_window else None,
        ),
        project_id=progress.project_id,
        completed=progress.completed_at is not None,
        completed_at=progress.completed_at,
        starter_questions=(
            starter_questions(*progress.demo_window)
            if progress.mode == "demo" and demo_status == "done" and progress.demo_window is not None
            else []
        ),
    )


COMPLETE_BEFORE_ADMIN: Final = (
    "set the admin password first: the human opens MIA's setup page (setup_status names it)"
)


def _require_open(state: SetupState) -> None:
    if state.completed:
        raise SetupError(409, "the setup wizard is already complete")


# --- the steps without a secret --------------------------------------------------------------------------


def choose_mode(
    engine: Engine, key: MasterKey, loader: DemoLoader, mode: str, end: date | None = None
) -> SetupState:
    """Demo data or the owner's own apps; "demo" starts the demo load in the writer (P13.22, T-01).

    The choice can change until the demo data starts loading. ``end`` (demo only, validated by the caller)
    pins the demo window's last day; one that differs from the stored window is refused (P20.06).
    """
    if mode not in ("demo", "connect"):
        raise SetupError(422, "mode must be demo or connect")
    if end is not None and mode != "demo":
        raise SetupError(422, "end applies only to mode demo")
    state = setup_state(engine, key, loader)
    _require_open(state)
    if state.mode is not None and state.mode != mode and state.demo.status in {"running", "done"}:
        raise SetupError(409, f"setup already continues in {state.mode} mode")
    stored = demo_window(engine)
    if end is not None and stored is not None and stored[1] != end:
        raise SetupError(409, WINDOW_FIXED)
    set_mode(engine, mode)
    if mode == "demo" and state.demo.status not in {"running", "done"}:
        try:
            loader.start(engine, end)
        except DemoWindowError as exc:  # a window fixed between the check above and the start
            raise SetupError(409, str(exc)) from None
    return setup_state(engine, key, loader)


def create_first_project(
    engine: Engine, key: MasterKey, loader: DemoLoader, name: str, aliases: list[str]
) -> SetupState:
    """The first project (name and aliases) of the "connect" path; demo mode creates none (P13.22)."""
    if not name or len(name) > NAME_MAX:
        raise SetupError(422, f"name must be 1 to {NAME_MAX} characters")
    if len(aliases) > ALIASES_MAX:
        raise SetupError(422, f"at most {ALIASES_MAX} aliases")
    state = setup_state(engine, key, loader)
    _require_open(state)
    if state.project_id is not None:
        raise SetupError(409, "the first project already exists")
    if state.mode == "demo":
        raise SetupError(409, "demo mode brings its own projects")
    try:
        project_id = ProjectStore(engine).create_project(name, aliases=aliases)
    except ProjectModelError as exc:
        raise SetupError(422, str(exc)) from None
    set_project(engine, project_id)
    return setup_state(engine, key, loader)


def complete_setup(engine: Engine, key: MasterKey, loader: DemoLoader) -> SetupState:
    """Finish the wizard; needs the admin password, then the demo data loaded or the first project created.

    Without the password an agent could end setup before a human can sign in (P20.07, AS-3b); the refusal
    changes nothing, so the agent keeps its access and retries once the human has set it.
    """
    state = setup_state(engine, key, loader)
    if state.completed:
        return state
    if not admin_auth(engine).password_set:
        raise SetupError(409, COMPLETE_BEFORE_ADMIN)
    if state.mode == "demo" and state.demo.status != "done":
        raise SetupError(409, "the demo data is not loaded yet")
    if state.mode == "connect" and state.project_id is None:
        raise SetupError(409, "create the first project first")
    if state.mode is None:
        raise SetupError(409, "choose demo data or a source first")
    mark_completed(engine)
    return setup_state(engine, key, loader)


# --- the admin and the checklist -------------------------------------------------------------------------


@dataclass(frozen=True)
class AdminAuth:
    password_set: bool
    totp_enabled: bool


def admin_auth(engine: Engine) -> AdminAuth:
    """Whether the admin password is set and TOTP is on (``GET /api/auth/status``); never the hash."""
    with engine.connect() as conn:
        totp = conn.execute(
            select(panel_admin.c.totp_enabled).where(panel_admin.c.admin_id == 1)
        ).scalar_one_or_none()
    return AdminAuth(password_set=totp is not None, totp_enabled=bool(totp))


ChecklistId = Literal["wizard", "key", "project", "app", "source", "agent"]


@dataclass(frozen=True)
class ChecklistItem:
    id: ChecklistId
    label: str
    done: bool
    project_id: str | None = None
    """The first project the fix applies to (no app, or no source), like the panel's fix link."""


KEY_BACKUP_LABEL: Final = "Back up encryption key"
KEY_SUPPLIED_LABEL: Final = "Keep a copy of your key file (you supplied it)"
"""The checklist's key item (P24.84): MIA cannot back up a key file the owner supplied, only remind them."""


def agent_allowed(engine: Engine) -> bool:
    """Whether an agent keeps its access once setup completes (P12.09): a token a person made, the local agent
    grant or a live OAuth grant. The header helper's setup token is not one: it stops with setup."""
    if any(t.active and t.kind != "helper" for t in TokenStore(engine).list()):
        return True
    with engine.connect() as conn:
        live = select(oauth_grants.c.grant_id).where(oauth_grants.c.revoked_at.is_(None)).limit(1)
        return conn.execute(live).first() is not None


def finish_checklist(engine: Engine, state: SetupState) -> list[ChecklistItem]:
    """The panel's "Finish setting up" list from the same rule (``setupChecklist``).

    A project's source counts when a connection it owns or has a part bound from has a saved credential or
    is a demo connection (``active`` with no credential, P13.27); an agent counts with an active token.
    """
    snapshot = ProjectStore(engine).snapshot()
    records = SqliteRecordStore(engine)
    connected = {
        c.connection_id: c
        for c in snapshot.connections
        if records.load(credential_record_id(c.connection_id)) is not None or c.status == "active"
    }

    def has_source(project_id: str) -> bool:
        bound = {b.connection_id for b in snapshot.bindings if b.project_id == project_id}
        return any(c.owner_project_id == project_id or cid in bound for cid, c in connected.items())

    projects = [p.project_id for p in snapshot.projects]
    with_app = {a.project_id for a in snapshot.apps}
    first = projects[0] if projects else None
    without_app = next((p for p in projects if p not in with_app), first)
    without_source = next((p for p in projects if not has_source(p)), first)
    key = state.master_key
    items = [] if state.completed else [ChecklistItem("wizard", "Setup wizard", False)]
    return [
        *items,
        ChecklistItem("key", KEY_BACKUP_LABEL, key.downloaded_at is not None)
        if key.generated
        else ChecklistItem("key", KEY_SUPPLIED_LABEL, True),
        ChecklistItem("project", "Create project", bool(projects)),
        ChecklistItem("app", "Add app", bool(with_app & set(projects)), without_app),
        ChecklistItem("source", "Connect a source", any(has_source(p) for p in projects), without_source),
        ChecklistItem("agent", "Connect your agent", agent_allowed(engine)),
    ]
