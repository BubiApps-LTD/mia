# SPDX-License-Identifier: AGPL-3.0-only

"""Per-source dispatch buckets: a token bucket on job starts plus a concurrency limit, per lane.

The bucket keeps one source's jobs from starving the others and from bursting its quota; request-level
rate limits inside a job belong to ``connectors/base`` (P1.11), so a bucket is never derived from a
connector's ``rate_limit``.

**Lanes (P11.36).** A source has two lanes: the *incremental* lane (priority ≤ ``Priority.PULL``: "Sync now"
and scheduled pulls) and the *background* lane (gap fills, maintenance and backfill). Each lane has its own
tokens and its own ``max_concurrent``, so a source's own backfill never blocks its manual or scheduled pull.
A rate-limit penalty holds back both lanes.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class BucketPolicy:
    capacity: float = 1.0  # burst of job starts
    refill_per_second: float = 1.0 / 60.0  # sustained job starts per second
    max_concurrent: int = 1  # running jobs per lane

    def __post_init__(self) -> None:
        if self.capacity < 1 or self.refill_per_second <= 0 or self.max_concurrent < 1:
            raise ValueError("a bucket needs capacity >= 1, a positive refill rate and max_concurrent >= 1")


class _Lane:
    def __init__(self, policy: BucketPolicy, now: datetime) -> None:
        self.policy = policy
        self.tokens = policy.capacity
        self.last = now
        self.running = 0

    def refill(self, now: datetime) -> None:
        elapsed = max(0.0, (now - self.last).total_seconds())
        self.tokens = min(self.policy.capacity, self.tokens + elapsed * self.policy.refill_per_second)
        self.last = max(self.last, now)


class SourceBucket:
    def __init__(self, policy: BucketPolicy, now: datetime) -> None:
        self.policy = policy
        self._lanes = {True: _Lane(policy, now), False: _Lane(policy, now)}  # incremental?

    @property
    def running(self) -> int:
        return sum(lane.running for lane in self._lanes.values())

    def can_start(self, now: datetime, *, incremental: bool = False) -> bool:
        lane = self._lanes[incremental]
        lane.refill(now)
        return lane.running < self.policy.max_concurrent and lane.tokens >= 1.0

    def start(self, now: datetime, *, incremental: bool = False) -> None:
        if not self.can_start(now, incremental=incremental):
            raise RuntimeError("the source bucket has no free slot")
        lane = self._lanes[incremental]
        lane.tokens -= 1.0
        lane.running += 1

    def finish(self, *, incremental: bool = False) -> None:
        lane = self._lanes[incremental]
        lane.running = max(0, lane.running - 1)

    def penalize(self, now: datetime, seconds: float) -> None:
        """A source asked us to wait (rate limit): no new start in either lane for ``seconds``."""
        for lane in self._lanes.values():
            lane.refill(now)
            lane.tokens = min(lane.tokens, 1.0 - seconds * lane.policy.refill_per_second)
