# SPDX-License-Identifier: AGPL-3.0-only

"""Daily gap scan (V-06): compare coverage with the expected days, re-queue or close each missing day.

A missing day the source still holds is recorded as an ``open`` gap and re-queued as a ``gap_fill`` job;
once the source's retention window has passed it, the day is recorded as a ``permanent`` gap. Covered days
close their open gaps. The scan counts days only; it computes no metric (U-01).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from mia.scheduler.model import GapStatus, JobKind, Priority, StreamPlan, chunks_newest_first
from mia.scheduler.queue import GapRecord, JobQueue, day_range

REASON_REQUEUED = "missing day re-queued before the source's retention window closes"
REASON_CLOSED = "the source's retention window closed before the day was pulled"


class Coverage(Protocol):
    """Which ``source_date`` values a stream holds (fed from ``meta.coverage``)."""

    def covered_days(self, source_id: str, stream: str) -> set[date]: ...


@dataclass(frozen=True, slots=True)
class ScanResult:
    requeued_days: int
    permanent_days: int
    closed_days: int
    jobs: int


def scan_stream(plan: StreamPlan, coverage: Coverage, queue: JobQueue, now: datetime) -> ScanResult:
    today = now.date()
    newest = today - timedelta(days=plan.publication_lag_days)
    covered = coverage.covered_days(plan.source_id, plan.stream)
    starts = [d for d in (plan.expected_from, min(covered, default=None)) if d is not None]
    if not starts or min(starts) > newest:
        return ScanResult(0, 0, 0, 0)
    expected = day_range(min(starts), newest)
    missing = [d for d in expected if d not in covered]
    # The oldest day the source still serves; anything older is gone at the source.
    oldest_held = today - timedelta(days=plan.retention_days) if plan.retention_days is not None else None
    lost = [d for d in missing if oldest_held is not None and d < oldest_held]
    open_days = [d for d in missing if d not in set(lost)]

    queue.record_gaps(
        [GapRecord(plan.source_id, plan.stream, d, GapStatus.PERMANENT, REASON_CLOSED) for d in lost]
        + [GapRecord(plan.source_id, plan.stream, d, GapStatus.OPEN, REASON_REQUEUED) for d in open_days],
        now,
    )
    closed = queue.close_open_gaps(plan.source_id, plan.stream, [d for d in expected if d in covered])
    queued = 0
    for start, end in _runs(open_days):
        for window in chunks_newest_first(start, end, plan.max_window_days):
            job = queue.enqueue(
                JobKind.GAP_FILL,
                plan.source_id,
                plan.stream,
                priority=Priority.GAP_FILL,
                now=now,
                window=window,
            )
            queued += job is not None
    return ScanResult(len(open_days), len(lost), closed, queued)


def scan_all(
    plans: Sequence[StreamPlan], coverage: Coverage, queue: JobQueue, now: datetime
) -> dict[tuple[str, str], ScanResult]:
    return {(p.source_id, p.stream): scan_stream(p, coverage, queue, now) for p in plans}


def _runs(days: Sequence[date]) -> list[tuple[date, date]]:
    """Contiguous runs of sorted days."""
    runs: list[tuple[date, date]] = []
    for day in sorted(days):
        if runs and runs[-1][1] + timedelta(days=1) == day:
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day, day))
    return runs
