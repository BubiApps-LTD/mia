# SPDX-License-Identifier: AGPL-3.0-only

"""Request rate-limit buckets of the base HTTP client (blueprint §9.1 ``rate_limit``).

Each connection gets a bucket built from its ``connector.yaml`` policy: a per-second token bucket plus an
optional rolling hourly budget. ``acquire`` waits (through an injected async sleep) until a request may go; a
rate-limit answer from the source pauses the bucket for the wait it asked for. The scheduler's source
buckets limit job starts; this one limits requests inside a job.
"""

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import timedelta

from mia.connectors.base.errors import RateLimited
from mia.connectors.base.spec import RateLimitSpec

Monotonic = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]

HOUR = 3600.0


class RequestBucket:
    def __init__(
        self,
        policy: RateLimitSpec,
        *,
        clock: Monotonic = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.policy = policy
        self._clock = clock
        self._sleep = sleep
        self._capacity = max(1.0, policy.requests_per_second)
        self._tokens = self._capacity
        self._last = clock()
        self._paused_until = 0.0
        self._hour: deque[float] = deque()

    def _wait_needed(self, now: float) -> float:
        self._tokens = min(
            self._capacity, self._tokens + (now - self._last) * self.policy.requests_per_second
        )
        self._last = now
        wait = max(0.0, self._paused_until - now)
        if self._tokens < 1.0:
            wait = max(wait, (1.0 - self._tokens) / self.policy.requests_per_second)
        if self.policy.requests_per_hour is not None:
            while self._hour and self._hour[0] <= now - HOUR:
                self._hour.popleft()
            if len(self._hour) >= self.policy.requests_per_hour:
                wait = max(wait, self._hour[0] + HOUR - now)
        return wait

    async def acquire(self) -> float:
        """Block until one request may go; return the seconds waited.

        A wait longer than the policy's ``max_inline_wait`` (an exhausted hourly budget, a long pause the
        source asked for) raises ``RateLimited`` instead, so the scheduler re-queues the job.
        """
        waited = 0.0
        while True:
            # check-and-take has no await in between, so tasks sharing the bucket cannot race
            now = self._clock()
            wait = self._wait_needed(now)
            if wait <= 0:
                self._tokens -= 1.0
                if self.policy.requests_per_hour is not None:
                    self._hour.append(now)
                return waited
            if wait > self.policy.max_inline_wait.total_seconds():
                raise RateLimited("request budget exhausted", retry_after=timedelta(seconds=wait))
            await self._sleep(wait)
            waited += wait

    def pause(self, wait: timedelta) -> None:
        """The source asked to wait: no request leaves this bucket before ``wait`` has passed."""
        self._paused_until = max(self._paused_until, self._clock() + wait.total_seconds())
