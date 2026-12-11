# SPDX-License-Identifier: AGPL-3.0-only

"""Settings in the ``settings`` table of ``state.sqlite`` (P1.15).

- ``lake.compaction`` (bool, default ``true``): the daily lake maintenance merges the files of closed
  months into one file per month (V-08: compaction is on by default).
- ``retention.deep_mode_months`` (int >= 1, default 25): deep mode Firebase events older than this many
  months are deleted, whole months only, and every deletion is logged (V-01 retention exception). The
  panel's retention setting (P2.09) writes this key.
- ``server.public_url`` (``https://host[:port]``, default absent): the address remote agents use; the MCP
  Host/Origin validation admits it (P3.01, S-09).
- ``backup.keep`` (int 1-90, default 7): how many daily local backups ``<data dir>/backups`` keeps; written by
  the panel's Settings page (P2.09), read by the backup job (P10.05).
- ``updates.check`` (bool, default ``false``): the opt-in update check (P2.09); off by default, and with it
  off MIA makes no request for it (U-05).
- ``updates.latest``, ``system.version``, ``system.last_upgrade``, ``warehouse.models``: written by MIA
  itself (P10.06 upgrade path), never by the panel.
- ``pulls.backfilled.<connection id>`` (stream → bound parts): the RevenueCat projects and GA4 properties
  whose history backfill the app's pulls queued (P11 review r1); written by MIA itself, never by the panel.
- ``pulls.backfill_owed.<connection id>`` (stream → ``[start, end, job id]``): backfill chunks that ran while
  a part was bound and are queued again once that run ends (P11 review r2); written by MIA itself.
- ``connections.credential_fields.<connection id>`` (sorted list of names): the fields of the connection's
  saved read credential that hold a value, never a value (P11.52, U-08); the scheduler's ``plannable``
  hook reads them. Written by MIA itself, never by the panel's settings.
- ``connections.identity_salt`` (hex): the per-install salt of ``connections.identity_hash``, the duplicate
  connection guard's fingerprint (P11.49, ``mia.state.identity``). Written by MIA itself, never by the panel.
- ``oauth.dcr`` (bool, default ``false``): OAuth Dynamic Client Registration (RFC 7591, P10.02) at
  ``/oauth/register``; off by default (CIMD and pre-registration are the registration paths, ADR-0018).
- ``scheduler.max_concurrency`` (int 2-32, default 6) and ``scheduler.max_background`` (int >= 1 and below
  ``max_concurrency``, default 4): how many jobs the writer's scheduler runs at once, and how many of them may
  be above priority PULL (gap fills, maintenance, backfill), so the rest stay free for "Sync now" and
  scheduled pulls (P11.36). Not in the panel; an invalid stored pair falls back to the defaults.
- ``repos.read_deny`` (list of glob patterns, default empty): the owner's additions to the repo read deny list
  (P8.03, S-04). They extend the built-in list in ``mia.repos.read``; they can never remove an entry from it.

Values are JSON text; an absent key means the default.
"""

import json
import re
import secrets
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlsplit

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import settings

COMPACTION_KEY: Final = "lake.compaction"
DEEP_MODE_RETENTION_KEY: Final = "retention.deep_mode_months"
DEFAULT_COMPACTION: Final = True
DEFAULT_DEEP_MODE_RETENTION_MONTHS: Final = 25


class SettingError(ValueError):
    """A setting value outside its allowed range."""


def get_setting(engine: Engine, key: str) -> Any | None:
    with engine.connect() as conn:
        value = conn.execute(select(settings.c.value).where(settings.c.key == key)).scalar_one_or_none()
    return None if value is None else json.loads(value)


def set_setting(engine: Engine, key: str, value: Any) -> None:
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stmt = insert(settings).values(key=key, value=json.dumps(value, sort_keys=True), updated_at=now)
    with engine.begin() as conn:
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[settings.c.key],
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            )
        )


def _compare_and_set(engine: Engine, key: str, raw: str | None, value: Any) -> bool:
    """Store ``value`` only if the stored text is still ``raw`` (``None``: still absent); True if stored."""
    text = json.dumps(value, sort_keys=True)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with engine.begin() as conn:
        if raw is None:
            stmt = insert(settings).values(key=key, value=text, updated_at=now)
            done = conn.execute(stmt.on_conflict_do_nothing(index_elements=[settings.c.key]))
        else:
            done = conn.execute(
                update(settings)
                .where(settings.c.key == key, settings.c.value == raw)
                .values(value=text, updated_at=now)
            )
    return bool(done.rowcount == 1)


def _raw_setting(engine: Engine, key: str) -> str | None:
    with engine.connect() as conn:
        value: str | None = conn.execute(
            select(settings.c.value).where(settings.c.key == key)
        ).scalar_one_or_none()
    return value


def raise_setting(
    engine: Engine, key: str, wanted: int, current: Callable[[Any | None], int]
) -> tuple[int, bool]:
    """Store ``wanted`` only while it is still more than the stored number (P17 review r1: an agent's safe
    raise never lands as a reduction after the human raised it further meanwhile). Compare-and-set on the
    stored text; returns the number stored afterwards and whether this call wrote it."""
    while True:
        raw = _raw_setting(engine, key)
        now_value = current(None if raw is None else json.loads(raw))
        if wanted <= now_value:
            return now_value, False
        if _compare_and_set(engine, key, raw, wanted):
            return wanted, True


def compaction_enabled(engine: Engine) -> bool:
    value = get_setting(engine, COMPACTION_KEY)
    return DEFAULT_COMPACTION if value is None else bool(value)


def set_compaction_enabled(engine: Engine, enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise SettingError(f"{COMPACTION_KEY} must be true or false, got {enabled!r}")
    set_setting(engine, COMPACTION_KEY, enabled)


BACKUP_KEEP_KEY: Final = "backup.keep"
DEFAULT_BACKUP_KEEP: Final = 7
MAX_BACKUP_KEEP: Final = 90


def _keep(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_BACKUP_KEEP:
        raise SettingError(
            f"{BACKUP_KEEP_KEY} must be a whole number from 1 to {MAX_BACKUP_KEEP}, got {value!r}"
        )
    return value


def backup_keep(engine: Engine) -> int:
    value = get_setting(engine, BACKUP_KEEP_KEY)
    return DEFAULT_BACKUP_KEEP if value is None else _keep(value)


def set_backup_keep(engine: Engine, keep: int) -> None:
    set_setting(engine, BACKUP_KEEP_KEY, _keep(keep))


def raise_backup_keep(engine: Engine, keep: int) -> tuple[int, bool]:
    """Keep ``keep`` backups only if that is still more than kept now (``raise_setting``)."""
    return raise_setting(
        engine, BACKUP_KEEP_KEY, _keep(keep), lambda v: DEFAULT_BACKUP_KEEP if v is None else _keep(v)
    )


UPDATE_CHECK_KEY: Final = "updates.check"
UPDATE_LATEST_KEY: Final = "updates.latest"
"""The last answer of the update check (P10.06): ``{"version", "url", "newer", "checked_at"}`` or
``{"error", "checked_at"}``."""
VERSION_KEY: Final = "system.version"
"""The MIA version that last finished a startup on this data folder (P10.06 upgrade path)."""
LAST_UPGRADE_KEY: Final = "system.last_upgrade"
"""The last version change at startup: from, to, revisions, the pre-upgrade backup (P10.06)."""
MODELS_DIGEST_KEY: Final = "warehouse.models"
"""SHA-256 of the warehouse models that built the newest published generation (P10.06)."""


def update_check_enabled(engine: Engine) -> bool:
    """The opt-in update check; off unless the owner turned it on (U-05: no request by default)."""
    return get_setting(engine, UPDATE_CHECK_KEY) is True


def set_update_check_enabled(engine: Engine, enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise SettingError(f"{UPDATE_CHECK_KEY} must be true or false, got {enabled!r}")
    set_setting(engine, UPDATE_CHECK_KEY, enabled)


OAUTH_DCR_KEY: Final = "oauth.dcr"


def oauth_dcr_enabled(engine: Engine) -> bool:
    """Dynamic Client Registration (RFC 7591) is an opt-in for compatibility; off unless turned on."""
    return get_setting(engine, OAUTH_DCR_KEY) is True


def set_oauth_dcr_enabled(engine: Engine, enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise SettingError(f"{OAUTH_DCR_KEY} must be true or false, got {enabled!r}")
    set_setting(engine, OAUTH_DCR_KEY, enabled)


def _months(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SettingError(f"{DEEP_MODE_RETENTION_KEY} must be a whole number of months >= 1, got {value!r}")
    return value


def deep_mode_retention_months(engine: Engine) -> int:
    value = get_setting(engine, DEEP_MODE_RETENTION_KEY)
    return DEFAULT_DEEP_MODE_RETENTION_MONTHS if value is None else _months(value)


def set_deep_mode_retention_months(engine: Engine, months: int) -> None:
    set_setting(engine, DEEP_MODE_RETENTION_KEY, _months(months))


def raise_deep_mode_retention_months(engine: Engine, months: int) -> tuple[int, bool]:
    """Keep deep mode events ``months`` only if that is still longer than now (``raise_setting``)."""
    return raise_setting(
        engine,
        DEEP_MODE_RETENTION_KEY,
        _months(months),
        lambda v: DEFAULT_DEEP_MODE_RETENTION_MONTHS if v is None else _months(v),
    )


# The public URL (panel Settings, docs/architecture/overview.md): the address a remote agent reaches MIA at.
# The MCP Host/Origin validation admits its host next to the loopback hosts (P3.01). Remote access is HTTPS
# only (S-09), so an http:// value is refused. Absent means local use only.
PUBLIC_URL_KEY: Final = "server.public_url"


def normalize_public_url(value: str) -> str:
    """Return ``https://host[:port]`` for a valid public URL, else raise ``SettingError``.

    Only the origin is kept: no user info, query, fragment or path other than ``/`` (MIA serves ``/mcp`` and
    the panel at the root of its address). The host is lowercased; port 443 is dropped.
    """
    if not isinstance(value, str):
        raise SettingError(f"{PUBLIC_URL_KEY} must be a string, got {type(value).__name__}")
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError as exc:
        raise SettingError(f"{PUBLIC_URL_KEY} is not a valid URL: {exc}") from None
    if parts.scheme.lower() != "https":
        raise SettingError(f"{PUBLIC_URL_KEY} must use https:// (S-09: remote access is HTTPS only)")
    host = parts.hostname
    if not host:
        raise SettingError(f"{PUBLIC_URL_KEY} has no host")
    if parts.username is not None or parts.password is not None:
        raise SettingError(f"{PUBLIC_URL_KEY} must not carry user info")
    if parts.query or parts.fragment or parts.path not in ("", "/"):
        raise SettingError(f"{PUBLIC_URL_KEY} must be an origin only (no path, query or fragment)")
    name = f"[{host}]" if ":" in host else host
    return f"https://{name}" if port in (None, 443) else f"https://{name}:{port}"


def public_url(engine: Engine) -> str | None:
    value = get_setting(engine, PUBLIC_URL_KEY)
    return None if value is None else normalize_public_url(value)


def set_public_url(engine: Engine, value: str | None) -> None:
    """Store the normalized public URL, or clear it (``None``: local use only)."""
    if value is None:
        with engine.begin() as conn:
            conn.execute(delete(settings).where(settings.c.key == PUBLIC_URL_KEY))
        return
    set_setting(engine, PUBLIC_URL_KEY, normalize_public_url(value))


# The consistent-hash key of the MCP exposure policy (P3.09, S-10, docs/mcp/sandbox.md). Created once, on
# first use, by whichever caller gets there first (insert-or-ignore, then read back).
MCP_HASH_KEY: Final = "mcp.hash_key"
_HASH_KEY_SHAPE: Final = re.compile(r"[0-9a-f]{64}")


def mcp_hash_key(engine: Engine) -> str:
    """The installation's MCP hash key; created the first time it is asked for."""
    value = get_setting(engine, MCP_HASH_KEY)
    if isinstance(value, str) and _HASH_KEY_SHAPE.fullmatch(value):
        return value
    if value is not None:
        raise SettingError(f"{MCP_HASH_KEY} is malformed")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stmt = insert(settings).values(key=MCP_HASH_KEY, value=json.dumps(secrets.token_hex(32)), updated_at=now)
    with engine.begin() as conn:
        conn.execute(stmt.on_conflict_do_nothing(index_elements=[settings.c.key]))
    return mcp_hash_key(engine)


# P8.03 (S-04): the owner's additions to the repo read deny list. A pattern without "/" matches a file or
# folder name at any depth, one with "/" the repo-relative path; matching ignores case.
READ_DENY_KEY: Final = "repos.read_deny"
MAX_READ_DENY: Final = 100
MAX_READ_DENY_CHARS: Final = 200


def normalize_read_deny(patterns: object) -> list[str]:
    """Sorted, unique, non-empty glob patterns without control characters, ``..`` or a leading ``/``."""
    if not isinstance(patterns, list | tuple):
        raise SettingError(f"{READ_DENY_KEY} must be a list of glob patterns")
    out: set[str] = set()
    for raw in patterns:
        if not isinstance(raw, str):
            raise SettingError(f"{READ_DENY_KEY} entries must be text")
        text = raw.strip().strip("/") if raw.strip() != "/" else ""
        if not text:
            continue
        if len(text) > MAX_READ_DENY_CHARS or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            raise SettingError(
                f"{READ_DENY_KEY} entries are at most {MAX_READ_DENY_CHARS} printable characters"
            )
        if "\\" in text or ".." in text.split("/"):
            raise SettingError(f"{READ_DENY_KEY} entries use / as separator and no '..'")
        out.add(text)
    if len(out) > MAX_READ_DENY:
        raise SettingError(f"at most {MAX_READ_DENY} {READ_DENY_KEY} entries")
    return sorted(out)


def read_deny(engine: Engine) -> list[str]:
    value = get_setting(engine, READ_DENY_KEY)
    return [] if value is None else normalize_read_deny(value)


def set_read_deny(engine: Engine, patterns: object) -> list[str]:
    value = normalize_read_deny(patterns)
    set_setting(engine, READ_DENY_KEY, value)
    return value


def add_read_deny_patterns(engine: Engine, patterns: Iterable[str]) -> tuple[list[str], list[str]]:
    """Add ``patterns`` to the stored additions, never dropping one another writer added meanwhile.

    A compare-and-set on the stored text (P17 review r1, S-04): the write lands only if the list is still
    the one read, otherwise the list is read again and the addition retried. Returns ``(before, after)``.
    Raises ``SettingError`` for a malformed pattern or too many; nothing is stored then."""
    wanted = list(patterns)
    while True:
        raw = _raw_setting(engine, READ_DENY_KEY)
        before = [] if raw is None else normalize_read_deny(json.loads(raw))
        after = normalize_read_deny([*before, *wanted])
        if after == before or _compare_and_set(engine, READ_DENY_KEY, raw, after):
            return before, after


MAX_CONCURRENCY_KEY: Final = "scheduler.max_concurrency"
MAX_BACKGROUND_KEY: Final = "scheduler.max_background"
DEFAULT_MAX_CONCURRENCY: Final = 6
DEFAULT_MAX_BACKGROUND: Final = 4


def dispatch_limits(engine: Engine) -> tuple[int, int]:
    """``(max_concurrency, max_background)`` of the scheduler (P11.36); the defaults unless a valid pair is
    stored (at least one slot always stays free for the incremental lane)."""
    total = get_setting(engine, MAX_CONCURRENCY_KEY)
    background = get_setting(engine, MAX_BACKGROUND_KEY)
    total = DEFAULT_MAX_CONCURRENCY if total is None else total
    background = DEFAULT_MAX_BACKGROUND if background is None else background
    if (
        isinstance(total, bool)
        or isinstance(background, bool)
        or not isinstance(total, int)
        or not isinstance(background, int)
        or not 2 <= total <= 32
        or not 1 <= background < total
    ):
        return DEFAULT_MAX_CONCURRENCY, DEFAULT_MAX_BACKGROUND
    return total, background
