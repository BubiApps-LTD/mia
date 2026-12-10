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

The page's read and the answers of the four ``PUT`` routes are ``mia.manage.settings`` (P17.18), the code
``settings_get`` and ``settings_set`` run over MCP.
"""

import logging
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.manage.settings import (
    MAX_DEEP_MODE_MONTHS,
    BackupSettings,
    PublicUrlSettings,
    RetentionSettings,
    SettingsState,
    UpdateCheckSettings,
    backup_settings,
    public_url_settings,
    retention_settings,
    settings_state,
    update_check_settings,
)
from mia.mcp.server import apply_public_url
from mia.panel_api.auth import require_session
from mia.panel_api.logs import CAPACITY, LogBuffer
from mia.panel_api.security import PanelAuth
from mia.state.settings import (
    MAX_BACKUP_KEEP,
    SettingError,
    public_url,
    set_backup_keep,
    set_compaction_enabled,
    set_deep_mode_retention_months,
    set_public_url,
    set_update_check_enabled,
)
from mia.vault.master import LoadedMasterKey

__all__ = ["router"]

log = logging.getLogger("mia.panel.settings")

_LEVELS: Final[dict[str, int]] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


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


def _state(request: Request) -> SettingsState:
    engine = _engine(request)
    folder = _data_dir(request)
    auth = getattr(request.app.state, "panel_auth", None)
    loaded = getattr(request.app.state, "master_key", None)
    if not isinstance(auth, PanelAuth) or not isinstance(loaded, LoadedMasterKey):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return settings_state(engine, folder, totp_enabled=auth.totp_enabled(), loaded=loaded)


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
    return public_url_settings(engine)


@router.put("/backups", operation_id="setBackupSettings")
async def put_backups(body: BackupUpdate, request: Request) -> BackupSettings:
    """How many daily local backups ``<data dir>/backups`` keeps."""
    engine = _engine(request)
    folder = _data_dir(request)
    set_backup_keep(engine, body.keep)
    return backup_settings(engine, folder)


@router.put("/retention", operation_id="setRetentionSettings")
async def put_retention(body: RetentionUpdate, request: Request) -> RetentionSettings:
    """Deep mode event retention in whole months and lake compaction of closed months."""
    engine = _engine(request)
    set_deep_mode_retention_months(engine, body.deep_mode_months)
    set_compaction_enabled(engine, body.compaction)
    return retention_settings(engine)


@router.put("/update-check", operation_id="setUpdateCheck")
async def put_update_check(body: UpdateCheckUpdate, request: Request) -> UpdateCheckSettings:
    """Turn the opt-in update check on or off (off by default)."""
    engine = _engine(request)
    set_update_check_enabled(engine, body.enabled)
    return update_check_settings(engine)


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
