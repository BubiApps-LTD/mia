# SPDX-License-Identifier: AGPL-3.0-only

"""Setup wizard progress in the ``settings`` table of ``state.sqlite`` (P2.03, docs/panel/panel.md).

- ``setup.master_key_backup`` (``{"key_id", "served_at", "downloaded_at"}``): written when MIA generates the
  master key (the app on first start or ``mia init``). Contract B (ADR-0034): while ``key_id`` names the
  loaded key, ``downloaded_at`` (the owner's confirm) is null and the wizard is not complete, the wizard
  offers the key file; the first serve sets ``served_at``, after which a download needs re-authentication.
  A key the owner supplied, or a rotated key, is never offered. A value written before P13.05 has no
  ``served_at`` (read as null).
- ``setup.mode`` (``"demo"`` or ``"connect"``): the wizard's mode choice.
- ``setup.project_id``: the first project created in connect mode.
- ``setup.demo`` (``{"status", "error", "window_start", "window_end"}``): the demo load started from the
  wizard (``running``/``done``/``failed``) and the dates the demo covers, ``YYYY-MM-DD`` (P20.06): fixed at
  the first load (``mia demo`` or the wizard) and reused by every later one, so a retry writes nothing new.
- ``setup.completed_at``: the wizard is finished; the panel opens on the Projects page from then on.
- ``setup.token`` (``{"hash", "issued_at", "expires_at"}``, P16.14): the live ``mia setup-token`` token, as
  its SHA-256 only; a newer token overwrites it, so one is live at a time (ADR-0045, M33 option 2).

No value here is a secret: the key material never enters ``state.sqlite`` and the setup token is stored as its
hash.
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import Engine, and_, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import settings
from mia.state.settings import get_setting, set_setting

MASTER_KEY_BACKUP_KEY: Final = "setup.master_key_backup"
MODE_KEY: Final = "setup.mode"
PROJECT_KEY: Final = "setup.project_id"
DEMO_KEY: Final = "setup.demo"
COMPLETED_KEY: Final = "setup.completed_at"
SETUP_TOKEN_KEY: Final = "setup.token"  # noqa: S105 - a settings key, not a secret
MODES: Final = ("demo", "connect")
DEMO_STATUSES: Final = ("running", "done", "failed")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(value: Any) -> str:
    # the same encoding as mia.state.settings.set_setting, so a compare-and-set matches the stored text
    return json.dumps(value, sort_keys=True)


def mark_master_key_generated(engine: Engine, key_id: str) -> None:
    """MIA has just generated the master key ``key_id``: offer its backup download in the wizard."""
    stmt = insert(settings).values(
        key=MASTER_KEY_BACKUP_KEY,
        value=_dump({"key_id": key_id, "served_at": None, "downloaded_at": None}),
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
    """The download is open: generated, not confirmed and the wizard not complete."""
    served_at: str | None
    """When the key file was first served; a download after it needs re-authentication."""
    downloaded_at: str | None
    """When the owner confirmed the backup (``POST /api/setup/master-key/confirm``)."""


def _stored_backup(engine: Engine) -> tuple[str, dict[str, Any]] | None:
    """The stored text (for a compare-and-set) and its parsed value; ``None`` when absent or malformed."""
    with engine.connect() as conn:
        text = conn.execute(
            select(settings.c.value).where(settings.c.key == MASTER_KEY_BACKUP_KEY)
        ).scalar_one_or_none()
    if text is None:
        return None
    value = json.loads(text)
    return (text, value) if isinstance(value, dict) else None


def _compare_and_set(engine: Engine, expected: str, value: dict[str, Any]) -> bool:
    now = _now()
    with engine.begin() as conn:
        result = conn.execute(
            update(settings)
            .where(and_(settings.c.key == MASTER_KEY_BACKUP_KEY, settings.c.value == expected))
            .values(value=_dump(value), updated_at=now)
        )
    return result.rowcount == 1


def master_key_backup(engine: Engine, key_id: str) -> MasterKeyBackup:
    stored = _stored_backup(engine)
    if stored is None or stored[1].get("key_id") != key_id:
        return MasterKeyBackup(generated=False, downloadable=False, served_at=None, downloaded_at=None)
    value = stored[1]
    served_at, downloaded_at = value.get("served_at"), value.get("downloaded_at")
    completed = get_setting(engine, COMPLETED_KEY) is not None
    return MasterKeyBackup(
        generated=True,
        downloadable=downloaded_at is None and not completed,
        served_at=served_at if isinstance(served_at, str) else None,
        downloaded_at=downloaded_at if isinstance(downloaded_at, str) else None,
    )


def mark_master_key_served(engine: Engine, key_id: str) -> bool:
    """Record the first serve of ``key_id``; ``True`` only for the request that set ``served_at``.

    A compare-and-set on the stored value: of two concurrent first downloads exactly one wins, and the other
    needs re-authentication like any later download. ``False`` too when the download is not open.
    """
    stored = _stored_backup(engine)
    if stored is None or not master_key_backup(engine, key_id).downloadable:
        return False
    text, value = stored
    if value.get("served_at") is not None:
        return False
    return _compare_and_set(engine, text, {**value, "served_at": _now()})


def confirm_master_key_backup(engine: Engine, key_id: str) -> bool:
    """Close the download of ``key_id`` (set ``downloaded_at``); ``False`` when it was not open.

    A compare-and-set on the stored value: of concurrent confirms exactly one writes ``downloaded_at``. A lost
    race retries once the value settles, so a confirm that raced a first serve still closes the download.
    """
    while True:
        stored = _stored_backup(engine)
        if stored is None or not master_key_backup(engine, key_id).downloadable:
            return False
        text, value = stored
        if _compare_and_set(engine, text, {**value, "downloaded_at": _now()}):
            return True


@dataclass(frozen=True)
class SetupProgress:
    mode: str | None
    project_id: str | None
    demo_status: str | None
    demo_error: str | None
    completed_at: str | None
    demo_window: tuple[date, date] | None = None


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
        demo_window=_window(demo),
    )


def _window(demo: Any) -> tuple[date, date] | None:
    if not isinstance(demo, dict):
        return None
    start, end = demo.get("window_start"), demo.get("window_end")
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        return date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        return None


def demo_window(engine: Engine) -> tuple[date, date] | None:
    """The stored demo window (first day, last day), or ``None`` before the first load fixed it."""
    return _window(get_setting(engine, DEMO_KEY))


def set_demo_window(engine: Engine, start: date, end: date) -> None:
    """Record the demo window; the load status beside it is kept."""
    demo = get_setting(engine, DEMO_KEY)
    value = dict(demo) if isinstance(demo, dict) else {}
    set_setting(engine, DEMO_KEY, {**value, "window_start": start.isoformat(), "window_end": end.isoformat()})


def demo_seed(engine: Engine) -> int | None:
    """The seed of the stored demo (P22 review r1), or ``None`` before a load recorded one."""
    demo = get_setting(engine, DEMO_KEY)
    value = demo.get("seed") if isinstance(demo, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def set_demo_seed(engine: Engine, seed: int) -> None:
    """Record the demo seed beside the window; the load status is kept. The panel's load and the demo sandbox
    read it, so a demo ``mia demo --seed`` wrote keeps its own IDs (P22 review r1)."""
    demo = get_setting(engine, DEMO_KEY)
    value = dict(demo) if isinstance(demo, dict) else {}
    set_setting(engine, DEMO_KEY, {**value, "seed": seed})


def set_mode(engine: Engine, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"setup mode must be one of {', '.join(MODES)}")
    set_setting(engine, MODE_KEY, mode)


def set_project(engine: Engine, project_id: str) -> None:
    set_setting(engine, PROJECT_KEY, project_id)


def set_demo_status(engine: Engine, status: str, error: str | None = None) -> None:
    if status not in DEMO_STATUSES:
        raise ValueError(f"demo status must be one of {', '.join(DEMO_STATUSES)}")
    demo = get_setting(engine, DEMO_KEY)
    value = dict(demo) if isinstance(demo, dict) else {}
    set_setting(engine, DEMO_KEY, {**value, "status": status, "error": error})


def mark_completed(engine: Engine) -> str:
    now = _now()
    set_setting(engine, COMPLETED_KEY, now)
    return now


@dataclass(frozen=True)
class StoredSetupToken:
    """The live ``mia setup-token`` token as stored: its SHA-256 and its lifetime (P16.14)."""

    token_hash: str
    issued_at: datetime
    expires_at: datetime


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def store_setup_token(engine: Engine, token_hash: str, issued_at: datetime, expires_at: datetime) -> None:
    """Record a new setup token's hash; it replaces the previous one (one live token at a time)."""
    set_setting(
        engine,
        SETUP_TOKEN_KEY,
        {
            "hash": token_hash,
            "issued_at": issued_at.astimezone(UTC).isoformat(),
            "expires_at": expires_at.astimezone(UTC).isoformat(),
        },
    )


def stored_setup_token(engine: Engine) -> StoredSetupToken | None:
    """The stored setup token, or ``None`` when none was issued (or the value is malformed)."""
    value = get_setting(engine, SETUP_TOKEN_KEY)
    if not isinstance(value, dict) or not isinstance(value.get("hash"), str):
        return None
    issued, expires = _moment(value.get("issued_at")), _moment(value.get("expires_at"))
    if issued is None or expires is None:
        return None
    return StoredSetupToken(value["hash"], issued, expires)


def setup_completed(engine: Engine) -> bool:
    return isinstance(get_setting(engine, COMPLETED_KEY), str)
