# SPDX-License-Identifier: AGPL-3.0-only

"""Daily gap scan (V-06): compare coverage with the expected days, re-queue or close each missing day.

A missing day the source still holds is recorded as an ``open`` gap and re-queued as a ``gap_fill`` job;
once the source's retention window has passed it, the day is recorded as a ``permanent`` gap. Covered days
close their open gaps. The scan counts days only; it computes no metric (U-01).

A coverage may offer ``for_scan()``: one scan then asks the coverage it returns for every stream, so the
lake's manifest is read once per scan instead of once per stream (P11.35, ``scan_coverage``).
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


def scan_coverage(coverage: Coverage) -> Coverage:
    """The coverage one scan asks for all its streams: ``coverage.for_scan()`` when it offers one (it reads
    the lake index once and shares it, P11.35), else ``coverage`` itself."""
    for_scan = getattr(coverage, "for_scan", None)
    if callable(for_scan):
        scanned: Coverage = for_scan()
        return scanned
    return coverage


@dataclass(frozen=True, slots=True)
class ScanResult:
    requeued_days: int
    permanent_days: int
    closed_days: int
    jobs: int


_DATA_PULLS = (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)


def scan_stream(plan: StreamPlan, coverage: Coverage, queue: JobQueue, now: datetime) -> ScanResult:
    today = now.date()
    # the publication rule of the stream, and never today itself (P11.34): a Pacific day Apple has not
    # published yet, or a lag-0 stream's open today, is not missing
    newest = plan.newest_expected_day(now)
    covered = coverage.covered_days(plan.source_id, plan.stream)
    starts = [d for d in (plan.expected_from, min(covered, default=None)) if d is not None]
    if not starts or min(starts) > newest:
        return ScanResult(0, 0, 0, 0)
    expected = day_range(min(starts), newest)
    missing = [d for d in expected if d not in covered]
    # The oldest day the source still serves; anything older is gone at the source.
    oldest_held = today - timedelta(days=plan.retention_days) if plan.retention_days is not None else None
    lost = [d for d in missing if oldest_held is not None and d < oldest_held]
    # a day an active or the next scheduled pull will read is neither a gap nor re-queued (P11.34)
    pending = _pending_days(plan, queue, now, pulled_before=bool(covered))
    open_days = [d for d in missing if d not in set(lost) and d not in pending]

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
    """Scan every plan; the coverage is taken once for the whole scan (``scan_coverage``)."""
    shared = scan_coverage(coverage)
    return {(p.source_id, p.stream): scan_stream(p, shared, queue, now) for p in plans}


def _pending_days(plan: StreamPlan, queue: JobQueue, now: datetime, *, pulled_before: bool) -> set[date]:
    """Days an active pull, backfill or gap fill of the stream, or its next scheduled pull, will read.

    A windowless pull (and the next scheduled pull of a scheduled stream) reads the newest published day
    and, once the stream holds data, at least its restatement window before it (``pulls._window``).
    """
    newest = plan.newest_published_day(now)
    reread = plan.restatement_days if pulled_before else 0
    pull_days = set(day_range(newest - timedelta(days=reread), newest))
    days: set[date] = set()
    for kind, start, end in queue.active_windows(plan.source_id, plan.stream):
        if kind not in _DATA_PULLS:
            continue
        if start is not None and end is not None:
            days.update(day_range(start, end))
        elif kind is JobKind.PULL:
            days |= pull_days
    if queue.next_due(plan.source_id, plan.stream) is not None:
        days |= pull_days
    return days


def _runs(days: Sequence[date]) -> list[tuple[date, date]]:
    """Contiguous runs of sorted days."""
    runs: list[tuple[date, date]] = []
    for day in sorted(days):
        if runs and runs[-1][1] + timedelta(days=1) == day:
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day, day))
    return runs
