# SPDX-License-Identifier: AGPL-3.0-only

"""Installation operations shared by the CLI and MCP (P17.28): the doctor report and backups.

- ``doctor_report`` is the body of ``mia doctor --json`` (``mia.doctor.run_doctor``), already redacted (S-01).
- ``BackupJobs`` runs ``mia backup`` without ``--out`` (``mia.backup.create_backup`` then ``prune_local`` to
  ``backup.keep``) as a job of the service process, which is the writer process (T-01, U-06): the backup
  takes the writer barrier, so it is taken at a generation boundary. It is idempotent per generation: while a
  job for the current generation is queued, running or done, or the newest local backup already holds the
  current generation, a request queues nothing. A failed job may be asked again.
- ``backup_list`` is the Settings page's backup part (``mia.manage.settings.backup_settings``) plus the
  current generation and the newest job, so its progress is visible.
"""

import json
import tarfile
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.backup import MANIFEST_NAME, BackupError, create_backup, local_backups, prune_local
from mia.doctor import run_doctor
from mia.lake.barrier import BarrierTimeoutError
from mia.manage.settings import BackupSettings, backup_settings
from mia.state.generations import GenerationStore
from mia.state.settings import backup_keep
from mia.vault import REDACTOR

__all__ = [
    "BackupJob",
    "BackupJobs",
    "BackupRequest",
    "BackupsState",
    "DoctorCheck",
    "DoctorReport",
    "backup_generation",
    "backup_list",
    "current_generation",
    "doctor_report",
]

JobStatus = Literal["queued", "running", "done", "failed"]
ACTIVE: Final = ("queued", "running", "done")
"""Job states that make a second request in the same generation queue nothing."""


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DoctorCheck(_Body):
    name: str
    status: Literal["ok", "info", "warn", "fail"]
    detail: str


class DoctorReport(_Body):
    """The JSON of ``mia doctor --json``."""

    version: str
    build: str
    result: Literal["ok", "fail"]
    checks: list[DoctorCheck]


def doctor_report(folder: Path, key_path: Path, *, environ: Mapping[str, str] | None = None) -> DoctorReport:
    """``mia doctor --json`` of ``folder``: read-only, every detail redacted (``mia.doctor``)."""
    report = run_doctor(folder, key_path, environ=environ)
    return DoctorReport.model_validate(json.loads(report.json()))


def current_generation(engine: Engine) -> int | None:
    """The published generation the MCP server answers from (None before the first publish)."""
    current = GenerationStore(engine).current()
    return None if current is None else current.n


def backup_generation(archive: Path) -> int | None:
    """The generation a backup archive's ``backup.json`` names; None when it names none or is unreadable."""
    try:
        with tarfile.open(archive, mode="r:*") as tar:
            member = tar.extractfile(MANIFEST_NAME)
            if member is None:
                return None
            manifest = json.loads(member.read().decode("utf-8"))
    except (OSError, KeyError, ValueError, tarfile.TarError):
        return None
    generation = manifest.get("generation") if isinstance(manifest, dict) else None
    return generation if isinstance(generation, int) else None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class BackupJob(_Body):
    status: JobStatus
    generation: int | None
    """The generation the backup was asked for."""
    requested_by: str | None
    """``mcp:<token id>`` or ``oauth:<client>``; None for a backup found in the folder."""
    queued_at: str | None
    started_at: str | None = None
    finished_at: str | None = None
    file: str | None = None
    """The archive's name in ``<data dir>/backups`` once done."""
    size_bytes: int | None = None
    pruned: int = 0
    """Older local backups deleted after it to keep ``backup.keep`` (as ``mia backup`` does)."""
    error: str | None = None
    """Redacted (S-01)."""


class BackupRequest(_Body):
    queued: bool
    generation: int | None
    job: BackupJob
    note: str


class BackupsState(_Body):
    generation: int | None
    backups: BackupSettings
    job: BackupJob | None


class BackupJobs:
    """The service's backup jobs: one at a time, idempotent per generation, run off the event loop."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._job: BackupJob | None = None
        self._thread: threading.Thread | None = None

    @property
    def job(self) -> BackupJob | None:
        with self._lock:
            return self._job

    def request(self, engine: Engine, folder: Path, requested_by: str) -> BackupRequest:
        """Queue a local backup of the current generation unless one is queued, running or done."""
        generation = current_generation(engine)
        with self._lock:
            job = self._job
            if job is not None and job.generation == generation and job.status in ACTIVE:
                return BackupRequest(
                    queued=False,
                    generation=generation,
                    job=job,
                    note=f"a backup of this generation is {job.status} already; nothing was queued",
                )
            if job is not None and job.status in ("queued", "running"):
                return BackupRequest(
                    queued=False,
                    generation=generation,
                    job=job,
                    note="another backup is still running; ask again when backups_list shows it ended",
                )
            newest = local_backups(folder)
            if newest and backup_generation(newest[0]) == generation:
                found = newest[0]
                info = found.stat()
                existing = BackupJob(
                    status="done",
                    generation=generation,
                    requested_by=None,
                    queued_at=None,
                    finished_at=_iso(datetime.fromtimestamp(info.st_mtime, UTC)),
                    file=found.name,
                    size_bytes=info.st_size,
                )
                return BackupRequest(
                    queued=False,
                    generation=generation,
                    job=existing,
                    note="the newest local backup holds this generation already; nothing was queued",
                )
            queued = BackupJob(
                status="queued",
                generation=generation,
                requested_by=requested_by,
                queued_at=_iso(self._clock()),
            )
            self._job = queued
            self._thread = threading.Thread(
                target=self._run, args=(engine, folder), name="mia-backup", daemon=True
            )
            self._thread.start()
        return BackupRequest(
            queued=True,
            generation=generation,
            job=queued,
            note="queued in MIA's writer process; backups_list shows its progress",
        )

    def _update(self, **fields: object) -> None:
        with self._lock:
            if self._job is not None:
                self._job = self._job.model_copy(update=fields)

    def _run(self, engine: Engine, folder: Path) -> None:
        self._update(status="running", started_at=_iso(self._clock()))
        try:
            result = create_backup(folder)
            pruned = prune_local(folder, backup_keep(engine))
        except (BackupError, BarrierTimeoutError, OSError, ValueError) as exc:
            self._update(status="failed", finished_at=_iso(self._clock()), error=REDACTOR.redact(str(exc)))
            return
        self._update(
            status="done",
            finished_at=_iso(self._clock()),
            file=result.path.name,
            size_bytes=result.size_bytes,
            pruned=len(pruned),
        )

    def wait(self, timeout: float | None = None) -> BackupJob | None:
        """Wait for the running job to end (tests, shutdown)."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.job


def backup_list(engine: Engine, folder: Path, jobs: BackupJobs) -> BackupsState:
    """The Settings page's backups part, the current generation and the newest backup job."""
    return BackupsState(
        generation=current_generation(engine),
        backups=backup_settings(engine, folder),
        job=jobs.job,
    )
