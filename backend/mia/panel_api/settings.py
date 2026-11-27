# SPDX-License-Identifier: AGPL-3.0-only

"""Settings page endpoints (P2.09, docs/panel/panel.md#settings). Every route needs a session.

- ``GET /api/settings``: the public URL, backups, retention, security (TOTP, the master key and how to
  rotate it), the update check and "about", in one read.
- ``PUT /api/settings/public-url``: set (``https://`` only, S-09) or clear the public URL; the MCP
  Host/Origin allowlist follows at once (``apply_public_url``).
- ``PUT /api/settings/backups``: how many daily local backups are kept.
- ``PUT /api/settings/retention``: deep mode event retention (months) and lake compaction.
- ``PUT /api/settings/update-check``: the opt-in update check (off by default, U-05).
- ``GET /api/settings/logs``: the newest log records of the process, redacted (S-01).

The password, TOTP and sessions are changed through the auth routes (``/api/auth/*``, S-06). The master key
is rotated with ``mia rotate-key`` (the running service holds the key in memory and must restart, S-01); this
page shows the key id, where the key comes from, whether a rotation is under way, and the command. Key
material never leaves the vault (U-08).
"""

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from resource import RLIM_INFINITY
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia import __version__
from mia.mcp.server import apply_public_url
from mia.mcp.tokens import endpoint_url
from mia.panel_api.auth import require_session
from mia.panel_api.logs import CAPACITY, LogBuffer
from mia.panel_api.security import PanelAuth
from mia.runtime import open_file_limit
from mia.state import SqliteRecordStore
from mia.state.generations import GenerationStore
from mia.state.migrations import current_revision
from mia.state.settings import (
    LAST_UPGRADE_KEY,
    MAX_BACKUP_KEEP,
    UPDATE_LATEST_KEY,
    SettingError,
    backup_keep,
    compaction_enabled,
    deep_mode_retention_months,
    get_setting,
    public_url,
    set_backup_keep,
    set_compaction_enabled,
    set_deep_mode_retention_months,
    set_public_url,
    set_update_check_enabled,
    update_check_enabled,
)
from mia.upgrade import LAKE_FORMAT_VERSION, lake_format
from mia.vault.master import LoadedMasterKey, MasterKeySource

__all__ = ["router"]

log = logging.getLogger("mia.panel.settings")

LICENSE: Final = "AGPL-3.0-only"
BACKUPS_DIR: Final = "backups"
MAX_BACKUP_FILES: Final = 200
MAX_DEEP_MODE_MONTHS: Final = 120
_LEVELS: Final[dict[str, int]] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
RotationState = Literal["ready", "rotating", "restart_required", "environment"]


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicUrlSettings(_Body):
    public_url: str | None
    """``https://host[:port]``; ``None``: local use only."""
    mcp_endpoint: str
    """The MCP address agents use: ``<public URL>/mcp``, else the loopback address."""


class BackupFile(_Body):
    name: str
    size_bytes: int
    modified_at: str


class BackupSettings(_Body):
    keep: int
    """Daily local backups kept in ``<data dir>/backups``."""
    max_keep: int
    directory: str
    files: list[BackupFile]
    """The files in the backup folder, newest first."""


class RetentionSettings(_Body):
    deep_mode_months: int
    """Deep mode Firebase events older than this many whole months are deleted (logged, V-01 exception)."""
    max_deep_mode_months: int
    compaction: bool
    """Closed months of the lake are merged into one file per month (V-08)."""


class MasterKeyInfo(_Body):
    key_id: str
    source: Literal["file", "generated", "environment"]
    path: str | None
    rotation: RotationState
    """``ready``; ``rotating``: a rotation started and has not finished; ``restart_required``: the key was
    rotated and this service still holds the old one; ``environment``: a key from ``MIA_MASTER_KEY`` cannot
    be rotated in place."""
    rotate_command: str | None
    """The command that rotates the key inside the container; ``None`` when it cannot be rotated."""


class SecuritySettings(_Body):
    totp_enabled: bool
    master_key: MasterKeyInfo


class UpdateCheckSettings(_Body):
    enabled: bool
    latest_version: str | None = None
    """The newest release the last check saw (P10.06); ``None`` before the first answer."""
    newer: bool | None = None
    """Whether that release is newer than this version."""
    release_url: str | None = None
    checked_at: str | None = None
    error: str | None = None
    """Why the last check got no answer."""


class AboutInfo(_Body):
    name: str
    version: str
    license: str
    data_dir: str
    state_revision: str | None
    generation: int | None
    published_at: str | None
    lake_format_version: int
    last_upgrade: str | None = None
    """The last version change at startup (P10.06): ``<from> -> <to>`` and the pre-upgrade backup's name."""
    open_file_limit: int | None = None
    """The service's soft ``nofile`` limit (P11.29); ``None`` when unlimited."""
    open_file_warning: str | None = None
    """Set when the hard ``nofile`` limit is below 65,536: a lake of many pull files may not open."""


class SettingsState(_Body):
    public_url: PublicUrlSettings
    backups: BackupSettings
    retention: RetentionSettings
    security: SecuritySettings
    update_check: UpdateCheckSettings
    about: AboutInfo


class PublicUrlUpdate(_Body):
    public_url: str | None = Field(max_length=2_048)


class BackupUpdate(_Body):
    keep: int = Field(strict=True, ge=1, le=MAX_BACKUP_KEEP)


class RetentionUpdate(_Body):
    deep_mode_months: int = Field(strict=True, ge=1, le=MAX_DEEP_MODE_MONTHS)
    compaction: bool = Field(strict=True)


class UpdateCheckUpdate(_Body):
    enabled: bool = Field(strict=True)


class LogRecordInfo(_Body):
    seq: int
    time: str
    level: str
    logger: str
    message: str
    """Redacted (S-01); may hold source text, so it is shown as plain text only (S-08)."""


class LogList(_Body):
    records: list[LogRecordInfo]
    capacity: int
    """How many records the process keeps in memory; older ones are gone."""


# --- helpers ---------------------------------------------------------------------------------------------


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if engine is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine  # type: ignore[no-any-return]


def _data_dir(request: Request) -> Path:
    folder = getattr(request.app.state, "data_dir", None)
    if not isinstance(folder, Path):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return folder


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _backups(folder: Path) -> list[BackupFile]:
    directory = folder / BACKUPS_DIR
    if not directory.is_dir():
        return []
    found: list[BackupFile] = []
    for entry in directory.iterdir():
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_file():
            continue
        info = entry.stat()
        found.append(
            BackupFile(
                name=entry.name,
                size_bytes=info.st_size,
                modified_at=_iso(datetime.fromtimestamp(info.st_mtime, UTC)),
            )
        )
    found.sort(key=lambda f: (f.modified_at, f.name), reverse=True)
    return found[:MAX_BACKUP_FILES]


def _master_key(engine: Engine, loaded: LoadedMasterKey, folder: Path) -> MasterKeyInfo:
    key_id = loaded.key.key_id
    path = loaded.path
    command: str | None = None
    if loaded.source is MasterKeySource.ENVIRONMENT or path is None:
        rotation: RotationState = "environment"
    else:
        fence = SqliteRecordStore(engine).fence()
        if fence is not None and fence.rotating_to is not None:
            rotation = "rotating"
        elif fence is not None and fence.active_key_id != key_id:
            rotation = "restart_required"
        else:
            rotation = "ready"
        command = "docker exec mia mia rotate-key --keep-old-key"
        if not os.access(path.parent, os.W_OK):
            # A read-only folder (a mounted Docker secret): stage the new key on the data volume instead.
            command += f" --new-key-file {folder / 'mia_master_key.new'}"
    return MasterKeyInfo(
        key_id=key_id,
        source=loaded.source.value,
        path=None if path is None else str(path),
        rotation=rotation,
        rotate_command=command,
    )


def _public_url_settings(engine: Engine) -> PublicUrlSettings:
    configured = public_url(engine)
    return PublicUrlSettings(public_url=configured, mcp_endpoint=endpoint_url(configured))


def _update_check(engine: Engine) -> UpdateCheckSettings:
    latest = get_setting(engine, UPDATE_LATEST_KEY)
    info = latest if isinstance(latest, dict) else {}

    def text(key: str) -> str | None:
        value = info.get(key)
        return value if isinstance(value, str) and value else None

    newer = info.get("newer")
    return UpdateCheckSettings(
        enabled=update_check_enabled(engine),
        latest_version=text("version"),
        newer=newer if isinstance(newer, bool) else None,
        release_url=text("url"),
        checked_at=text("checked_at"),
        error=text("error"),
    )


def _last_upgrade(engine: Engine) -> str | None:
    last = get_setting(engine, LAST_UPGRADE_KEY)
    if not isinstance(last, dict):
        return None
    text = f"{last.get('from') or 'unknown'} -> {last.get('to')} at {last.get('at')}"
    return f"{text}, pre-upgrade backup {last['backup']}" if last.get("backup") else text


def _state(request: Request) -> SettingsState:
    engine = _engine(request)
    folder = _data_dir(request)
    auth = getattr(request.app.state, "panel_auth", None)
    loaded = getattr(request.app.state, "master_key", None)
    if not isinstance(auth, PanelAuth) or not isinstance(loaded, LoadedMasterKey):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    generation = GenerationStore(engine).current()
    nofile = open_file_limit()
    return SettingsState(
        public_url=_public_url_settings(engine),
        backups=BackupSettings(
            keep=backup_keep(engine),
            max_keep=MAX_BACKUP_KEEP,
            directory=str(folder / BACKUPS_DIR),
            files=_backups(folder),
        ),
        retention=RetentionSettings(
            deep_mode_months=deep_mode_retention_months(engine),
            max_deep_mode_months=MAX_DEEP_MODE_MONTHS,
            compaction=compaction_enabled(engine),
        ),
        security=SecuritySettings(
            totp_enabled=auth.totp_enabled(), master_key=_master_key(engine, loaded, folder)
        ),
        update_check=_update_check(engine),
        about=AboutInfo(
            name="MIA",
            version=__version__,
            license=LICENSE,
            data_dir=str(folder),
            state_revision=current_revision(engine),
            generation=None if generation is None else generation.n,
            published_at=None if generation is None else _iso(generation.published_at),
            lake_format_version=lake_format(folder / "lake") or LAKE_FORMAT_VERSION,
            last_upgrade=_last_upgrade(engine),
            open_file_limit=None if nofile.soft == RLIM_INFINITY else nofile.soft,
            open_file_warning=nofile.warning,
        ),
    )


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(require_session)])


@router.get("", operation_id="getSettings")
async def get_settings(request: Request) -> SettingsState:
    """Every setting of the Settings page in one read (no secret, no key material)."""
    return _state(request)


@router.put("/public-url", operation_id="setPublicUrl")
async def put_public_url(body: PublicUrlUpdate, request: Request) -> PublicUrlSettings:
    """Set the public URL (``https://`` only, S-09) or clear it; the MCP host allowlist follows at once."""
    engine = _engine(request)
    value = body.public_url.strip() if body.public_url is not None else None
    try:
        set_public_url(engine, value or None)
    except SettingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    server = getattr(request.app.state, "mcp_server", None)
    if server is not None:
        apply_public_url(server, public_url(engine))
    log.info("public URL %s", "set" if value else "cleared")
    return _public_url_settings(engine)


@router.put("/backups", operation_id="setBackupSettings")
async def put_backups(body: BackupUpdate, request: Request) -> BackupSettings:
    """How many daily local backups ``<data dir>/backups`` keeps."""
    engine = _engine(request)
    folder = _data_dir(request)
    set_backup_keep(engine, body.keep)
    return BackupSettings(
        keep=backup_keep(engine),
        max_keep=MAX_BACKUP_KEEP,
        directory=str(folder / BACKUPS_DIR),
        files=_backups(folder),
    )


@router.put("/retention", operation_id="setRetentionSettings")
async def put_retention(body: RetentionUpdate, request: Request) -> RetentionSettings:
    """Deep mode event retention in whole months and lake compaction of closed months."""
    engine = _engine(request)
    set_deep_mode_retention_months(engine, body.deep_mode_months)
    set_compaction_enabled(engine, body.compaction)
    return RetentionSettings(
        deep_mode_months=deep_mode_retention_months(engine),
        max_deep_mode_months=MAX_DEEP_MODE_MONTHS,
        compaction=compaction_enabled(engine),
    )


@router.put("/update-check", operation_id="setUpdateCheck")
async def put_update_check(body: UpdateCheckUpdate, request: Request) -> UpdateCheckSettings:
    """Turn the opt-in update check on or off (off by default)."""
    engine = _engine(request)
    set_update_check_enabled(engine, body.enabled)
    return _update_check(engine)


@router.get("/logs", operation_id="getLogs")
async def get_logs(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=CAPACITY)] = 200,
    level: LogLevel = "INFO",
) -> LogList:
    """The newest log records of this process at ``level`` or above, newest first (redacted, S-01)."""
    buffer = getattr(request.app.state, "log_buffer", None)
    if not isinstance(buffer, LogBuffer):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    records = buffer.recent(limit=limit, min_level=_LEVELS[level])
    return LogList(
        records=[
            LogRecordInfo(seq=r.seq, time=r.time, level=r.level, logger=r.logger, message=r.message)
            for r in records
        ],
        capacity=CAPACITY,
    )
