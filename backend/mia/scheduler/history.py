# SPDX-License-Identifier: AGPL-3.0-only

"""A connection's history import controls (P11.55): pause and depth.

- **Pause.** ``connections.history_paused``: the dispatcher leaves the connection's backfill chunks queued
  (``Scheduler(history_paused=...)``, ``JobQueue.ready_by_source(skip_backfill_of=...)``) and the publisher
  does not wait for them. Scheduled pulls, gap fills and "Sync now" run as usual; unpausing resumes the
  queued chunks where they were.
- **Depth.** ``connections.history_depth_days``: how many days back the import of each ``date_window``
  stream reaches, at most the connector's deepest declared ``backfill_depth_days`` (``max_history_depth``);
  a stream declaring less keeps its own depth. Lowering it drops only the queued chunks that end before the
  new oldest day (``JobQueue.drop_queued_backfill_before``): running, done and failed rows stay, and so do
  the lake files (U-04). Raising it queues the days between the new and the previous oldest day that no
  done, queued or running chunk covers, once, for each stream whose history was queued before; a stream
  whose history is not queued yet gets the new depth when the pulls first plan it (``_enqueue_history``).
  ``file_listing`` streams (Google Play's report buckets) read every file of a bound part, so the depth does
  not apply to them.

Queue rows only; no number here is computed from data (U-01), and no credential is read (U-08).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Engine

from mia.connectors.base.spec import ConnectorSpec, Cursor, StreamSpec
from mia.scheduler.model import Job, JobKind, JobStatus, Priority, chunks_newest_first
from mia.scheduler.queue import JobQueue, day_range
from mia.state.connections import ConnectionStreamStore, HistorySettings
from mia.state.holds import StreamHoldStore

__all__ = ["HistoryChange", "apply_history_depth", "history_streams", "max_history_depth"]

_KEPT = (JobStatus.DONE, JobStatus.QUEUED, JobStatus.RUNNING)


@dataclass(frozen=True)
class HistoryChange:
    """What a depth change did to the queue: chunks dropped (lowered) and chunks queued (raised)."""

    dropped: int = 0
    queued: int = 0


def history_streams(spec: ConnectorSpec) -> list[StreamSpec]:
    """The streams the history depth applies to: ``date_window`` streams that declare a history."""
    return [s for s in spec.streams if s.cursor is Cursor.DATE_WINDOW and s.backfill_depth_days > 0]


def max_history_depth(spec: ConnectorSpec) -> int:
    """The deepest history the connector declares (days); 0 when no stream imports history by date."""
    return max((s.backfill_depth_days for s in history_streams(spec)), default=0)


def apply_history_depth(
    engine: Engine,
    connection_id: str,
    spec: ConnectorSpec,
    before: HistorySettings,
    after: HistorySettings,
    now: datetime,
) -> HistoryChange:
    """Bring the queue in line with a changed history depth (see the module docstring)."""
    queue = JobQueue(engine)
    settings = ConnectionStreamStore(engine).settings(connection_id)
    held = {stream for _, stream in StreamHoldStore(engine).holds(connection_id)}
    backfills = queue.jobs(kind=JobKind.BACKFILL, source_id=connection_id)
    today = now.date()
    dropped = queued = 0
    for declared in history_streams(spec):
        old_oldest = today - timedelta(days=before.depth_for(declared.backfill_depth_days))
        new_oldest = today - timedelta(days=after.depth_for(declared.backfill_depth_days))
        if new_oldest > old_oldest:
            dropped += queue.drop_queued_backfill_before(connection_id, declared.name, new_oldest)
            continue
        if new_oldest == old_oldest:
            continue
        own = [j for j in backfills if j.stream == declared.name]
        setting = settings.get(declared.name)
        if not own or declared.name in held or (setting is not None and not setting.enabled):
            continue  # its history is queued when the pulls first plan it, at the new depth
        lag = timedelta(days=declared.schedule.publication_lag_days)
        newest = min(old_oldest - timedelta(days=1), today - lag)
        missing = _missing_days(own, new_oldest, newest)
        for start, end in _runs(missing):
            for window in chunks_newest_first(start, end, declared.max_window_days):
                job_id = queue.enqueue(
                    JobKind.BACKFILL,
                    connection_id,
                    declared.name,
                    priority=Priority.BACKFILL,
                    now=now,
                    window=window,
                )
                queued += job_id is not None
    return HistoryChange(dropped, queued)


def _missing_days(chunks: Sequence[Job], oldest: date, newest: date) -> list[date]:
    """The days of ``[oldest, newest]`` no done, queued or running backfill chunk of the stream covers."""
    if oldest > newest:
        return []
    covered: set[date] = set()
    for job in chunks:
        if job.status not in _KEPT or job.window_start is None or job.window_end is None:
            continue
        start, end = max(job.window_start, oldest), min(job.window_end, newest)
        if start <= end:
            covered.update(day_range(start, end))
    return [d for d in day_range(oldest, newest) if d not in covered]


def _runs(days: Sequence[date]) -> list[tuple[date, date]]:
    """Contiguous runs of sorted days."""
    runs: list[tuple[date, date]] = []
    for day in sorted(days):
        if runs and runs[-1][1] + timedelta(days=1) == day:
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day, day))
    return runs
