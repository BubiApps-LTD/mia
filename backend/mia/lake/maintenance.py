# SPDX-License-Identifier: AGPL-3.0-only

"""Daily lake maintenance in the writer process (P1.15): compaction, then retention.

``run_maintenance`` reads the settings of ``state.sqlite`` (``mia.state.settings``): compaction runs unless
``lake.compaction`` is false (V-08: on by default), and the deep mode Firebase event streams keep
``retention.deep_mode_months`` months (default 25), every deletion logged (V-01). ``maintenance_handler``
wraps it as the scheduler's ``lake_maintenance`` job, which the scheduler queues once a day.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine

from mia.lake.compaction import (
    DEEP_MODE_STREAMS,
    CompactionReport,
    Compactor,
    StreamId,
    apply_retention,
)
from mia.lake.manifest import RetentionRecord
from mia.scheduler.model import Job
from mia.state.settings import DEEP_MODE_RETENTION_KEY, compaction_enabled, deep_mode_retention_months


@dataclass(frozen=True)
class MaintenanceReport:
    compaction: CompactionReport | None
    """None when compaction is switched off."""
    retention: tuple[RetentionRecord, ...]


def run_maintenance(
    lake: Path,
    engine: Engine,
    *,
    close_after_days: Mapping[StreamId, int] | None = None,
    deep_mode_streams: Iterable[StreamId] = DEEP_MODE_STREAMS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> MaintenanceReport:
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
    return MaintenanceReport(compaction, tuple(retention))


def maintenance_handler(
    lake: Path, engine: Engine, *, close_after_days: Mapping[StreamId, int] | None = None
) -> Callable[[Job], Awaitable[None]]:
    """The scheduler handler of ``JobKind.LAKE_MAINTENANCE`` (runs off the event loop)."""

    async def handle(job: Job) -> None:
        await asyncio.to_thread(run_maintenance, lake, engine, close_after_days=close_after_days)

    return handle


__all__ = ["MaintenanceReport", "maintenance_handler", "run_maintenance"]
