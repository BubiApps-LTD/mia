# SPDX-License-Identifier: AGPL-3.0-only

"""The upgrade path (P10.06, J-10, docs/operations/upgrade-diagnostics.md).

``prepare_startup`` runs before the service (and ``mia init``) opens ``state.sqlite``:

1. **Lake format.** ``lake/_format.json`` names the raw lake's ``lake_format_version``. A lake without it is
   format 1 (every lake written before P10.06) and gets the file. A lake written by a newer format is
   refused; an older one is converted one step at a time by ``CONVERTERS`` after the pre-upgrade backup.
2. **Version check.** The version that last finished a startup (``system.version`` in ``state.sqlite``), the
   state schema revision and the lake format are compared with this image. A fresh data folder, or one at
   the head revision whose version was never recorded, needs no upgrade.
3. **Pre-upgrade backup.** When the revision is behind the head, the recorded version differs or the lake
   format is older, a local backup (``mia.backup``: ``state.sqlite``, the published generation and the lake
   records) is written to ``<data dir>/backups`` before anything changes. The lake itself is never changed
   by a migration (U-04), so the local kind is enough to go back.
4. **Migrations.** ``state.sqlite`` is upgraded to the head revision (forward-only, T-05). If a migration
   fails, ``state.sqlite`` is put back from the pre-upgrade backup and ``UpgradeError`` carries the
   rollback instructions (also logged): start the previous image version on the same data folder.
5. **Record.** ``system.version`` and ``system.last_upgrade`` are written.

``models_changed`` tells the service that the warehouse models differ from the ones that built the newest
published generation (``warehouse.models``); the service then rebuilds in the background while the old
generation keeps serving, and the new generation replaces it only when it is published.

The opt-in update check (``check_for_update``) runs only when ``updates.check`` is on; its one request goes
through ``mia.connectors.base.releases`` (egress allowlist ``api.github.com``, U-05).
"""

import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine

from mia import __version__
from mia.lake.writer import FILE_MODE, FOLDER_MODE, fsync_dir, sha256_file
from mia.state.db import STATE_FILE

log = logging.getLogger(__name__)

LAKE_FORMAT_VERSION: Final = 1
"""The raw lake format this version writes. A major change to the lake layout raises it and adds a
converter from the previous format to ``CONVERTERS``."""
LAKE_FORMAT_FILE: Final = "_format.json"
IMAGE: Final = "ghcr.io/bubiapps-ltd/mia"

Converter = Callable[[Path], None]
CONVERTERS: dict[int, Converter] = {}
"""``CONVERTERS[n]`` turns a format ``n`` lake into format ``n + 1`` (adds files and records; raw data is
never overwritten, U-04). Empty while the format is 1."""

_SEMVER: Final = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


class UpgradeError(RuntimeError):
    """The data folder cannot be upgraded by this version; the message says how to go back."""


@dataclass(frozen=True)
class UpgradeReport:
    from_version: str | None
    to_version: str
    from_revision: str | None
    to_revision: str | None
    lake_format: int
    backup: Path | None
    """The pre-upgrade backup, when one was needed."""
    converted: tuple[int, ...] = ()
    """Lake formats converted away from."""

    @property
    def upgraded(self) -> bool:
        return self.backup is not None


# --- versions -----------------------------------------------------------------------------------------------


def semver_key(version: str) -> tuple[int, int, int, int, tuple[Any, ...]]:
    """A sort key for SemVer 2.0 (a pre-release sorts before its release); ``ValueError`` if malformed."""
    match = _SEMVER.match(version.strip().removeprefix("v"))
    if match is None:
        raise ValueError(f"{version!r} is not a SemVer version")
    major, minor, patch, pre = match.groups()
    if pre is None:
        return int(major), int(minor), int(patch), 1, ()
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return int(major), int(minor), int(patch), 0, parts


def is_newer(candidate: str, current: str) -> bool:
    try:
        return semver_key(candidate) > semver_key(current)
    except ValueError:
        return False


# --- lake format --------------------------------------------------------------------------------------------


def lake_format(lake: Path) -> int | None:
    """The lake's recorded format, ``None`` when the file is absent."""
    path = lake / LAKE_FORMAT_FILE
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("lake_format_version")
    except (OSError, ValueError, AttributeError):
        raise UpgradeError(f"{path} is unreadable; it must hold {{'lake_format_version': <n>}}") from None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise UpgradeError(f"{path} names no valid lake_format_version")
    return value


def write_lake_format(lake: Path, version: int = LAKE_FORMAT_VERSION) -> None:
    """Record the lake format: tmp, fsync, read-only, atomic rename. Only a converter's format bump replaces
    an existing record (the record names the format; it is not raw data)."""
    lake.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    final = lake / LAKE_FORMAT_FILE
    tmp = lake / f".{LAKE_FORMAT_FILE}.{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps({"lake_format_version": version}, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        tmp.chmod(FILE_MODE)
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(lake)


def _lake_needs(lake: Path) -> tuple[int, bool]:
    """The lake's format (1 when unrecorded) and whether it must be converted."""
    found = lake_format(lake)
    current = 1 if found is None else found
    if current > LAKE_FORMAT_VERSION:
        raise UpgradeError(
            f"the lake was written with lake_format_version {current}, newer than this version's "
            f"{LAKE_FORMAT_VERSION}: run a MIA version at least as new as the one that wrote it"
        )
    return current, current < LAKE_FORMAT_VERSION


def _convert_lake(lake: Path, start: int) -> tuple[int, ...]:
    done: list[int] = []
    for version in range(start, LAKE_FORMAT_VERSION):
        converter = CONVERTERS.get(version)
        if converter is None:
            raise UpgradeError(
                f"no converter from lake_format_version {version} to {version + 1}: upgrade through the "
                "intermediate MIA version that ships it"
            )
        converter(lake)
        write_lake_format(lake, version + 1)
        done.append(version)
    return tuple(done)


# --- state facts before the migrations ----------------------------------------------------------------------


def _read_state(path: Path) -> tuple[str | None, str | None]:
    """(revision, recorded version) of a ``state.sqlite`` without changing it."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:

        def one(sql: str, *args: str) -> Any:
            try:
                row = conn.execute(sql, args).fetchone()
            except sqlite3.Error:
                return None
            return None if row is None else row[0]

        revision = one("SELECT version_num FROM alembic_version")
        raw = one("SELECT value FROM settings WHERE key = ?", "system.version")
    finally:
        conn.close()
    version = json.loads(raw) if isinstance(raw, str) else None
    return revision, version if isinstance(version, str) else None


def rollback_instructions(previous: str | None, backup: Path | None) -> str:
    image = f"{IMAGE}:{previous}" if previous else f"{IMAGE}:<the version you ran before>"
    lines = [
        "To go back to the previous version:",
        "  1. stop this container;",
        f"  2. set the image back to {image} (compose: the image: line) and start it on the same data "
        "folder.",
    ]
    if backup is not None:
        lines.append(
            f"  The data folder is as before the upgrade (state.sqlite came back from {backup}); if it is "
            f"not, run `mia restore {backup}` with the previous image first."
        )
    lines.append("The lake was not changed; report the failed migration with `mia doctor --json`.")
    return "\n".join(lines)


def _restore_state(archive: Path, data_dir: Path) -> None:
    """Put ``state.sqlite`` back from a backup archive (checked against its recorded SHA-256)."""
    staging = data_dir / "backups" / f".rollback-{uuid.uuid4().hex}"
    staging.mkdir(mode=FOLDER_MODE, parents=True)
    try:
        with tarfile.open(archive, mode="r:*") as tar:
            manifest = json.loads(tar.extractfile("backup.json").read())  # type: ignore[union-attr]
            tar.extract(STATE_FILE, staging, filter="data")
        copy = staging / STATE_FILE
        if sha256_file(copy) != manifest["files"][STATE_FILE]["sha256"]:
            raise UpgradeError(f"{archive}: state.sqlite failed its checksum; restore it with mia restore")
        for extra in ("-wal", "-shm"):
            (data_dir / f"{STATE_FILE}{extra}").unlink(missing_ok=True)
        shutil.move(copy, data_dir / STATE_FILE)
        (data_dir / STATE_FILE).chmod(0o600)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# --- startup ------------------------------------------------------------------------------------------------


def prepare_startup(
    data_dir: Path, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> UpgradeReport:
    """Check versions, back up, convert the lake and migrate ``state.sqlite`` (module docstring)."""
    from mia.backup import BackupError, create_backup
    from mia.state.migrations import head_revision, open_state
    from mia.state.settings import LAST_UPGRADE_KEY, VERSION_KEY, set_setting

    lake = data_dir / "lake"
    state = data_dir / STATE_FILE
    lake_version, convert = _lake_needs(lake)
    head = head_revision()
    revision, recorded = _read_state(state) if state.is_file() else (None, None)
    if recorded is not None and is_newer(recorded, __version__):
        log.warning("this data folder was last run by MIA %s, newer than this %s", recorded, __version__)
    needed = state.is_file() and (
        revision != head or (recorded is not None and recorded != __version__) or convert
    )
    backup: Path | None = None
    if needed:
        try:
            backup = create_backup(data_dir, clock=clock).path
        except BackupError as exc:
            raise UpgradeError(f"the pre-upgrade backup failed, nothing was changed: {exc}") from exc
        log.info(
            "upgrade %s -> %s: pre-upgrade backup %s (state revision %s -> %s)",
            recorded or "unknown",
            __version__,
            backup,
            revision,
            head,
        )
    converted = _convert_lake(lake, lake_version) if convert else ()
    if lake_format(lake) is None:
        write_lake_format(lake)
    try:
        engine = open_state(state)
    except Exception as exc:
        if backup is not None:
            _restore_state(backup, data_dir)
        message = f"the upgrade to MIA {__version__} failed ({exc})\n"
        message += rollback_instructions(recorded, backup)
        log.error("%s", message)
        raise UpgradeError(message) from exc
    try:
        if needed or recorded != __version__:
            set_setting(engine, VERSION_KEY, __version__)
        if needed:
            set_setting(
                engine,
                LAST_UPGRADE_KEY,
                {
                    "from": recorded,
                    "to": __version__,
                    "from_revision": revision,
                    "to_revision": head,
                    "backup": backup.name if backup is not None else None,
                    "lake_converted_from": list(converted),
                    "at": clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
    finally:
        engine.dispose()
    return UpgradeReport(recorded, __version__, revision, head, LAKE_FORMAT_VERSION, backup, converted)


def models_changed(engine: Engine) -> bool:
    """A generation is published but was built by other warehouse models than this version's."""
    from mia.state.generations import GenerationStore
    from mia.state.settings import MODELS_DIGEST_KEY, get_setting
    from mia.warehouse.graph import models_digest

    if GenerationStore(engine).current() is None:
        return False
    return get_setting(engine, MODELS_DIGEST_KEY) != models_digest()


# --- the opt-in update check --------------------------------------------------------------------------------

LatestRelease = Callable[[], Awaitable[Any]]


async def check_for_update(
    engine: Engine,
    *,
    fetch: LatestRelease | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    every: timedelta | None = None,
) -> dict[str, Any] | None:
    """Ask for the newest release when ``updates.check`` is on and record the answer in
    ``updates.latest``; ``None`` (no request at all) when it is off (U-05) or, with ``every``, when the
    last answer is younger than that."""
    from mia.state.settings import UPDATE_LATEST_KEY, get_setting, set_setting, update_check_enabled

    if not update_check_enabled(engine):
        return None
    last = get_setting(engine, UPDATE_LATEST_KEY)
    if every is not None and isinstance(last, dict) and isinstance(last.get("checked_at"), str):
        try:
            then = datetime.strptime(last["checked_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        except ValueError:
            then = None
        if then is not None and clock() - then < every:
            return None
    if fetch is None:
        from mia.connectors.base.releases import latest_release

        fetch = latest_release
    from mia.connectors.base.releases import ReleaseCheckError

    checked = clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        release = await fetch()
    except ReleaseCheckError as exc:
        answer: dict[str, Any] = {"checked_at": checked, "error": str(exc)}
    else:
        answer = {
            "checked_at": checked,
            "version": release.version,
            "url": release.url,
            "newer": is_newer(release.version, __version__),
        }
    set_setting(engine, UPDATE_LATEST_KEY, answer)
    return answer


__all__ = [
    "CONVERTERS",
    "LAKE_FORMAT_FILE",
    "LAKE_FORMAT_VERSION",
    "UpgradeError",
    "UpgradeReport",
    "check_for_update",
    "is_newer",
    "lake_format",
    "models_changed",
    "prepare_startup",
    "rollback_instructions",
    "semver_key",
    "write_lake_format",
]
