# SPDX-License-Identifier: AGPL-3.0-only

"""Backup and restore of a data folder (P10.05, docs/operations/backup-restore.md).

**Snapshot at a generation boundary.** ``create_backup`` takes the writer barrier exclusive
(``mia.lake.barrier``) for a short step: an online SQLite backup of ``state.sqlite``, a hard link of the
generation file the ``current_generation`` pointer of that copy names, a copy of every lake record
(``lake/_manifest``, ``lake/_retention``) and a hard link of every lake file a record lists, plus the erasure
suppression list and the erasures pulls owe (``erasure/pending.json``), the list first (P17.37, P17 review
r1): a pull owes an id before it lists it, so the archive never holds an id a pull listed without its debt.
The backup takes no erasure folder lock:
it would wait for the barrier holding it, against a restore that merges the files under the barrier and an
event-loop pull that merges ``pending.json``. No pull or generation is published
and no lake file is deleted meanwhile; afterwards the hard links pin the files, so hashing and archiving run
while the writer goes on. The staging folder is
``<data dir>/backups/.staging-<id>`` (same file system, removed at the end).

**Archive.** One uncompressed tar (the Parquet and DuckDB files are compressed already) written to a
partial file of its own (``.mia-backup-<id>.partial``) and published only when complete, by a hard link
that claims the name atomically and never overwrites: two backups of one UTC second get
``mia-backup-<stamp>.tar`` and ``mia-backup-<stamp>-1.tar``. ``backup.json`` names the format, the MIA
version, the state schema revision, the generation, a digest of the warehouse models, the master key ids
the vault records need (the key itself is never included) and the SHA-256 of every member; ``lake_files``
holds the SHA-256 of every live lake file, so a backup without the lake can be checked against the lake it
is restored onto.

Three kinds:

- **local** (``mia backup`` without ``--out``, and the daily job): ``state.sqlite``, the generation and the
  lake records, without the Parquet files, in ``<data dir>/backups``; the newest ``backup.keep`` (default 7)
  are kept, and besides them the pre-upgrade backup the last upgrade names (the rollback needs it).
  Metadata recovery on the same disk.
- **full** (``mia backup --out FILE``): also every listed lake file; restores onto an empty volume.
- **incremental** (``mia backup --out DIR``, a folder on another disk or a mounted remote: NFS, SSHFS, an
  rclone mount of S3/B2, or a folder the user syncs with rsync): the lake files are copied into
  ``DIR/lake`` only when missing there (checked by SHA-256), then a local-kind archive goes to ``DIR``.

**Restore** (``restore_backup``; the service must be stopped: the restore holds the data folder's service
lock, ``mia.datadir.service_stopped``, exclusive for its whole run, and the running service holds it
shared, so a restore is refused while the service runs): the archive is extracted to
``<data dir>/backups/.restore-<id>`` and checked (format, every member's SHA-256, ``PRAGMA
integrity_check`` of ``state.sqlite``, and every live lake file of the union of the backup's and the target
lake's records present with its recorded SHA-256), and the extracted ``state.sqlite`` is upgraded to this
version's head revision in the staging folder: a copy this version cannot open (a revision it does not
know, written by a newer MIA) is refused there. Nothing changes before both pass. Then, under the barrier:
lake files and records missing from the data folder are added (raw data is never deleted or overwritten,
U-04; a restore of an older lake brings back no record a newer one replaced), ``state.sqlite`` is replaced
by the upgraded copy, the generation is put back and copied to ``mia.duckdb``. Afterwards a generation
that is missing, unreadable or reads lake files that are not there is rebuilt from the lake and published
(``mia rebuild-warehouse``), and the erasure suppression list and the erasures pulls owe
(``erasure/pending.json``, P17 review r2) each become the union of the current and the backup's before
``reapply_suppression`` erases the suppressed people again, following the owed ids' lake links too.
"""

import json
import os
import re
import shutil
import sqlite3
import tarfile
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

from mia import __version__
from mia.datadir import LAYOUT, WAREHOUSE_FILE, ServiceRunningError, service_stopped
from mia.lake.barrier import DEFAULT_TIMEOUT, building, exclusive
from mia.lake.manifest import MANIFEST_DIR, RETENTION_DIR, LakeIndex
from mia.lake.suppression import (
    ERASURE_DIR,
    PENDING_FILE,
    SUPPRESSION_FILE,
    add_pending,
    add_suppression,
)
from mia.lake.writer import FILE_MODE, FOLDER_MODE, fsync_dir, sha256_file
from mia.state.db import STATE_FILE
from mia.state.generations import PUBLISHED_DIR, generation_file
from mia.state.settings import LAST_UPGRADE_KEY
from mia.upgrade import LAKE_FORMAT_FILE, LAKE_FORMAT_VERSION, lake_format
from mia.warehouse.graph import models_digest

BACKUPS_DIR: Final = "backups"
FORMAT: Final = "mia-backup"
FORMAT_VERSION: Final = 1
MANIFEST_NAME: Final = "backup.json"
DAILY_BACKUP_INTERVAL: Final = timedelta(hours=24)
"""How old the newest local backup is before ``daily_backup`` takes the next (P10.05); the Settings page's
``next_after`` adds it to the newest backup's time (P24.39)."""
NAME_PATTERN: Final = re.compile(r"^mia-backup-\d{8}T\d{6}Z(?:-\d+)?\.tar$")
_RECORD_DIRS: Final = (MANIFEST_DIR, RETENTION_DIR)
_STAMP: Final = "%Y%m%dT%H%M%SZ"
_PAX: Final = tarfile.PAX_FORMAT

Kind = Literal["local", "full"]


class BackupError(RuntimeError):
    """A backup could not be taken or a restore was refused; nothing in the data folder changed."""


@dataclass(frozen=True)
class BackupResult:
    path: Path
    kind: Kind
    generation: int | None
    lake_files: int
    """Live lake files the backup's records list."""
    copied_lake_files: int = 0
    """Lake files copied into an incremental target (0 for the other kinds)."""
    master_key_ids: tuple[str, ...] = ()
    size_bytes: int = 0


@dataclass(frozen=True)
class RestoreResult:
    archive: Path
    generation: int | None
    lake_files_added: int
    rebuilt: bool
    """True when the generation was missing or unusable and the warehouse was rebuilt from the lake."""
    suppressed_again: int
    """Lake rows ``reapply_suppression`` erased again (people erased after or before the backup)."""
    master_key_ids: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default=())


# --- helpers ------------------------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _link_or_copy(src: Path, dst: Path) -> None:
    """Pin ``src`` by a hard link (a copy when the file system refuses links)."""
    dst.parent.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _copy_committed(src: Path, dst: Path) -> None:
    """Copy into the lake the way the lake writer commits: tmp, fsync, read-only, rename."""
    dst.parent.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp")
    try:
        shutil.copyfile(src, tmp)
        with tmp.open("rb") as fh:
            os.fsync(fh.fileno())
        os.chmod(tmp, FILE_MODE)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(dst.parent)


def _records(lake: Path) -> list[Path]:
    """Every committed lake record (hidden temporaries excluded)."""
    found: list[Path] = []
    for name in _RECORD_DIRS:
        root = lake / name
        if root.is_dir():
            found += [p for p in root.rglob("*.json") if p.is_file() and not p.name.startswith(".")]
    fmt = lake / LAKE_FORMAT_FILE  # P10.06: the lake's lake_format_version travels with its records
    if fmt.is_file():
        found.append(fmt)
    return sorted(found)


def _merged_index(*lakes: Path) -> LakeIndex:
    """The index of the union of the records of ``lakes`` (records are write-once, names unique)."""
    parts = [LakeIndex.read(lake) for lake in lakes if lake.is_dir()]
    if not parts:
        return LakeIndex(lakes[0], ())
    seen_pulls = {p.pull_id: p for part in parts for p in part.pulls}
    seen_compactions = {c.compaction_id: c for part in parts for c in part.compactions}
    seen_retentions = {r.retention_id: r for part in parts for r in part.retentions}
    seen_erasures = {e.erasure_id: e for part in parts for e in part.erasures}
    return LakeIndex(
        lakes[0],
        tuple(sorted(seen_pulls.values(), key=lambda r: (r.pulled_at, r.pull_id))),
        tuple(sorted(seen_compactions.values(), key=lambda c: (c.compacted_at, c.compaction_id))),
        tuple(sorted(seen_retentions.values(), key=lambda r: (r.at, r.retention_id))),
        tuple(sorted(seen_erasures.values(), key=lambda e: (e.at, e.erasure_id))),
    )


def _state_facts(path: Path) -> tuple[int | None, str | None, tuple[str, ...]]:
    """The current generation, the schema revision and the master key ids of a ``state.sqlite`` copy."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:

        def one(sql: str) -> Any:
            try:
                row = conn.execute(sql).fetchone()
            except sqlite3.Error:
                return None
            return None if row is None else row[0]

        generation = one("SELECT n FROM current_generation WHERE id = 1")
        revision = one("SELECT version_num FROM alembic_version")
        try:
            keys = tuple(r[0] for r in conn.execute("SELECT DISTINCT key_id FROM vault_records ORDER BY 1"))
        except sqlite3.Error:
            keys = ()
    finally:
        conn.close()
    return (None if generation is None else int(generation)), revision, keys


def _online_backup(source: Path, target: Path) -> None:
    """SQLite's online backup API: a consistent copy while other connections write."""
    target.parent.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode = DELETE")  # one self-contained file, no -wal next to it
        finally:
            dst.close()
    finally:
        src.close()
    os.chmod(target, 0o600)


def _archive_names(folder: Path, moment: datetime) -> Iterator[Path]:
    """``mia-backup-<stamp>.tar``, then ``-1``, ``-2``, ... (two backups can share a UTC second)."""
    base = f"mia-backup-{moment.astimezone(UTC).strftime(_STAMP)}"
    yield folder / f"{base}.tar"
    n = 1
    while True:
        yield folder / f"{base}-{n}.tar"
        n += 1


def _publish(partial: Path, candidates: Iterable[Path]) -> Path | None:
    """Give the complete ``partial`` the first free name of ``candidates`` (None: every name is taken).

    A hard link claims a name atomically and fails when it exists, so an archive is never overwritten and
    two backups of one UTC second never end up under one name. A file system without hard links (some FUSE
    mounts) falls back to a rename after an existence check: only that name check is not atomic there.
    """
    for candidate in candidates:
        try:
            os.link(partial, candidate)
        except FileExistsError:
            continue
        except OSError:
            if candidate.exists():
                continue
            os.rename(partial, candidate)
        fsync_dir(candidate.parent)
        return candidate
    return None


def _write_tar(staging: Path, candidates: Iterable[Path], folder: Path, manifest: dict[str, Any]) -> Path:
    """Write the archive to a partial file of this call alone, then publish it complete (``_publish``)."""
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    partial = folder / f".mia-backup-{uuid.uuid4().hex}.partial"  # one writer per partial file
    (staging / MANIFEST_NAME).write_text(json.dumps(manifest, sort_keys=True, indent=1), encoding="utf-8")
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w", format=_PAX) as tar:
            tar.add(staging / MANIFEST_NAME, arcname=MANIFEST_NAME)
            for rel in sorted(manifest["files"]):
                tar.add(staging / rel, arcname=rel, recursive=False)
            tar.close()
            raw.flush()
            os.fsync(raw.fileno())
        published = _publish(partial, candidates)
    finally:
        partial.unlink(missing_ok=True)
    if published is None:
        raise BackupError("the archive name was taken meanwhile; backups are never overwritten")
    return published


# --- backup -------------------------------------------------------------------------------------------------


def create_backup(
    data_dir: Path,
    out: Path | None = None,
    *,
    clock: Callable[[], datetime] = _now,
    timeout: float = DEFAULT_TIMEOUT,
) -> BackupResult:
    """Take a backup (module docstring). ``out``: None = local, a folder = incremental, else a full file."""
    state = data_dir / STATE_FILE
    if not state.is_file():
        raise BackupError(f"{state} does not exist: nothing to back up (run mia init first)")
    moment = clock()
    incremental = out is not None and out.is_dir()
    kind: Kind = "full" if out is not None and not incremental else "local"
    folder = data_dir / BACKUPS_DIR if out is None else (out if incremental else out.parent)
    candidates: Iterable[Path]
    if out is not None and not incremental:
        if out.exists():
            raise BackupError(f"{out} already exists; backups are never overwritten")
        candidates = (out,)
    else:
        candidates = _archive_names(folder, moment)
    staging = data_dir / BACKUPS_DIR / f".staging-{uuid.uuid4().hex}"
    staging.mkdir(mode=FOLDER_MODE, parents=True)
    lake = data_dir / "lake"
    try:
        with exclusive(data_dir, timeout=timeout):
            _online_backup(state, staging / STATE_FILE)
            generation, _, _ = _state_facts(staging / STATE_FILE)
            if generation is not None:
                gen = data_dir / PUBLISHED_DIR / generation_file(generation)
                if gen.is_file():
                    _link_or_copy(gen, staging / PUBLISHED_DIR / gen.name)
            for record in _records(lake):
                _link_or_copy(record, staging / "lake" / record.relative_to(lake))
            index = LakeIndex.read(lake)
            live = {f.path: f for f in index.live_files()}
            pinned = sorted(index.listed_paths() if kind == "full" or incremental else ())
            for rel in pinned:
                path = lake / rel
                if path.is_file():
                    _link_or_copy(path, staging / "lake" / rel)
            # the erasures a pull owes too (P17 review r2), linked after the list (module docstring): a pull
            # owes an id (pending.json) before it lists it, so a pull between the two links leaves the
            # archive with the id owed but not listed, never listed but not owed (P17.37); no erasure folder
            # lock is held, so a restore or a pull merging the files never waits for this backup (r1). The
            # order alone keeps the pair consistent, so it holds also when erasure/ appears meanwhile (P17.43)
            for name in (SUPPRESSION_FILE, PENDING_FILE):
                held = data_dir / ERASURE_DIR / name
                if held.is_file():
                    _link_or_copy(held, staging / ERASURE_DIR / name)
        # The barrier is released: the hard links pin every file; the slow part runs beside the writer.
        copied = 0
        if incremental and out is not None:
            for rel in pinned:
                src = staging / "lake" / rel
                if not src.is_file():
                    continue
                dst = out / "lake" / rel
                if dst.is_file() and sha256_file(dst) == sha256_file(src):
                    continue
                _copy_committed(src, dst)
                copied += 1
            for rel in pinned:  # the incremental archive holds the records, the lake stays in DIR/lake
                (staging / "lake" / rel).unlink(missing_ok=True)
        _, revision, keys = _state_facts(staging / STATE_FILE)
        files = {
            p.relative_to(staging).as_posix(): {"sha256": sha256_file(p), "bytes": p.stat().st_size}
            for p in sorted(staging.rglob("*"))
            if p.is_file() and p.name != MANIFEST_NAME
        }
        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "kind": kind,
            "lake": "included" if kind == "full" else ("incremental" if incremental else "data folder"),
            "created_at": moment.astimezone(UTC).isoformat(),
            "mia_version": __version__,
            "state_revision": revision,
            "models": models_digest(),
            "lake_format_version": lake_format(lake) or 1,
            "generation": generation,
            "master_key_ids": list(keys),
            "files": files,
            "lake_files": {rel: f.sha256 for rel, f in sorted(live.items())},
        }
        target = _write_tar(staging, candidates, folder, manifest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return BackupResult(target, kind, generation, len(live), copied, keys, target.stat().st_size)


def local_backups(data_dir: Path) -> list[Path]:
    """The archives in ``<data dir>/backups``, newest first."""
    folder = data_dir / BACKUPS_DIR
    if not folder.is_dir():
        return []
    found = [p for p in folder.iterdir() if p.is_file() and NAME_PATTERN.match(p.name)]
    return sorted(found, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def rollback_backup(data_dir: Path) -> str | None:
    """The name of the pre-upgrade backup the last upgrade recorded (``system.last_upgrade``): the archive
    the upgrade rollback restores with the previous image (docs/operations/upgrade-diagnostics.md)."""
    path = data_dir / STATE_FILE
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (LAST_UPGRADE_KEY,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    try:
        value = json.loads(row[0]) if row is not None and isinstance(row[0], str) else None
    except ValueError:
        return None
    name = value.get("backup") if isinstance(value, dict) else None
    return name if isinstance(name, str) else None


def prune_local(data_dir: Path, keep: int) -> list[Path]:
    """Delete the local archives beyond the newest ``keep``; the pre-upgrade backup the last upgrade names
    (``rollback_backup``) is kept besides them, so the documented rollback can still restore it."""
    if keep < 1:
        raise ValueError("keep at least one backup")
    protected = rollback_backup(data_dir)
    doomed = [p for p in local_backups(data_dir)[keep:] if p.name != protected]
    for path in doomed:
        path.unlink(missing_ok=True)
    return doomed


def daily_backup(
    data_dir: Path,
    *,
    clock: Callable[[], datetime] = _now,
    interval_hours: float = DAILY_BACKUP_INTERVAL.total_seconds() / 3600,
) -> BackupResult | None:
    """The daily job: a local backup when the newest is older than a day, then prune to ``backup.keep``."""
    from mia.state import open_state, state_path
    from mia.state.settings import backup_keep

    newest = local_backups(data_dir)
    now = clock()
    if newest:
        age = now.timestamp() - newest[0].stat().st_mtime
        if age < interval_hours * 3600:
            return None
    result = create_backup(data_dir, clock=lambda: now)
    engine = open_state(state_path(data_dir))
    try:
        keep = backup_keep(engine)
    finally:
        engine.dispose()
    prune_local(data_dir, keep)
    return result


# --- restore ------------------------------------------------------------------------------------------------


def _resolve_source(source: Path, lake_from: Path | None) -> tuple[Path, Path | None]:
    """The archive and the folder holding the backup's lake files (None: the archive or the data folder)."""
    if source.is_dir():
        archives = sorted(
            (p for p in source.iterdir() if p.is_file() and NAME_PATTERN.match(p.name)),
            key=lambda p: p.name,
            reverse=True,
        )
        if not archives:
            raise BackupError(f"{source} holds no mia-backup-*.tar archive")
        lake = lake_from or (source / "lake" if (source / "lake").is_dir() else None)
        return archives[0], lake
    if not source.is_file():
        raise BackupError(f"{source} does not exist")
    return source, lake_from


def _safe_member(name: str) -> bool:
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts and bool(path.parts)


def _extract(archive: Path, staging: Path) -> dict[str, Any]:
    try:
        with tarfile.open(archive, mode="r:*") as tar:
            members = tar.getmembers()
            for member in members:
                if not (member.isfile() or member.isdir()) or not _safe_member(member.name):
                    raise BackupError(f"{archive.name}: unexpected member {member.name!r}; not a MIA backup")
            tar.extractall(staging, filter="data")
    except (tarfile.TarError, EOFError) as exc:
        raise BackupError(f"{archive.name} is not a readable backup archive ({type(exc).__name__})") from None
    path = staging / MANIFEST_NAME
    if not path.is_file():
        raise BackupError(f"{archive.name} has no {MANIFEST_NAME}; not a MIA backup")
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
        raise BackupError(f"{archive.name}: unsupported backup format {manifest.get('format_version')!r}")
    lake_version = manifest.get("lake_format_version", 1)
    if not isinstance(lake_version, int) or lake_version > LAKE_FORMAT_VERSION:
        raise BackupError(
            f"{archive.name}: its lake has lake_format_version {lake_version!r}, newer than this version's "
            f"{LAKE_FORMAT_VERSION}; restore it with a MIA version at least as new as the one that wrote it"
        )
    return manifest


def _check(staging: Path, manifest: dict[str, Any], lake_sources: Iterable[Path]) -> bool:
    """The integrity check; raises ``BackupError``. Returns whether the generation file is intact.

    A damaged or missing generation does not stop the restore: the warehouse is rebuilt from the lake.
    """
    problems: list[str] = []
    generation_ok = True
    for rel, info in sorted(manifest["files"].items()):
        path = staging / rel
        damaged = not path.is_file() or sha256_file(path) != info["sha256"]
        if damaged and rel.startswith(f"{PUBLISHED_DIR}/"):
            generation_ok = False
            path.unlink(missing_ok=True)
        elif not path.is_file():
            problems.append(f"missing member {rel}")
        elif damaged:
            problems.append(f"checksum mismatch: {rel}")
    if problems:
        raise BackupError("the backup failed its integrity check: " + "; ".join(problems[:5]))
    conn = sqlite3.connect(f"file:{staging / STATE_FILE}?mode=ro", uri=True)
    try:
        verdict = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:
        raise BackupError(f"state.sqlite of the backup is unreadable ({type(exc).__name__})") from None
    finally:
        conn.close()
    if verdict is None or verdict[0] != "ok":
        raise BackupError("state.sqlite of the backup failed PRAGMA integrity_check")
    sources = [s for s in lake_sources if s.is_dir()]
    index = _merged_index(staging / "lake", *sources)
    missing = bad = 0
    for f in index.live_files():
        found = next((s / f.path for s in sources if (s / f.path).is_file()), None)
        if found is None:
            missing += 1
        elif sha256_file(found) != f.sha256:
            bad += 1
    if missing or bad:
        raise BackupError(
            f"the lake does not match the backup's records: {missing} file(s) missing, {bad} with another "
            "checksum; restore a full backup or pass the backup's lake folder with --lake"
        )
    return generation_ok


def _upgrade_staged_state(path: Path, manifest: dict[str, Any]) -> None:
    """Bring the backup's ``state.sqlite`` copy to this version's head revision before anything changes.

    A copy this version cannot open (a revision it does not know, written by a newer MIA, or a failing
    migration) is refused here, while the data folder's own ``state.sqlite`` is still in place.
    """
    from mia.state import MigrationError, open_state

    try:
        engine = open_state(path)
    except MigrationError as exc:
        raise BackupError(
            f"this MIA version cannot open the backup's state.sqlite (written by MIA "
            f"{manifest.get('mia_version', 'unknown')}): {exc}; nothing was changed"
        ) from None
    except Exception as exc:
        raise BackupError(
            f"the backup's state.sqlite could not be upgraded to this version ({type(exc).__name__}: {exc}); "
            "nothing was changed"
        ) from None
    engine.dispose()
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode = DELETE")  # one self-contained file again, no -wal next to it
    finally:
        conn.close()
    os.chmod(path, 0o600)


def _stage_lake(staging: Path, lake_from: Path | None) -> list[Path]:
    """Where the backup's lake files are: the archive (full), ``lake_from`` (incremental) or nowhere."""
    sources = [staging / "lake"]
    if lake_from is not None:
        sources.append(lake_from)
    return sources


def _add_missing(lake: Path, sources: Iterable[Path]) -> tuple[int, list[str]]:
    """Copy into ``lake`` every record and listed file it does not have; never overwrite or delete."""
    folders = [s for s in sources if s.is_dir()]
    if not folders:
        return 0, []
    wanted = {r.relative_to(s).as_posix() for s in folders for r in _records(s)}
    wanted |= _merged_index(*folders).listed_paths()  # the records may sit in another source than the files
    added = 0
    conflicts: list[str] = []
    for rel in sorted(wanted):
        src = next((s / rel for s in folders if (s / rel).is_file()), None)
        dst = lake / rel
        if src is None:
            continue
        if dst.exists():
            if dst.is_file() and sha256_file(dst) != sha256_file(src):
                conflicts.append(rel)
            continue
        _copy_committed(src, dst)
        added += 1
    return added, conflicts


@dataclass(frozen=True)
class BackupCheck:
    archive: Path
    kind: str
    generation: int | None
    generation_intact: bool
    """False when the backup's generation is missing or damaged: a restore would rebuild the warehouse."""
    master_key_ids: tuple[str, ...] = ()


def check_backup(data_dir: Path, source: Path, *, lake_from: Path | None = None) -> BackupCheck:
    """``mia restore --dry-run`` (P17.28): every check of a restore and nothing else.

    The archive is extracted to ``<data dir>/backups/.check-<id>``, checked like a restore (format, every
    member's SHA-256, ``PRAGMA integrity_check``, the lake files its records list) and its ``state.sqlite``
    copy is upgraded there to this version's head revision; then the staging folder is removed. Nothing in the
    data folder changes, so the service may keep running. Raises ``BackupError`` when a restore would refuse.
    """
    archive, lake_from = _resolve_source(source, lake_from)
    staging = data_dir / BACKUPS_DIR / f".check-{uuid.uuid4().hex}"
    staging.mkdir(mode=FOLDER_MODE, parents=True)
    try:
        manifest = _extract(archive, staging)
        intact = _check(staging, manifest, [*_stage_lake(staging, lake_from), data_dir / "lake"])
        _upgrade_staged_state(staging / STATE_FILE, manifest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    generation = manifest.get("generation")
    return BackupCheck(
        archive=archive,
        kind=str(manifest.get("kind", "")),
        generation=generation if isinstance(generation, int) else None,
        generation_intact=intact,
        master_key_ids=tuple(manifest.get("master_key_ids", [])),
    )


def restore_backup(
    data_dir: Path,
    source: Path,
    *,
    lake_from: Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> RestoreResult:
    """``mia restore``: check, then restore (module docstring). The service must be stopped: the restore
    holds the data folder's service lock exclusive from its first change to its end."""
    archive, lake_from = _resolve_source(source, lake_from)
    try:
        with service_stopped(data_dir):
            return _restore_stopped(data_dir, archive, lake_from, timeout)
    except ServiceRunningError as exc:
        raise BackupError(str(exc)) from None


def _restore_stopped(data_dir: Path, archive: Path, lake_from: Path | None, timeout: float) -> RestoreResult:
    from mia.lake.erasure import reapply_suppression
    from mia.lake.suppression import load_pending, load_suppression
    from mia.warehouse.integrity import WarehouseState, inspect_warehouse

    for name in LAYOUT:  # a restore onto an empty volume gets the whole layout
        (data_dir / name).mkdir(mode=FOLDER_MODE, exist_ok=True)
    if inspect_warehouse(data_dir / WAREHOUSE_FILE).state is WarehouseState.LOCKED:
        raise BackupError("mia.duckdb is open in another process: stop the MIA service before a restore")
    staging = data_dir / BACKUPS_DIR / f".restore-{uuid.uuid4().hex}"
    staging.mkdir(mode=FOLDER_MODE, parents=True)
    lake = data_dir / "lake"
    notes: list[str] = []
    try:
        manifest = _extract(archive, staging)
        sources = _stage_lake(staging, lake_from)
        intact = _check(staging, manifest, [*sources, lake])
        _upgrade_staged_state(staging / STATE_FILE, manifest)
        generation = manifest.get("generation")
        gen_rel = f"{PUBLISHED_DIR}/{generation_file(generation)}" if generation is not None else None
        gen_ok = intact and gen_rel is not None and gen_rel in manifest["files"]
        with exclusive(data_dir, timeout=timeout):
            added, conflicts = _add_missing(lake, sources)
            if conflicts:
                notes.append(f"{len(conflicts)} lake file(s) differ from the backup; the data folder's kept")
            for extra in ("-wal", "-shm"):
                (data_dir / f"{STATE_FILE}{extra}").unlink(missing_ok=True)
            os.replace(staging / STATE_FILE, data_dir / STATE_FILE)
            os.chmod(data_dir / STATE_FILE, 0o600)
            warehouse = data_dir / WAREHOUSE_FILE
            if gen_ok and gen_rel is not None:
                published = data_dir / PUBLISHED_DIR
                published.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
                target = data_dir / gen_rel
                tmp = published / f".{target.name}.restore"
                shutil.copyfile(staging / gen_rel, tmp)
                os.replace(tmp, target)
                target.with_name(target.name + ".wal").unlink(missing_ok=True)
                shutil.copyfile(target, warehouse.with_name(f".{warehouse.name}.restore"))
                os.replace(warehouse.with_name(f".{warehouse.name}.restore"), warehouse)
                warehouse.with_name(warehouse.name + ".wal").unlink(missing_ok=True)
            backup_owed = staging / ERASURE_DIR / PENDING_FILE
            if backup_owed.is_file():  # owed first, as a pull does (P17 review r2): the union of both
                add_pending(data_dir, json.loads(backup_owed.read_text(encoding="utf-8")).get("hashes", []))
            backup_list = staging / ERASURE_DIR / SUPPRESSION_FILE
            if backup_list.is_file():
                hashes = json.loads(backup_list.read_text(encoding="utf-8")).get("hashes", [])
                add_suppression(data_dir, hashes)  # the union of the current and the backup's list
        rebuilt = _settle_generation(data_dir, generation if gen_ok else None)
        if not gen_ok:
            notes.append("the backup's generation is missing or damaged: the warehouse was rebuilt")
        owes = load_suppression(data_dir) or load_pending(data_dir)  # an owed hash alone erases too (P17.34)
        report = reapply_suppression(data_dir) if owes else None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return RestoreResult(
        archive=archive,
        generation=generation if gen_ok else None,
        lake_files_added=added,
        rebuilt=rebuilt,
        suppressed_again=report.rows if report is not None else 0,
        master_key_ids=tuple(manifest.get("master_key_ids", [])),
        notes=tuple(notes),
    )


def _settle_generation(data_dir: Path, generation: int | None) -> bool:
    """Upgrade the restored state; rebuild and publish when the generation is unusable. True if rebuilt."""
    from mia.state import open_state, state_path
    from mia.state.action_log import applied_changes
    from mia.state.generations import GenerationStore
    from mia.state.live_reads import live_reads
    from mia.state.projects import ProjectStore
    from mia.warehouse.catalog import catalog_dir, load_catalog
    from mia.warehouse.generations import publish_warehouse
    from mia.warehouse.graph import load_models, models_dir
    from mia.warehouse.integrity import WarehouseState, inspect_warehouse, missing_lake_files
    from mia.warehouse.raw import rebuild_warehouse

    engine = open_state(state_path(data_dir))  # at the head revision already (_upgrade_staged_state)
    try:
        store = GenerationStore(engine)
        usable = False
        if generation is not None:
            path = data_dir / PUBLISHED_DIR / generation_file(generation)
            usable = (
                inspect_warehouse(path).state is WarehouseState.OK
                and missing_lake_files(path, data_dir / "lake") == 0
            )
        # Generations the restored state lists but whose files are gone (an older volume) are pruned.
        for live in store.live():
            if live.n != generation and not live.path(data_dir).is_file():
                store.mark_pruned(live.n)
        if usable:
            return False
        with building(data_dir):  # P17 review r1: one build of mia.duckdb at a time
            result = rebuild_warehouse(
                data_dir / "lake",
                data_dir / WAREHOUSE_FILE,
                load_models(models_dir()),
                load_catalog(catalog_dir()),
                ProjectStore(engine).snapshot(),
                actions=applied_changes(engine),
                live_reads=live_reads(engine),
            )
            publish_warehouse(result.path, data_dir, store)
        if generation is not None:
            stale = data_dir / PUBLISHED_DIR / generation_file(generation)
            stale.unlink(missing_ok=True)
            store.mark_pruned(generation)
        return True
    finally:
        engine.dispose()


__all__ = [
    "BACKUPS_DIR",
    "DAILY_BACKUP_INTERVAL",
    "MANIFEST_NAME",
    "BackupCheck",
    "BackupError",
    "BackupResult",
    "RestoreResult",
    "check_backup",
    "create_backup",
    "daily_backup",
    "local_backups",
    "models_digest",
    "prune_local",
    "restore_backup",
    "rollback_backup",
]
