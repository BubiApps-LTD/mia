# SPDX-License-Identifier: AGPL-3.0-only

"""Per-source dispatch buckets: a token bucket on job starts plus a concurrency limit.

The bucket keeps one source's jobs from starving the others and from bursting its quota; request-level
rate limits inside a job belong to ``connectors/base`` (P1.11).
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class BucketPolicy:
    capacity: float = 1.0  # burst of job starts
    refill_per_second: float = 1.0 / 60.0  # sustained job starts per second
    max_concurrent: int = 1

    def __post_init__(self) -> None:
        if self.capacity < 1 or self.refill_per_second <= 0 or self.max_concurrent < 1:
            raise ValueError("a bucket needs capacity >= 1, a positive refill rate and max_concurrent >= 1")


class SourceBucket:
    def __init__(self, policy: BucketPolicy, now: datetime) -> None:
        self.policy = policy
        self._tokens = policy.capacity
        self._last = now
        self.running = 0

    def _refill(self, now: datetime) -> None:
        elapsed = max(0.0, (now - self._last).total_seconds())
        self._tokens = min(self.policy.capacity, self._tokens + elapsed * self.policy.refill_per_second)
        self._last = max(self._last, now)

    def can_start(self, now: datetime) -> bool:
        self._refill(now)
        return self.running < self.policy.max_concurrent and self._tokens >= 1.0

    def start(self, now: datetime) -> None:
        if not self.can_start(now):
            raise RuntimeError("the source bucket has no free slot")
        self._tokens -= 1.0
        self.running += 1

    def finish(self) -> None:
        self.running = max(0, self.running - 1)

    def penalize(self, now: datetime, seconds: float) -> None:
        """A source asked us to wait (rate limit): no new start for ``seconds``."""
        self._refill(now)
        self._tokens = min(self._tokens, 1.0 - seconds * self.policy.refill_per_second)
