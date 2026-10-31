# SPDX-License-Identifier: AGPL-3.0-only

"""The in-process asyncio scheduler (ADR-0004, U-06).

Each tick queues due streams, the daily gap scan and, when a handler for it is registered, the daily lake
maintenance (compaction and retention, P1.15), then starts ready jobs in queue order while each
source's bucket allows it. Handlers are the connectors' pull entry points (P1.11); they must be
idempotent (T-02) because a crash puts running jobs back in the queue.
"""

import asyncio
import dataclasses
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta

from mia.scheduler.buckets import BucketPolicy, SourceBucket
from mia.scheduler.gaps import Coverage, scan_all
from mia.scheduler.model import (
    GAP_SCAN_STREAM,
    INTERNAL_SOURCE,
    LAKE_MAINTENANCE_STREAM,
    Clock,
    Job,
    JobKind,
    JobStatus,
    Priority,
    StreamPlan,
    from_text,
    utc_now,
)
from mia.scheduler.queue import JobQueue

log = logging.getLogger(__name__)

Handler = Callable[[Job], Awaitable[None]]

MAX_ATTEMPTS = 5  # transient errors: exponential backoff + jitter, at most 5 attempts (blueprint §9.3)
BACKOFF_BASE = timedelta(seconds=30)
GAP_SCAN_EVERY = timedelta(days=1)


class RetryLater(Exception):  # noqa: N818 - a control signal, not an error
    """The source asked to wait (rate limit, report not published yet); no attempt is used up."""

    def __init__(self, delay: timedelta, reason: str = "retry later") -> None:
        super().__init__(reason)
        self.delay = delay


class StopJob(Exception):  # noqa: N818 - a control signal, not an error
    """A permanent failure (credential error, missing permission): fail now without retrying."""


class Scheduler:
    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[JobKind, Handler],
        *,
        plans: Sequence[StreamPlan] = (),
        coverage: Coverage | None = None,
        buckets: Mapping[str, BucketPolicy] | None = None,
        default_bucket: BucketPolicy | None = None,
        max_concurrency: int = 4,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_base: timedelta = BACKOFF_BASE,
        clock: Clock = utc_now,
    ) -> None:
        if JobKind.GAP_SCAN in handlers:
            raise ValueError("the gap scan is built in")
        self.queue = queue
        self._handlers = dict(handlers)
        self._plans = list(plans)
        self._coverage = coverage
        self._policies = dict(buckets or {})
        self._default = default_bucket or BucketPolicy()
        self._buckets: dict[str, SourceBucket] = {}
        self._max_concurrency = max_concurrency
        self._max_attempts = max_attempts
        self._backoff = backoff_base
        self._clock = clock
        self._tasks: set[asyncio.Task[None]] = set()
        self._recovered = False

    # --- planning --------------------------------------------------------------------------------------

    def enqueue_due(self) -> int:
        """Queue a pull for every stream whose ``next_due`` arrived, the gap scan and lake maintenance."""
        now = self._clock()
        queued = 0
        for plan in self._plans:
            if self._due(plan.source_id, plan.stream, now):
                queued += (
                    self.queue.enqueue(
                        JobKind.PULL, plan.source_id, plan.stream, priority=Priority.PULL, now=now
                    )
                    is not None
                )
                self.queue.set_next_due(plan.source_id, plan.stream, now + plan.every)
        if self._coverage is not None and self._due(INTERNAL_SOURCE, GAP_SCAN_STREAM, now):
            queued += (
                self.queue.enqueue(
                    JobKind.GAP_SCAN, INTERNAL_SOURCE, GAP_SCAN_STREAM, priority=Priority.MAINTENANCE, now=now
                )
                is not None
            )
            tomorrow = datetime.combine(now.date() + GAP_SCAN_EVERY, datetime.min.time(), tzinfo=now.tzinfo)
            self.queue.set_next_due(INTERNAL_SOURCE, GAP_SCAN_STREAM, tomorrow)
        if JobKind.LAKE_MAINTENANCE in self._handlers and self._due(
            INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM, now
        ):
            queued += (
                self.queue.enqueue(
                    JobKind.LAKE_MAINTENANCE,
                    INTERNAL_SOURCE,
                    LAKE_MAINTENANCE_STREAM,
                    priority=Priority.MAINTENANCE,
                    now=now,
                )
                is not None
            )
            tomorrow = datetime.combine(now.date() + GAP_SCAN_EVERY, datetime.min.time(), tzinfo=now.tzinfo)
            self.queue.set_next_due(INTERNAL_SOURCE, LAKE_MAINTENANCE_STREAM, tomorrow)
        return queued

    def _due(self, source_id: str, stream: str, now: datetime) -> bool:
        due = self.queue.next_due(source_id, stream)
        return due is None or from_text(due) <= now

    # --- dispatch --------------------------------------------------------------------------------------

    def _bucket(self, source_id: str, now: datetime) -> SourceBucket:
        bucket = self._buckets.get(source_id)
        if bucket is None:
            bucket = SourceBucket(self._policies.get(source_id, self._default), now)
            self._buckets[source_id] = bucket
        return bucket

    def dispatch(self) -> int:
        """Start every ready job the concurrency limit and the source buckets allow."""
        if not self._recovered:
            self.queue.recover()
            self._recovered = True
        now = self._clock()
        started = 0
        closed: set[str] = set()  # sources whose bucket cannot start a job now
        while len(self._tasks) < self._max_concurrency:
            progressed = False
            batch = self.queue.ready(now, exclude_sources=closed)
            for job in batch:
                if len(self._tasks) >= self._max_concurrency:
                    break
                if job.source_id in closed:
                    continue
                bucket = self._bucket(job.source_id, now)
                if not bucket.can_start(now):
                    closed.add(job.source_id)
                    progressed = True  # the next page leaves this source out
                    continue
                if not self.queue.claim(job.job_id, now):
                    continue
                bucket.start(now)
                job = dataclasses.replace(job, attempts=job.attempts + 1, status=JobStatus.RUNNING)
                task = asyncio.get_running_loop().create_task(self._run(job, bucket))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                started += 1
                progressed = True
            if not batch or not progressed:
                break
        return started

    async def _run(self, job: Job, bucket: SourceBucket) -> None:
        try:
            if job.kind is JobKind.GAP_SCAN:
                if self._coverage is not None:
                    scan_all(self._plans, self._coverage, self.queue, self._clock())
            else:
                handler = self._handlers.get(job.kind)
                if handler is None:
                    raise StopJob(f"no handler for {job.kind.value} jobs")
                await handler(job)
        except RetryLater as exc:
            now = self._clock()
            bucket.penalize(now, exc.delay.total_seconds())
            self.queue.retry(job.job_id, now + exc.delay, f"retry later: {exc}", count_attempt=False)
        except StopJob as exc:
            self.queue.fail(job.job_id, self._clock(), f"stopped: {exc}")
        except Exception as exc:  # any other error is transient: back off, then give up after the limit
            self._transient(job, exc)
        else:
            self.queue.complete(job.job_id, self._clock())
        finally:
            bucket.finish()

    def _transient(self, job: Job, exc: Exception) -> None:
        now = self._clock()
        attempt = job.attempts
        error = f"{type(exc).__name__}: {exc}"
        if attempt >= self._max_attempts:
            self.queue.fail(job.job_id, now, error)
            log.warning(
                "job %s (%s/%s) failed after %s attempts", job.job_id, job.source_id, job.stream, attempt
            )
            return
        self.queue.retry(job.job_id, now + backoff(attempt, self._backoff), error)

    async def run_once(self) -> int:
        """Queue due work, then run until nothing more can start now; returns the number of jobs run."""
        self.enqueue_due()
        ran = 0
        while True:
            ran += self.dispatch()
            if not self._tasks:
                return ran
            await asyncio.gather(*list(self._tasks))

    async def run(self, stop: asyncio.Event, poll: timedelta = timedelta(seconds=5)) -> None:
        """The long-running loop of the writer process; returns after ``stop`` is set and jobs finish."""
        while not stop.is_set():
            self.enqueue_due()
            self.dispatch()
            stopper: asyncio.Task[object] = asyncio.ensure_future(stop.wait())
            waiters: set[asyncio.Task[object] | asyncio.Task[None]] = {*self._tasks, stopper}
            await asyncio.wait(waiters, timeout=poll.total_seconds(), return_when=asyncio.FIRST_COMPLETED)
            stopper.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks))


def backoff(attempt: int, base: timedelta) -> timedelta:
    """Exponential backoff with full jitter on top: ``base * 2**(attempt-1) + U(0, base)``."""
    jitter: float = secrets.SystemRandom().uniform(0, base.total_seconds())
    return base * (1 << max(0, attempt - 1)) + timedelta(seconds=jitter)
