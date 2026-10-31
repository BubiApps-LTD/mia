# SPDX-License-Identifier: AGPL-3.0-only

"""Setup wizard progress in the ``settings`` table of ``state.sqlite`` (P2.03, docs/panel/panel.md).

- ``setup.master_key_backup`` (``{"key_id", "downloaded_at"}``): written when MIA generates the master key
  (the app on first start or ``mia init``). While ``downloaded_at`` is null and ``key_id`` names the loaded
  key, the wizard offers the key file for download **once**; a key the owner supplied is never offered.
- ``setup.mode`` (``"demo"`` or ``"connect"``): the wizard's mode choice.
- ``setup.project_id``: the first project created in connect mode.
- ``setup.demo`` (``{"status", "error"}``): the demo load started from the wizard (``running``/``done``/
  ``failed``).
- ``setup.completed_at``: the wizard is finished; the panel opens on the Projects page from then on.

No value here is a secret: the key material never enters ``state.sqlite``.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine, and_, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import settings
from mia.state.settings import get_setting, set_setting

MASTER_KEY_BACKUP_KEY: Final = "setup.master_key_backup"
MODE_KEY: Final = "setup.mode"
PROJECT_KEY: Final = "setup.project_id"
DEMO_KEY: Final = "setup.demo"
COMPLETED_KEY: Final = "setup.completed_at"
MODES: Final = ("demo", "connect")
DEMO_STATUSES: Final = ("running", "done", "failed")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(value: Any) -> str:
    # the same encoding as mia.state.settings.set_setting, so a compare-and-set matches the stored text
    return json.dumps(value, sort_keys=True)


def mark_master_key_generated(engine: Engine, key_id: str) -> None:
    """MIA has just generated the master key ``key_id``: offer its one-time download in the wizard."""
    stmt = insert(settings).values(
        key=MASTER_KEY_BACKUP_KEY,
        value=_dump({"key_id": key_id, "downloaded_at": None}),
        updated_at=_now(),
    )
    with engine.begin() as conn:
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[settings.c.key],
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            )
        )


@dataclass(frozen=True)
class MasterKeyBackup:
    generated: bool
    """MIA generated the loaded master key (the owner did not supply it)."""
    downloadable: bool
    """The one-time download is still available."""
    downloaded_at: str | None


def master_key_backup(engine: Engine, key_id: str) -> MasterKeyBackup:
    value = get_setting(engine, MASTER_KEY_BACKUP_KEY)
    if not isinstance(value, dict) or value.get("key_id") != key_id:
        return MasterKeyBackup(generated=False, downloadable=False, downloaded_at=None)
    downloaded_at = value.get("downloaded_at")
    return MasterKeyBackup(generated=True, downloadable=downloaded_at is None, downloaded_at=downloaded_at)


def claim_master_key_download(engine: Engine, key_id: str) -> bool:
    """Spend the one-time download of ``key_id``; ``False`` when it was spent already or never offered.

    A compare-and-set on the stored value: of two concurrent requests exactly one wins.
    """
    pending = _dump({"key_id": key_id, "downloaded_at": None})
    now = _now()
    with engine.begin() as conn:
        result = conn.execute(
            update(settings)
            .where(and_(settings.c.key == MASTER_KEY_BACKUP_KEY, settings.c.value == pending))
            .values(value=_dump({"key_id": key_id, "downloaded_at": now}), updated_at=now)
        )
    return result.rowcount == 1


@dataclass(frozen=True)
class SetupProgress:
    mode: str | None
    project_id: str | None
    demo_status: str | None
    demo_error: str | None
    completed_at: str | None


def setup_progress(engine: Engine) -> SetupProgress:
    mode = get_setting(engine, MODE_KEY)
    project = get_setting(engine, PROJECT_KEY)
    demo = get_setting(engine, DEMO_KEY)
    completed = get_setting(engine, COMPLETED_KEY)
    demo_status = demo.get("status") if isinstance(demo, dict) else None
    return SetupProgress(
        mode=mode if mode in MODES else None,
        project_id=project if isinstance(project, str) else None,
        demo_status=demo_status if demo_status in DEMO_STATUSES else None,
        demo_error=demo.get("error") if isinstance(demo, dict) else None,
        completed_at=completed if isinstance(completed, str) else None,
    )


def set_mode(engine: Engine, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"setup mode must be one of {', '.join(MODES)}")
    set_setting(engine, MODE_KEY, mode)


def set_project(engine: Engine, project_id: str) -> None:
    set_setting(engine, PROJECT_KEY, project_id)


def set_demo_status(engine: Engine, status: str, error: str | None = None) -> None:
    if status not in DEMO_STATUSES:
        raise ValueError(f"demo status must be one of {', '.join(DEMO_STATUSES)}")
    set_setting(engine, DEMO_KEY, {"status": status, "error": error})


def mark_completed(engine: Engine) -> str:
    now = _now()
    set_setting(engine, COMPLETED_KEY, now)
    return now
