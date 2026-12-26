# SPDX-License-Identifier: AGPL-3.0-only

"""Installation operations shared by the CLI and MCP (P17.28, P17.29): doctor, backups, rebuild, compaction.

- ``doctor_report`` is the body of ``mia doctor --json`` (``mia.doctor.run_doctor``), already redacted (S-01).
- ``BackupJobs`` runs ``mia backup`` without ``--out`` (``mia.backup.create_backup`` then ``prune_local`` to
  ``backup.keep``) as a job of the service process, which is the writer process (T-01, U-06): the backup
  takes the writer barrier, so it is taken at a generation boundary. It is idempotent per generation: while a
  job for the current generation is queued, running or done, or the newest local backup already holds the
  current generation, a request queues nothing. A failed job may be asked again.
- ``backup_list`` is the Settings page's backup part (``mia.manage.settings.backup_settings``) plus the
  current generation and the newest job, so its progress is visible.
- ``compact_lake`` is the body of ``mia compact [--versions]``: ``Compactor.compact`` then the release of the
  files it replaced that no reader names (``version_rules`` gives ``--versions`` the declared replacement
  rules). ``MaintenanceJobs`` runs ``mia rebuild-warehouse`` (through the writer's one publish path,
  ``Publisher.publish``: the same ``rebuild_warehouse`` and ``publish_warehouse``) and ``mia compact`` as jobs
  of the service process under the warehouse refresh lock (T-01, P11.30). A request while a job of that kind
  is queued or running, or after one is done while the lake holds no new record (pull, compaction, retention
  or erasure; for a rebuild also while the published generation is the one it built and nothing is
  unpublished), queues nothing (T-04).
- ``compact_versions_operation`` is the confirmed operation ``lake_compact_versions`` (P16.22): dropping
  never-visible versions loses them for good (U-04), so it runs only from MIA's confirm page.
- ``person_purge_operation`` is the confirmed operation ``person_purge`` (P17.30): ``mia purge --user-key``
  (``mia.lake.erasure.purge_user_in_service``, the V-01 erasure exception) in the service process under the
  refresh lock, then the service's in-memory caches are dropped. ``key_hash`` is the prefix of the key's
  erasure hash: what the agent, the page summary and the audit see instead of the key.
"""

import json
import tarfile
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.backup import MANIFEST_NAME, BackupError, create_backup, local_backups, prune_local
from mia.connectors.registry import CONNECTORS, ConnectorFactory
from mia.demo.generator import VERSION_RULES
from mia.doctor import run_doctor
from mia.lake.barrier import BarrierTimeoutError
from mia.lake.compaction import Compactor, StreamId, VersionRule, release_replaced, rule_from_spec
from mia.lake.erasure import purge_user_in_service
from mia.lake.manifest import MANIFEST_DIR, RETENTION_DIR
from mia.lake.suppression import id_hash
from mia.manage.confirm import ConfirmedOperation, ConfirmRun
from mia.manage.settings import BackupSchedule, BackupSettings, backup_settings
from mia.state.generations import GenerationStore
from mia.state.settings import backup_keep
from mia.vault import REDACTOR
from mia.warehouse.publisher import newest_lake_pull, read_dirty
from mia.warehouse.raw import lake_files_in_use

__all__ = [
    "COMPACT_VERSIONS",
    "KEY_HASH_CHARS",
    "MAX_USER_KEY",
    "PERSON_PURGE",
    "BackupJob",
    "BackupJobs",
    "BackupRequest",
    "BackupsState",
    "CompactionSummary",
    "DoctorCheck",
    "DoctorReport",
    "MaintenanceJob",
    "MaintenanceJobs",
    "MaintenanceRequest",
    "backup_generation",
    "backup_list",
    "compact_lake",
    "compact_versions_operation",
    "current_generation",
    "doctor_report",
    "key_hash",
    "person_purge_operation",
    "version_rules",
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
    checked_at: str
    """When the checks ran, ISO UTC with Z (P24.40)."""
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


RECENT_BACKUP_JOBS: Final = 20
"""How many of this service's newest backup jobs stay readable by ``id`` (P24.47)."""


class BackupJob(_Body):
    id: str | None = None
    """This service's ID of a job it queued (P24.47); None for a backup found in the folder."""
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
        self._recent: OrderedDict[str, BackupJob] = OrderedDict()
        self._thread: threading.Thread | None = None

    @property
    def job(self) -> BackupJob | None:
        with self._lock:
            return self._job

    def get(self, job_id: str) -> BackupJob | None:
        """The job this service queued with ``job_id`` (one of the newest ``RECENT_BACKUP_JOBS``), so a
        caller follows its own job even after another caller's job replaced the newest one (P24.47)."""
        with self._lock:
            return self._recent.get(job_id)

    def _remember(self, job: BackupJob) -> None:
        # under self._lock
        self._job = job
        if job.id is not None:
            self._recent[job.id] = job
            self._recent.move_to_end(job.id)
            while len(self._recent) > RECENT_BACKUP_JOBS:
                self._recent.popitem(last=False)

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
                id=uuid.uuid4().hex,
                status="queued",
                generation=generation,
                requested_by=requested_by,
                queued_at=_iso(self._clock()),
            )
            self._remember(queued)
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
                self._remember(self._job.model_copy(update=fields))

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


def backup_list(
    engine: Engine,
    folder: Path,
    jobs: BackupJobs,
    *,
    schedule: BackupSchedule,
    job_id: str | None = None,
) -> BackupsState:
    """The Settings page's backups part, the current generation and the newest backup job, or with
    ``job_id`` that job (None when this service does not know it, P24.47)."""
    return BackupsState(
        generation=current_generation(engine),
        backups=backup_settings(engine, folder, schedule=schedule),
        job=jobs.job if job_id is None else jobs.get(job_id),
    )


# --- warehouse rebuild and lake compaction (P17.29) ---------------------------------------------------------

COMPACT_VERSIONS: Final = "lake_compact_versions"
"""The confirmed operation (``mia.manage.confirm``) of ``lake_compact(drop_invisible_versions=true)``."""
CONFIRM_ACTOR: Final = "confirm page"
"""``requested_by`` of the compaction the human confirmed on MIA's page."""
MaintenanceKind = Literal["warehouse_rebuild", "lake_compact"]


def version_rules(connectors: Sequence[ConnectorFactory] = CONNECTORS) -> dict[StreamId, VersionRule]:
    """The declared replacement rule of every known stream: the demo streams and the registered connectors."""
    rules: dict[StreamId, VersionRule] = dict(VERSION_RULES)
    for factory in connectors:
        connector = factory()
        spec = getattr(connector, "spec", None)
        for stream in getattr(spec, "streams", ()):
            rules[(connector.id, stream.name)] = rule_from_spec(stream.replacement)
    return rules


class CompactionSummary(_Body):
    """What ``mia compact`` prints."""

    months_compacted: int
    months_open: int
    """Month partitions left alone: their window has not closed (and they are under the file threshold)."""
    files_before: int
    files_after: int
    """Live lake files before and after."""
    replaced_released: int | None
    """Replaced files deleted because no reader names them; None when a reader could not be checked."""
    version_rows_dropped: int | None
    """Never-visible version rows dropped (``--versions``); None when versions were not asked for."""
    unruled: list[str]
    """``source/stream`` that ``--versions`` left alone: no declared replacement rule."""


def compact_lake(
    folder: Path,
    *,
    versions: bool = False,
    rules: Mapping[StreamId, VersionRule] | None = None,
    lock: AbstractContextManager[Any] | None = None,
) -> CompactionSummary:
    """``mia compact [--versions]`` of the data folder ``folder``, under ``lock`` (the writer's refresh
    lock) when given."""
    with lock if lock is not None else nullcontext():
        report = Compactor(folder / "lake").compact(
            versions=versions, rules=(rules if rules is not None else version_rules()) if versions else None
        )
        in_use = lake_files_in_use(folder)
        released = None if in_use is None else len(release_replaced(folder / "lake", in_use))
    return CompactionSummary(
        months_compacted=len(report.compacted),
        months_open=report.open_months,
        files_before=report.files_before,
        files_after=report.files_after,
        replaced_released=released,
        version_rows_dropped=sum(c.dropped_rows for c in report.compacted) if versions else None,
        unruled=[f"{s}/{t}" for s, t in report.unruled] if versions else [],
    )


class MaintenanceJob(_Body):
    kind: MaintenanceKind
    status: JobStatus
    requested_by: str | None
    """``mcp:<token id>``, ``oauth:<client>`` or ``confirm page``."""
    queued_at: str
    started_at: str | None = None
    finished_at: str | None = None
    lake_records: str | None = None
    """The lake's committed records when asked for (a compaction: after it ran). A new pull, compaction,
    retention or erasure record lets the next request run again."""
    generation: int | None = None
    """A rebuild: the generation it published. A compaction: the published generation when asked for."""
    compaction: CompactionSummary | None = None
    """A compaction's result once done."""
    error: str | None = None
    """Redacted (S-01)."""


class MaintenanceRequest(_Body):
    queued: bool
    generation: int | None
    job: MaintenanceJob
    note: str


Publish = Callable[[Engine], int]


class MaintenanceJobs:
    """The service's rebuild and compaction jobs: one per kind at a time, run off the event loop."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._jobs: dict[str, MaintenanceJob] = {}
        self._threads: dict[str, threading.Thread] = {}

    def job(self, kind: MaintenanceKind) -> MaintenanceJob | None:
        with self._lock:
            return self._jobs.get(kind)

    def _stamp(self, folder: Path) -> str:
        """The lake's committed records: pulls, compactions, retention and erasure (a new one changes it)."""
        lake = folder / "lake"
        roots = [lake / MANIFEST_DIR, lake / RETENTION_DIR]
        count = sum(1 for root in roots if root.is_dir() for _ in root.rglob("*.json"))
        newest = newest_lake_pull(lake)
        return f"{count} records, newest pull {'none' if newest is None else _iso(newest)}"

    def _current(
        self, kind: MaintenanceKind, engine: Engine, folder: Path
    ) -> tuple[MaintenanceJob, str] | None:
        """The job a request returns instead of queueing a new one, with the reason."""
        job = self._jobs.get(kind)
        if job is None:
            return None
        if job.status in ("queued", "running"):
            return job, f"a {kind} job is {job.status} already; nothing was queued"
        # a done job stands while the lake holds no new record (T-04); a failed one may be asked again
        if job.status != "done" or job.lake_records != self._stamp(folder):
            return None
        if kind == "warehouse_rebuild" and (
            job.generation != current_generation(engine) or read_dirty(engine) is not None
        ):
            return None
        return job, f"the {kind} job is done and the lake has not changed since; nothing was queued"

    def request_rebuild(
        self, engine: Engine, folder: Path, requested_by: str, publish: Publish
    ) -> MaintenanceRequest:
        """Queue ``mia rebuild-warehouse`` (rebuild and publish) through the writer's publish path."""

        def run() -> dict[str, object]:
            return {"generation": publish(engine)}

        return self._request("warehouse_rebuild", engine, folder, requested_by, run)

    def request_compact(
        self, engine: Engine, folder: Path, requested_by: str, lock: AbstractContextManager[Any] | None
    ) -> MaintenanceRequest:
        """Queue ``mia compact`` (no version drop) under the writer's refresh lock."""

        def run() -> dict[str, object]:
            return {"compaction": compact_lake(folder, lock=lock)}

        return self._request("lake_compact", engine, folder, requested_by, run)

    def compact_versions_now(
        self, engine: Engine, folder: Path, lock: AbstractContextManager[Any] | None
    ) -> CompactionSummary:
        """``mia compact --versions`` now, in the calling thread (the confirm page's writer job)."""
        job = MaintenanceJob(
            kind="lake_compact",
            status="running",
            requested_by=CONFIRM_ACTOR,
            queued_at=_iso(self._clock()),
            started_at=_iso(self._clock()),
            lake_records=self._stamp(folder),
            generation=current_generation(engine),
        )
        with self._lock:
            running = self._jobs.get("lake_compact")
            if running is not None and running.status in ("queued", "running"):
                raise RuntimeError("a lake_compact job is running; confirm again when it has ended")
            self._jobs["lake_compact"] = job
        try:
            summary = compact_lake(folder, versions=True, lock=lock)
        except Exception as exc:
            self._update("lake_compact", status="failed", finished_at=_iso(self._clock()), error=_why(exc))
            raise
        self._update(
            "lake_compact",
            status="done",
            finished_at=_iso(self._clock()),
            compaction=summary,
            lake_records=self._stamp(folder),
        )
        return summary

    def _request(
        self,
        kind: MaintenanceKind,
        engine: Engine,
        folder: Path,
        requested_by: str,
        run: Callable[[], dict[str, object]],
    ) -> MaintenanceRequest:
        generation = current_generation(engine)
        with self._lock:
            found = self._current(kind, engine, folder)
            if found is not None:
                job, note = found
                return MaintenanceRequest(queued=False, generation=generation, job=job, note=note)
            queued = MaintenanceJob(
                kind=kind,
                status="queued",
                requested_by=requested_by,
                queued_at=_iso(self._clock()),
                lake_records=self._stamp(folder),
                generation=generation if kind == "lake_compact" else None,
            )
            self._jobs[kind] = queued
            thread = threading.Thread(
                target=self._run, args=(kind, folder, run), name=f"mia-{kind}", daemon=True
            )
            self._threads[kind] = thread
            thread.start()
        return MaintenanceRequest(
            queued=True,
            generation=generation,
            job=queued,
            note=f"queued in MIA's writer process; call {kind} again to see its status",
        )

    def _update(self, kind: str, **fields: object) -> None:
        with self._lock:
            job = self._jobs.get(kind)
            if job is not None:
                self._jobs[kind] = job.model_copy(update=fields)

    def _run(self, kind: str, folder: Path, run: Callable[[], dict[str, object]]) -> None:
        self._update(kind, status="running", started_at=_iso(self._clock()))
        try:
            result = run()
        except Exception as exc:  # the job's outcome, recorded for the agent (redacted)
            self._update(kind, status="failed", finished_at=_iso(self._clock()), error=_why(exc))
            return
        if kind == "lake_compact":  # its own compaction records are not a change the next request redoes
            result = {**result, "lake_records": self._stamp(folder)}
        self._update(kind, status="done", finished_at=_iso(self._clock()), **result)

    def wait(self, kind: MaintenanceKind, timeout: float | None = None) -> MaintenanceJob | None:
        """Wait for the job of ``kind`` to end (tests, shutdown)."""
        with self._lock:
            thread = self._threads.get(kind)
        if thread is not None:
            thread.join(timeout)
        return self.job(kind)


def _why(exc: BaseException) -> str:
    return REDACTOR.redact(f"{type(exc).__name__}: {exc}")[:500]


def compact_versions_operation(
    jobs: MaintenanceJobs, folder: Path, lock: AbstractContextManager[Any] | None
) -> ConfirmedOperation:
    """The confirmed operation of ``lake_compact(drop_invisible_versions=true)``: ``mia compact
    --versions``."""

    def run(confirmed: ConfirmRun) -> None:
        if confirmed.payload != {"drop_invisible_versions": True}:
            raise ValueError("the confirmed request is not a version drop")
        jobs.compact_versions_now(confirmed.engine, folder, lock)

    return ConfirmedOperation(
        name=COMPACT_VERSIONS,
        title=(
            "Compact the lake and drop, for good, the versions that were never visible at any as_of instant "
            "(stale out-of-order pulls); visible data and every version that was ever current are kept"
        ),
        cli="mia compact --versions",
        run=run,
    )


# --- erasure (P17.30) -------------------------------------------------------------------------------------

PERSON_PURGE: Final = "person_purge"
"""The confirmed operation (``mia.manage.confirm``) of ``person_purge``: ``mia purge --user-key``."""
KEY_HASH_CHARS: Final = 12
MAX_USER_KEY: Final = 512


def key_hash(user_key: str) -> str:
    """What MIA shows and audits instead of a user key: the prefix of its erasure hash (``id_hash``)."""
    return id_hash(user_key)[:KEY_HASH_CHARS]


def person_purge_operation(
    folder: Path, lock: AbstractContextManager[Any] | None, forget: Callable[[], None]
) -> ConfirmedOperation:
    """The confirmed operation of ``person_purge``: ``mia purge --user-key`` in the service process."""

    def run(confirmed: ConfirmRun) -> None:
        key = confirmed.payload.get("user_key")
        if set(confirmed.payload) != {"user_key"} or not isinstance(key, str) or not key:
            raise ValueError("the confirmed request is not an erasure of one user key")
        purge_user_in_service(folder, confirmed.engine, key, lock=lock, forget=forget)

    return ConfirmedOperation(
        name=PERSON_PURGE,
        title=(
            "Erase, for good, every record of one person (the user key and the ids its source-reported "
            "identity links tie to it) from the lake, the warehouse, caches, logs, the MCP audit and saved "
            "proposals; the ids go on the suppression list so a re-pull or a restore does not bring them back"
        ),
        cli="mia purge --user-key -",
        run=run,
        shown=_purge_view,
    )


def _purge_view(payload: Mapping[str, Any]) -> dict[str, Any]:
    """What the confirm page shows of an erasure: the key's hash prefix, never the key (U-08)."""
    key = payload.get("user_key")
    return {"user_key_hash": key_hash(key) if isinstance(key, str) else None}
