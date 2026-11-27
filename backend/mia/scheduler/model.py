# SPDX-License-Identifier: AGPL-3.0-only

"""Scheduler value types: priorities, jobs, stream plans and time helpers."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import IntEnum, StrEnum
from typing import Final
from zoneinfo import ZoneInfo

Clock = Callable[[], datetime]

INTERNAL_SOURCE: Final = "mia"
GAP_SCAN_STREAM: Final = "gap_scan"
LAKE_MAINTENANCE_STREAM: Final = "lake_maintenance"
TRANSIENT_EXHAUSTED: Final = "transient_exhausted"
"""``jobs.error_kind`` of a job that failed after its last transient attempt (P11.39)."""
RATE_LIMITED: Final = "rate_limited"
"""``jobs.error_kind`` of a queued job that waits for the source's rate limit (P11.44): "Sync now" raises its
priority but never moves its ``not_before`` ahead of the wait."""

DEFAULT_SYNC_EVERY: Final = timedelta(hours=3)
"""A connection's "Sync every" while it has none saved (ADR-0038, the owner's instruction)."""
SYNC_EVERY_MIN: Final = timedelta(hours=1)
SYNC_EVERY_MAX: Final = timedelta(hours=24)
"""The allowed range of a connection's "Sync every" (ADR-0038)."""
DAILY_FLOOR: Final = timedelta(days=1)
"""The default freshness floor of a stream published once a day (``publication_lag_days`` >= 1)."""
INTRADAY_FLOOR_CAP: Final = timedelta(hours=1)
"""An intraday stream's default floor is the smaller of its declared ``every`` and this (ADR-0038)."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def published_at(
    day: date,
    *,
    lag_days: int,
    publication_time: time | None = None,
    publication_tz: str | None = None,
    grace: timedelta = timedelta(0),
) -> datetime:
    """When the source's data of ``day`` counts as published: the start of ``day + lag_days`` in the
    stream's publication time zone (UTC when it declares none), or its declared publication time that day,
    plus the declared grace (ASC: 08:00 PT + 4 h = 12:00 PT the next day, P11.34)."""
    zone = ZoneInfo(publication_tz) if publication_tz else UTC
    moment = datetime.combine(day + timedelta(days=lag_days), publication_time or time(0), tzinfo=zone)
    return moment + grace


def newest_published_day(
    now: datetime,
    *,
    lag_days: int,
    publication_time: time | None = None,
    publication_tz: str | None = None,
    grace: timedelta = timedelta(0),
) -> date:
    """The newest source day published at ``now``: "today - lag" counted in the stream's publication time
    zone, one day earlier while today's publication moment (time + grace) has not passed yet (P11.34).

    A lag-0 stream without a publication time still gets today (intraday freshness).
    """
    if now.tzinfo is None:
        raise ValueError("scheduler times must be timezone-aware")
    zone = ZoneInfo(publication_tz) if publication_tz else UTC
    local = now.astimezone(zone)
    today = local.date()
    if publication_time is not None:
        moment = datetime.combine(today, publication_time, tzinfo=zone) + grace
        if local < moment:
            today -= timedelta(days=1)
    return today - timedelta(days=lag_days)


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
    ``retention_days`` is how long the source keeps a day (V-06); the newest expected day is the newest
    published day (``today - publication_lag_days`` in the publication time zone, after the publication
    time plus grace), and never today itself (P11.34). ``restatement_days`` is how far back a scheduled
    pull re-reads, so the gap scan leaves those days to the next scheduled pull.
    """

    source_id: str
    stream: str
    every: timedelta
    max_window_days: int
    expected_from: date | None = None
    retention_days: int | None = None
    publication_lag_days: int = 1
    publication_time: time | None = None
    publication_tz: str | None = None
    publication_grace: timedelta = timedelta(0)
    restatement_days: int = 0
    min_every: timedelta | None = None
    """The stream's freshness floor (ADR-0038); ``None`` derives it from the schedule."""

    @property
    def publishes_daily(self) -> bool:
        """The source publishes the stream once a day (``publication_lag_days`` >= 1, ADR-0038)."""
        return self.publication_lag_days >= 1

    def freshness_floor(self) -> timedelta:
        """The shortest interval the stream is ever pulled at: its declared ``min_every``, else 1 day for a
        daily-published stream and the smaller of ``every`` and 1 hour otherwise (ADR-0038)."""
        if self.min_every is not None:
            return self.min_every
        return DAILY_FLOOR if self.publishes_daily else min(self.every, INTRADAY_FLOOR_CAP)

    def next_publication(self, after: datetime) -> datetime:
        """The first publication moment (publication time + grace in the publication time zone, midnight
        when none is declared) strictly after ``after``."""
        if after.tzinfo is None:
            raise ValueError("scheduler times must be timezone-aware")
        zone = ZoneInfo(self.publication_tz) if self.publication_tz else UTC
        day = after.astimezone(zone).date() - timedelta(days=2)  # a grace can push a moment past midnight
        while True:
            moment = (
                datetime.combine(day, self.publication_time or time(0), tzinfo=zone) + self.publication_grace
            )
            if moment > after:
                return moment
            day += timedelta(days=1)

    def next_due(self, previous: datetime | None, now: datetime) -> datetime:
        """When the stream is due again after the pull queued at ``now`` (ADR-0038).

        An intraday stream advances from its previous ``next_due`` by whole intervals (no drift), to the
        first one after ``now``. A daily-published stream lands on the next publication moment (time +
        grace) at least ``every - 1 day`` after the previous due, and after ``now``."""
        base = previous if previous is not None and previous <= now else now
        if self.publishes_daily:
            return self.next_publication(max(base + self.every - DAILY_FLOOR, now))
        if previous is None or previous > now:
            return now + self.every
        steps = (now - previous) // self.every + 1
        return previous + steps * self.every

    def latest_due(self, now: datetime) -> datetime:
        """The latest ``next_due`` a pull at ``now`` would get; a stored one further out (the interval was
        shortened since) is pulled back to this."""
        return self.next_due(None, now)

    def newest_published_day(self, now: datetime) -> date:
        return newest_published_day(
            now,
            lag_days=self.publication_lag_days,
            publication_time=self.publication_time,
            publication_tz=self.publication_tz,
            grace=self.publication_grace,
        )

    def newest_expected_day(self, now: datetime) -> date:
        """The newest day the gap scan expects: the newest published day, but never the local today (a
        lag-0 stream's today is still open)."""
        zone = ZoneInfo(self.publication_tz) if self.publication_tz else UTC
        yesterday = now.astimezone(zone).date() - timedelta(days=1)
        return min(self.newest_published_day(now), yesterday)

    def __post_init__(self) -> None:
        if self.max_window_days < 1:
            raise ValueError("max_window_days must be at least 1")
        if self.every <= timedelta(0):
            raise ValueError("a stream schedule needs a positive interval")
        if self.source_id == INTERNAL_SOURCE:
            raise ValueError(f"source id {INTERNAL_SOURCE!r} is reserved for the scheduler")
        if self.min_every is not None and self.min_every <= timedelta(0):
            raise ValueError("a freshness floor must be positive")
        if self.restatement_days < 0 or self.publication_grace < timedelta(0):
            raise ValueError("restatement days and publication grace must not be negative")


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
