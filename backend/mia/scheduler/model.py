# SPDX-License-Identifier: AGPL-3.0-only

"""Scheduler value types: priorities, jobs, stream plans and time helpers."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import IntEnum, StrEnum
from typing import Final

Clock = Callable[[], datetime]

INTERNAL_SOURCE: Final = "mia"
GAP_SCAN_STREAM: Final = "gap_scan"
LAKE_MAINTENANCE_STREAM: Final = "lake_maintenance"


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_text(moment: datetime) -> str:
    """Fixed-width ISO 8601 UTC text, so string order is time order in SQLite."""
    if moment.tzinfo is None:
        raise ValueError("scheduler times must be timezone-aware")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def from_text(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


class Priority(IntEnum):
    """Lower runs first. Backfill is the lowest so a new user sees current data first (blueprint §9.2)."""

    MANUAL = 0  # sync_request
    PULL = 10  # scheduled incremental pull
    GAP_FILL = 20  # re-pull of a missed day before the source's retention window closes (V-06)
    MAINTENANCE = 30  # daily gap scan and lake maintenance (compaction, retention)
    BACKFILL = 40


class JobKind(StrEnum):
    PULL = "pull"
    BACKFILL = "backfill"
    GAP_FILL = "gap_fill"
    GAP_SCAN = "gap_scan"
    LAKE_MAINTENANCE = "lake_maintenance"  # daily compaction and retention (P1.15)
    REPO_SYNC = "repo_sync"  # hourly git fetch of a bound repository; source = its GitHub connection (P8.02)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class GapStatus(StrEnum):
    OPEN = "open"  # missing, re-queued while the source still holds the day
    PERMANENT = "permanent"  # the source's retention window closed before the day was pulled


@dataclass(frozen=True, slots=True)
class Job:
    job_id: int
    kind: JobKind
    source_id: str
    stream: str
    window_start: date | None
    window_end: date | None
    priority: int
    attempts: int  # runs started so far, including the current one while running
    status: JobStatus


@dataclass(frozen=True, slots=True)
class StreamPlan:
    """What the scheduler needs from a stream declaration (connector framework, T-03).

    ``expected_from`` is the first day MIA must hold (the connection date or the backfill frontier);
    ``retention_days`` is how long the source keeps a day (V-06); the newest expected day is
    ``today - publication_lag_days``.
    """

    source_id: str
    stream: str
    every: timedelta
    max_window_days: int
    expected_from: date | None = None
    retention_days: int | None = None
    publication_lag_days: int = 1

    def __post_init__(self) -> None:
        if self.max_window_days < 1:
            raise ValueError("max_window_days must be at least 1")
        if self.every <= timedelta(0):
            raise ValueError("a stream schedule needs a positive interval")
        if self.source_id == INTERNAL_SOURCE:
            raise ValueError(f"source id {INTERNAL_SOURCE!r} is reserved for the scheduler")


def chunks_newest_first(oldest: date, newest: date, max_days: int) -> list[tuple[date, date]]:
    """Split ``[oldest, newest]`` into inclusive windows of at most ``max_days``, newest window first."""
    if max_days < 1:
        raise ValueError("max_days must be at least 1")
    windows: list[tuple[date, date]] = []
    end = newest
    while end >= oldest:
        start = max(oldest, end - timedelta(days=max_days - 1))
        windows.append((start, end))
        end = start - timedelta(days=1)
    return windows
