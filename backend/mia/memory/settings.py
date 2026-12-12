# SPDX-License-Identifier: AGPL-3.0-only

"""Memory settings per project (P19.05): stored as one JSON value under ``memory.settings.<project id>`` in
the ``settings`` table of ``state.sqlite``; an absent key means the defaults.

- ``enabled`` (bool, default ``true``): with memory off, the memory tools answer ``memory_disabled`` for the
  project and ``project_overview`` omits the brief; nothing is deleted, and turning it on again serves the
  same notes.
- ``support_email`` (an e-mail address or ``null``, default ``null``): the support address the owner allows
  in notes; the personal-data screening (``mia.memory.screen``, P18.06) lets that one address through.
- ``review_every_write`` (bool, default ``false``): **Review every agent write**: every agent write to the
  project is held for the owner's review (``mia.memory.policy.held``). Panel-only (closed-list reason
  ``approval``, ADR-0052): ``memory_settings_set`` cannot change it.

Project deletion removes the key with the project's memory (``mia.state.project_deletion``, U-09).
"""

import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Connection, Engine, delete, select
from sqlalchemy.dialects.sqlite import insert

from mia.state.db import immediate
from mia.state.schema import settings
from mia.state.settings import get_setting

__all__ = [
    "KEY_PREFIX",
    "MAX_EMAIL_BYTES",
    "UNSET",
    "MemorySettings",
    "MemorySettingsError",
    "delete_settings_in",
    "load",
    "settings_key",
    "update",
]

KEY_PREFIX: Final = "memory.settings."
MAX_EMAIL_BYTES: Final = 254
_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
UNSET: Final = object()
"""``update``: leave the support address as it is."""


class MemorySettingsError(ValueError):
    """A memory setting value outside its allowed form."""

    code = "memory_settings"


@dataclass(frozen=True)
class MemorySettings:
    enabled: bool = True
    support_email: str | None = None
    review_every_write: bool = False

    @property
    def allowed_addresses(self) -> tuple[str, ...]:
        return () if self.support_email is None else (self.support_email,)


def settings_key(project_id: str) -> str:
    return f"{KEY_PREFIX}{project_id}"


def _email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if len(cleaned.encode("utf-8")) > MAX_EMAIL_BYTES or not _EMAIL.fullmatch(cleaned):
        raise MemorySettingsError(
            "memory_settings: support_email must be one e-mail address such as support@example.com"
        )
    return cleaned


def load(engine: Engine, project_id: str) -> MemorySettings:
    """The project's memory settings; an absent or unreadable value gives the defaults."""
    return _parse(get_setting(engine, settings_key(project_id)))


def _parse(stored: Any) -> MemorySettings:
    if not isinstance(stored, dict):
        return MemorySettings()
    email = stored.get("support_email")
    return MemorySettings(
        enabled=stored.get("enabled", True) is not False,
        support_email=email if isinstance(email, str) and email else None,
        review_every_write=stored.get("review_every_write", False) is True,
    )


def update(
    engine: Engine,
    project_id: str,
    *,
    enabled: bool | None = None,
    support_email: str | object | None = UNSET,
    review_every_write: bool | None = None,
) -> MemorySettings:
    """Change the given settings of one project and return them all; ``support_email=None`` clears it.

    The stored record is read and written back in one ``BEGIN IMMEDIATE`` transaction (P19 review r1): a
    change that read the record before another change committed would otherwise write its stale values of
    the settings it did not name back (an agent's e-mail change turning **Review every agent write** off)."""
    key = settings_key(project_id)
    with immediate(engine).begin() as conn:
        raw = conn.execute(select(settings.c.value).where(settings.c.key == key)).scalar_one_or_none()
        current = _parse(None if raw is None else json.loads(raw))
        changed = _changed(current, enabled, support_email, review_every_write)
        if changed != current:
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            value = {
                "enabled": changed.enabled,
                "support_email": changed.support_email,
                "review_every_write": changed.review_every_write,
            }
            stmt = insert(settings).values(key=key, value=json.dumps(value, sort_keys=True), updated_at=now)
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[settings.c.key],
                    set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
                )
            )
    return changed


def _changed(
    current: MemorySettings,
    enabled: bool | None,
    support_email: str | object | None,
    review_every_write: bool | None,
) -> MemorySettings:
    changed = current
    if enabled is not None:
        changed = replace(changed, enabled=enabled)
    if support_email is not UNSET:
        if support_email is not None and not isinstance(support_email, str):
            raise MemorySettingsError("memory_settings: support_email is a string or null")
        changed = replace(changed, support_email=_email(support_email))
    if review_every_write is not None:
        changed = replace(changed, review_every_write=review_every_write)
    return changed


def delete_settings_in(conn: Connection, project_id: str) -> None:
    """Remove the project's memory settings inside the project deletion's transaction."""
    conn.execute(delete(settings).where(settings.c.key == settings_key(project_id)))
