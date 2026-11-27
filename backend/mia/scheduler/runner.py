# SPDX-License-Identifier: AGPL-3.0-only

"""The in-process asyncio scheduler (ADR-0004, U-06).

Each tick queues due streams, the daily gap scan, when a handler for it is registered, the daily lake
maintenance (compaction and retention, P1.15) and whatever the registered planners find due (the hourly
repo syncs, P8.02), then starts ready jobs in queue order while each
source's bucket allows it. Handlers are the connectors' pull entry points (P1.11); they must be
idempotent (T-02) because a crash puts running jobs back in the queue.

A source can be **held** (J-09): while ``held(source_id)`` is true (its credential was rejected), none of its
streams is queued, its queued jobs wait and the daily gap scan leaves it out; ``next_due`` does not move, so
the scheduled pull is due again as soon as the hold ends. On the first tick after a hold ends, the gap scan
runs for that source at once, so the days missed while it was held are re-queued as gap fills.

**Off the event loop (P11.35).** The loop also serves the panel, ``/mcp`` and ``/healthz``, so the blocking
work of a tick runs in a worker thread (``anyio.to_thread.run_sync``): ``enqueue_due`` (the plans, the
planners and the hold-resume scan) and the daily gap scan (``scan_all``). Each scan takes its coverage once
(``scan_coverage``), so the lake index is read once per scan. ``dispatch`` stays on the loop (it starts the
job tasks) and reads only the queue's ready page. ``run`` awaits ``enqueue_due`` before it dispatches, so two
ticks never plan at once; a gap scan runs on its own snapshot of the plans.
"""

import asyncio
import dataclasses
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta

import anyio.to_thread

from mia.scheduler.buckets import BucketPolicy, SourceBucket
from mia.scheduler.gaps import Coverage, scan_all, scan_coverage, scan_stream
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
Held = Callable[[str], bool]
Planner = Callable[[JobQueue, datetime], int]
"""Queues its own due jobs on every tick and returns how many it queued (e.g. hourly repo syncs, P8.02)."""
Plans = Sequence[StreamPlan] | Callable[[], Sequence[StreamPlan]]
"""Fixed stream plans, or a callable asked on every tick (the app's saved connections change at runtime,
P11.13)."""

MAX_ATTEMPTS = 5  # transient errors: exponential backoff + jitter, at most 5 attempts (blueprint §9.3)
BACKOFF_BASE = timedelta(seconds=30)
GAP_SCAN_EVERY = timedelta(days=1)


class RetryLater(Exception):  # noqa: N818 - a control signal, not an error
    """The source asked to wait (rate limit, report not published yet); no attempt is used up.

    ``penalize_source``: the wait holds back every job of the source (a rate limit); a report that is not
    published yet holds back only its own job (P11.34).
    """

    def __init__(
        self, delay: timedelta, reason: str = "retry later", *, penalize_source: bool = True
    ) -> None:
        super().__init__(reason)
        self.delay = delay
        self.penalize_source = penalize_source


class StopJob(Exception):  # noqa: N818 - a control signal, not an error
    """A permanent failure (credential error, missing permission): fail now without retrying."""


class Scheduler:
    def __init__(
        self,
        queue: JobQueue,
        handlers: Mapping[JobKind, Handler],
        *,
        plans: Plans = (),
        coverage: Coverage | None = None,
        buckets: Mapping[str, BucketPolicy] | None = None,
        default_bucket: BucketPolicy | None = None,
        max_concurrency: int = 4,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_base: timedelta = BACKOFF_BASE,
        clock: Clock = utc_now,
        held: Held | None = None,
        planners: Sequence[Planner] = (),
        only_handled: bool = False,
    ) -> None:
        """``only_handled`` dispatches and recovers only the kinds in ``handlers`` (the app's scheduler, which
        runs the repo syncs, P8.02), plus the built-in gap scan when a ``coverage`` is given (P11.14): other
        queued jobs wait for the process that handles them instead of failing with "no handler". ``plans``
        may be a callable: it is asked once per tick, so a connection saved, switched off or disconnected
        since the last tick is planned accordingly (P11.13)."""
        if JobKind.GAP_SCAN in handlers:
            raise ValueError("the gap scan is built in")
        self.queue = queue
        self._handlers = dict(handlers)
        self._plan_source = plans if callable(plans) else None
        self._plans: list[StreamPlan] = [] if callable(plans) else list(plans)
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
        self._held = held
        self._holding: set[str] = set()  # plan sources held at the last tick
        self._planners = list(planners)
        # the built-in gap scan is handled whenever there is a coverage to scan (P11.14)
        handled = {*self._handlers, *((JobKind.GAP_SCAN,) if coverage is not None else ())}
        self._kinds: frozenset[JobKind] | None = frozenset(handled) if only_handled else None

    # --- planning --------------------------------------------------------------------------------------

    def enqueue_due(self) -> int:
        """Queue a pull for every stream whose ``next_due`` arrived, the gap scan and lake maintenance.

        Blocking (state reads, the plans, a hold-resume scan): ``run`` and ``run_once`` call it in a worker
        thread (P11.35)."""
        now = self._clock()
        queued = 0
        if self._plan_source is not None:
            self._plans = list(self._plan_source())
        holding = self._update_holds(now)
        for plan in self._plans:
            if plan.source_id in holding:
                continue  # stopped until the credential is renewed; next_due stays where it is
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
        for planner in self._planners:
            queued += planner(self.queue, now)
        return queued

    def _is_held(self, source_id: str) -> bool:
        return self._held is not None and source_id != INTERNAL_SOURCE and self._held(source_id)

    def _update_holds(self, now: datetime) -> set[str]:
        """The plan sources held now; a source whose hold ended since the last tick is gap-scanned at once."""
        holding = {s for s in {p.source_id for p in self._plans} if self._is_held(s)}
        resumed = self._holding - holding
        if resumed and self._coverage is not None:
            coverage = scan_coverage(self._coverage)  # one lake index read for the whole scan (P11.35)
            for plan in self._plans:
                if plan.source_id in resumed:
                    scan_stream(plan, coverage, self.queue, now)
        self._holding = holding
        return holding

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
            self.queue.recover(self._kinds)
            self._recovered = True
        now = self._clock()
        started = 0
        closed: set[str] = set()  # sources whose bucket cannot start a job now
        held: dict[str, bool] = {}  # asked once per dispatch
        while len(self._tasks) < self._max_concurrency:
            progressed = False
            batch = self.queue.ready(now, exclude_sources=closed, kinds=self._kinds)
            for job in batch:
                if len(self._tasks) >= self._max_concurrency:
                    break
                if job.source_id in closed:
                    continue
                if job.source_id not in held:
                    held[job.source_id] = self._is_held(job.source_id)
                if held[job.source_id]:
                    closed.add(job.source_id)
                    progressed = True  # its jobs wait until the hold ends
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
                    # off the loop (P11.35); on a snapshot of the plans, which the next tick may replace
                    await anyio.to_thread.run_sync(self._gap_scan, list(self._plans), self._coverage)
            else:
                handler = self._handlers.get(job.kind)
                if handler is None:
                    raise StopJob(f"no handler for {job.kind.value} jobs")
                await handler(job)
        except RetryLater as exc:
            now = self._clock()
            if exc.penalize_source:  # a rate limit: the whole source waits; NotPublished: only this job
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

    def _gap_scan(self, plans: Sequence[StreamPlan], coverage: Coverage) -> None:
        """The daily gap scan of every plan whose source is not held (blocking: runs in a worker thread)."""
        scan_all([p for p in plans if not self._is_held(p.source_id)], coverage, self.queue, self._clock())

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
        await anyio.to_thread.run_sync(self.enqueue_due)
        ran = 0
        while True:
            ran += self.dispatch()
            if not self._tasks:
                return ran
            await asyncio.gather(*list(self._tasks))

    async def run(self, stop: asyncio.Event, poll: timedelta = timedelta(seconds=5)) -> None:
        """The long-running loop of the writer process; returns after ``stop`` is set and jobs finish."""
        while not stop.is_set():
            await anyio.to_thread.run_sync(self.enqueue_due)  # off the loop (P11.35)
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
