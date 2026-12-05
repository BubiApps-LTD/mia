# SPDX-License-Identifier: AGPL-3.0-only

"""Daily lake maintenance in the writer process (P1.15): compaction, retention, then release.

``run_maintenance`` reads the settings of ``state.sqlite`` (``mia.state.settings``): compaction runs unless
``lake.compaction`` is false (V-08: on by default), and the deep mode Firebase event streams keep
``retention.deep_mode_months`` months (default 25), every deletion logged (V-01). Last, the files that a
compaction replaced (also those of months retention removed) are deleted once no reader names them
(``release_replaced`` with ``mia.warehouse.raw.lake_files_in_use`` of the data folder); when a reader cannot
be checked nothing is deleted and the next run tries again. ``maintenance_handler``
wraps it as the scheduler's ``lake_maintenance`` job, which the scheduler queues once a day; the service
registers it (P11.30) and runs it under the warehouse refresh lock, so a compaction or a release never
runs while the service's own rebuild names lake files. A stream's month closes after
``max(restatement_days, DEFAULT_CLOSE_DAYS)`` days (``close_windows``); an open month is compacted once it
holds more than ``OPEN_MONTH_FILE_THRESHOLD`` live files (P11.31, ADR-0040).
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from mia.connectors.base.spec import ConnectorSpec
from mia.lake.compaction import (
    DEEP_MODE_STREAMS,
    DEFAULT_CLOSE_DAYS,
    CompactionReport,
    Compactor,
    StreamId,
    apply_retention,
    release_replaced,
)
from mia.lake.manifest import RetentionRecord
from mia.scheduler.model import Job
from mia.state.settings import DEEP_MODE_RETENTION_KEY, compaction_enabled, deep_mode_retention_months
from mia.warehouse.raw import lake_files_in_use

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MaintenanceReport:
    compaction: CompactionReport | None
    """None when compaction is switched off."""
    retention: tuple[RetentionRecord, ...]
    released: tuple[Path, ...] = ()
    """Replaced files deleted because no warehouse or published generation reads them any more."""
    release_blocked: bool = False
    """True when a reader could not be checked, so no replaced file was deleted in this run."""


InUse = Callable[[], Collection[Path] | None]
"""The lake files a reader still names, or None when a reader cannot be checked."""


def readers_of(data_dir: Path) -> InUse:
    def in_use() -> Collection[Path] | None:
        return lake_files_in_use(data_dir)

    return in_use


def run_maintenance(
    lake: Path,
    engine: Engine,
    *,
    close_after_days: Mapping[StreamId, int] | None = None,
    deep_mode_streams: Iterable[StreamId] = DEEP_MODE_STREAMS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
    in_use: InUse | None = None,
) -> MaintenanceReport:
    """``in_use`` defaults to the readers of the data folder that holds ``lake``."""
    compaction = None
    if compaction_enabled(engine):
        compaction = Compactor(lake, clock=clock, new_id=new_id, close_after_days=close_after_days).compact()
    retention = apply_retention(
        lake,
        deep_mode_streams,
        deep_mode_retention_months(engine),
        setting=DEEP_MODE_RETENTION_KEY,
        clock=clock,
        new_id=new_id,
    )
    readers = (in_use or readers_of(lake.parent))()
    if readers is None:
        return MaintenanceReport(compaction, tuple(retention), release_blocked=True)
    released = release_replaced(lake, readers)
    return MaintenanceReport(compaction, tuple(retention), tuple(released))


def close_windows(connectors: Iterable[object]) -> dict[StreamId, int]:
    """The close window of every declared stream: ``max(restatement_days, DEFAULT_CLOSE_DAYS)`` (P11.30).

    The declared restatement alone is never used: Google Play ``stats_*`` declare 0 days, but Google
    rewrites the current and the previous month's report files daily.
    """
    windows: dict[StreamId, int] = {}
    for connector in connectors:
        spec = getattr(connector, "spec", None)
        if isinstance(spec, ConnectorSpec):
            for stream in spec.streams:
                windows[(spec.id, stream.name)] = max(stream.restatement_days, DEFAULT_CLOSE_DAYS)
    return windows


Windows = Mapping[StreamId, int] | Callable[[], Mapping[StreamId, int]]


def maintenance_handler(
    lake: Path,
    engine: Engine,
    *,
    close_after_days: Windows | None = None,
    lock: AbstractContextManager[Any] | None = None,
) -> Callable[[Job], Awaitable[None]]:
    """The scheduler handler of ``JobKind.LAKE_MAINTENANCE`` (runs off the event loop).

    ``close_after_days`` may be a callable, asked on every run (the connectors of the service). ``lock`` is
    the writer's warehouse refresh lock (``mia.mcp.ga4_tool.REFRESH_LOCK``): compaction, retention and the
    release of replaced files run only while no rebuild of this process runs (P11.30).
    """

    def run() -> MaintenanceReport:
        windows = close_after_days() if callable(close_after_days) else close_after_days
        with lock if lock is not None else contextlib.nullcontext():
            report = run_maintenance(lake, engine, close_after_days=windows)
        compacted = report.compaction.compacted if report.compaction is not None else ()
        log.info(
            "lake maintenance: %d month partitions compacted, %d retention records, %d replaced files"
            " released%s",
            len(compacted),
            len(report.retention),
            len(report.released),
            " (release deferred: a reader could not be checked)" if report.release_blocked else "",
        )
        return report

    async def handle(job: Job) -> None:
        await asyncio.to_thread(run)

    return handle


__all__ = [
    "InUse",
    "MaintenanceReport",
    "Windows",
    "close_windows",
    "maintenance_handler",
    "readers_of",
    "run_maintenance",
]
