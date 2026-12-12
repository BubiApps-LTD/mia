# SPDX-License-Identifier: AGPL-3.0-only

"""Coalesced warehouse publishing in the writer process (P11.33, ADR-0037, T-01, U-06).

Before P11.33 every pull, backfill and gap-fill job rebuilt and published the warehouse and waited for it
behind the one refresh lock, so each job held a scheduler slot for the length of a rebuild and a backfill
of hundreds of chunks ran hundreds of rebuilds. Now:

- **Dirty flag.** A pull that writes at least one lake record marks the lake dirty in ``state.sqlite``
  (``mark_dirty``): ``warehouse.dirty_since`` (the oldest write no generation holds yet),
  ``warehouse.dirty_pulled_at`` (the newest ``pulled_at``) and ``warehouse.dirty_marks`` (a counter). The
  job completes right after the lake write; it never waits on the refresh lock.
- **One publisher.** ``Publisher.run`` is a task in the writer's lifespan next to the scheduler loop. Every
  ``poll`` it publishes when the lake is dirty and either no ``pull``, ``backfill`` or ``gap_fill`` job is
  ready or running (jobs of a held connection and backfill chunks of a paused history import, P11.55, do not
  count), or the oldest unpublished write is older than
  the cap (``warehouse.publish_cap_seconds``, default 10 minutes: the freshness bound). A manual request
  (panel "Sync now", ``Publisher.request``) publishes as soon as no manual-priority pull is ready or
  running, still coalesced with everything that landed meanwhile.
- **One path.** Every other caller (``source_query_ga4``, the publish after a project deletion, the rebuild
  after an upgrade) calls ``Publisher.publish``, which marks the lake dirty first (so a failed publish is
  retried by the loop and never lost, U-09) and then rebuilds through the same refresh and its lock.
- **Clearing.** A successful publish clears the flag only when no write marked it after the rebuild started
  (the counter is unchanged); otherwise the flag stays and the next tick publishes the rest. It records the
  newest lake ``pulled_at`` the rebuild saw (``warehouse.published_pulled_at``).
- **Job visibility (P11.47).** Before each rebuild the publisher records its build start
  (``warehouse.build_started_at``); after a successful publish it sets ``jobs.published_generation`` to the
  new generation on every ``done`` pull, backfill and gap-fill job that finished before that moment and has
  none yet (``mark_published_jobs``). A job completes right after its lake write (above), so its
  ``finished_at`` is the pull-end time and the rebuild that started after it holds its data. ``sync_status``
  reads it as the job's ``visible`` flag.
- **A job without a lake write (P11.62).** A pull that writes no record (a window wholly older than the
  source keeps, a connector that finds nothing new) marks nothing dirty, so no publish would ever hold it.
  The pull handler marks such a job at once with the current generation (``mark_job_published_now``): the
  published warehouse already holds everything the job has to show. While the lake is dirty it does not:
  the job may stand on unpublished writes of an earlier run of it, so the next publish marks it: the job is
  recorded with the dirty counter after its deferral, and a publish whose rebuild read that counter marks it
  even when the scheduler records it ``done`` only after the rebuild started (``mark_deferred_jobs``).
  The publish records its generation and that counter with the publish record
  (``warehouse.published_marks``), so a stop before the deferred marks is settled on the next start
  (``settle_deferred_jobs``, P11.69); a folder an older version left without that record is settled
  against the current generation while the lake is clean (P11.70).
  Without a published generation the job waits for the first publish like any other. ``JobQueue.claim``
  clears the mark, so a job run again (a crash between the mark and ``done``) is marked by what that run does.
- **Recovery.** On start the publisher compares the lake's newest ``pulled_at`` (manifest file names) with
  ``warehouse.published_pulled_at`` (before P11.33: the current generation's ``published_at``), and the
  number of pull records with ``warehouse.published_pulls``, the number the newest publish saw before its
  rebuild: a newer pull, or a pull committed with an older ``pulled_at`` than one already published (an
  agent's GA4 answer that waited for its lake write, P17 review r2), marks the lake dirty, so a flag lost in
  a crash is published once. Pull records are never deleted, so their number only grows.

A failed rebuild leaves the flag set; P11.32's publish state and backoff (``refresh_warehouse``) decide when
the next attempt builds anything. The last good generation keeps serving (ADR-0022).

**An owed erasure** (P17 review r2). A pull that links an id to an erased person owes the erasure of the rows
the lake already held of it (``mia.lake.erasure.erase_pending_in_service``). Every tick runs it first, in the
publisher's worker thread (never on the event loop), when one is owed; a failure is retried after 30 s,
doubling up to an hour.
"""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import anyio.to_thread
from sqlalchemy import Engine, select, update

from mia.lake.manifest import MANIFEST_DIR
from mia.scheduler.model import JobKind, JobStatus, Priority, to_text, utc_now
from mia.scheduler.queue import JobQueue
from mia.state.generations import GenerationStore
from mia.state.schema import jobs
from mia.state.settings import get_setting, set_setting
from mia.warehouse.publish_state import PublishDeferredError

__all__ = [
    "BUILD_STARTED_KEY",
    "CAP_KEY",
    "DEFAULT_CAP",
    "DIRTY_SINCE_KEY",
    "ERASE_RETRY_FIRST",
    "ERASE_RETRY_MAX",
    "PUBLISHED_MARKS_KEY",
    "PUBLISHED_PULLED_AT_KEY",
    "PUBLISHED_PULLS_KEY",
    "Dirty",
    "Publisher",
    "lake_pulls",
    "mark_deferred_jobs",
    "mark_dirty",
    "mark_job_published_now",
    "mark_published_jobs",
    "newest_lake_pull",
    "publish_cap",
    "read_dirty",
    "settle_deferred_jobs",
]

log = logging.getLogger(__name__)

DIRTY_SINCE_KEY: Final = "warehouse.dirty_since"
DIRTY_PULLED_AT_KEY: Final = "warehouse.dirty_pulled_at"
DIRTY_MARKS_KEY: Final = "warehouse.dirty_marks"
PUBLISHED_PULLED_AT_KEY: Final = "warehouse.published_pulled_at"
PUBLISHED_PULLS_KEY: Final = "warehouse.published_pulls"
"""The number of lake pull records the newest successful publish saw before its rebuild (P17 review r2)."""
DEFERRED_JOBS_KEY: Final = "warehouse.deferred_jobs"
"""Jobs that wrote nothing while the lake was dirty (P11 review r2): ``[job_id, started_at, marks]`` each,
where ``marks`` is the dirty counter after the job's deferral; a rebuild that read a counter at least that
high started after the lake held the job's data."""
PUBLISHED_MARKS_KEY: Final = "warehouse.published_marks"
"""``[generation, marks]`` of the newest successful publish (P11.69): its rebuild read the dirty counter
``marks``, so ``generation`` holds every deferred job whose deferral that counter includes. Written with the
publish record, so a restart settles deferrals a stop before ``mark_deferred_jobs`` left behind."""
BUILD_STARTED_KEY: Final = "warehouse.build_started_at"
"""When the newest rebuild started (P11.47): jobs that finished before it are in its generation."""
CAP_KEY: Final = "warehouse.publish_cap_seconds"
DEFAULT_CAP: Final = timedelta(minutes=10)
"""The freshness bound: a pull is published at most this long after it was written, also while a long
backfill keeps the queue busy."""
DEFAULT_POLL: Final = timedelta(seconds=5)
ERASE_RETRY_FIRST: Final = timedelta(seconds=30)
ERASE_RETRY_MAX: Final = timedelta(hours=1)
"""The retry delay of an owed erasure that failed (``Publisher.erase_pending``): doubling up to this."""

BUSY_KINDS: Final = frozenset({JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL})
"""The job kinds that write a connection's data to the lake (``mia.connectors.pulls.PULL_KINDS``)."""

_STAMP: Final = "%Y%m%dT%H%M%S%fZ"  # mia.lake.writer: pull=<pulled_at>-<uuid>.json
_LOCK = threading.Lock()  # the flag's read-modify-write in this (the only writer) process

Refresh = Callable[[Engine], int]
Held = Callable[[str], bool]


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


# --- the dirty flag -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Dirty:
    since: datetime
    """The oldest write no published generation holds yet."""
    pulled_at: datetime | None
    marks: int


def read_dirty(engine: Engine) -> Dirty | None:
    """The unpublished writes of the lake, or ``None`` when the published generation holds them all."""
    since = _parse(get_setting(engine, DIRTY_SINCE_KEY))
    if since is None:
        return None
    marks = get_setting(engine, DIRTY_MARKS_KEY)
    newest = _parse(get_setting(engine, DIRTY_PULLED_AT_KEY))
    return Dirty(since, newest, marks if isinstance(marks, int) else 0)


def mark_dirty(engine: Engine, now: datetime, pulled_at: datetime | None = None) -> None:
    """Record a lake write (or an owed publish) that no generation holds yet."""
    with _LOCK:
        if _parse(get_setting(engine, DIRTY_SINCE_KEY)) is None:
            set_setting(engine, DIRTY_SINCE_KEY, _iso(now))
        if pulled_at is not None:
            newest = _parse(get_setting(engine, DIRTY_PULLED_AT_KEY))
            if newest is None or pulled_at > newest:
                set_setting(engine, DIRTY_PULLED_AT_KEY, _iso(pulled_at))
        marks = get_setting(engine, DIRTY_MARKS_KEY)
        set_setting(engine, DIRTY_MARKS_KEY, (marks if isinstance(marks, int) else 0) + 1)


def _published(
    engine: Engine, generation: int, marks: int, newest: datetime | None, pulls: int | None = None
) -> bool:
    """After a successful publish: clear the flag unless a write marked it since ``marks`` was read.

    The publish (``generation`` and the counter its rebuild read) is recorded first, so the deferred jobs
    it holds are marked on the next start when the process stops before ``mark_deferred_jobs`` (P11.69).
    ``newest`` and ``pulls``: the lake's newest ``pulled_at`` and number of pull records before the
    rebuild (``recover``)."""
    with _LOCK:
        set_setting(engine, PUBLISHED_MARKS_KEY, [int(generation), int(marks)])
        if newest is not None:
            set_setting(engine, PUBLISHED_PULLED_AT_KEY, _iso(newest))
        if pulls is not None:
            set_setting(engine, PUBLISHED_PULLS_KEY, int(pulls))
        current = get_setting(engine, DIRTY_MARKS_KEY)
        if (current if isinstance(current, int) else 0) != marks:
            return False
        for key in (DIRTY_SINCE_KEY, DIRTY_PULLED_AT_KEY):
            set_setting(engine, key, None)
        return True


def mark_published_jobs(engine: Engine, generation: int, build_started: datetime) -> int:
    """After a successful publish: every ``done`` lake-writing job that finished at or before the rebuild's
    start (a job completes after its lake write) is in ``generation`` (P11.47). Jobs already marked keep the
    generation that first held them."""
    j = jobs.c
    stmt = (
        update(jobs)
        .where(
            j.status == JobStatus.DONE.value,
            j.kind.in_(sorted(k.value for k in BUSY_KINDS)),
            j.published_generation.is_(None),
            j.finished_at.is_not(None),
            j.finished_at <= to_text(build_started),
        )
        .values(published_generation=int(generation))
    )
    with engine.begin() as conn:
        return int(conn.execute(stmt).rowcount or 0)


def mark_job_published_now(engine: Engine, job_id: int) -> int | None:
    """A job that wrote no lake record (P11.62): its data is the current generation's; returns that
    generation, or ``None`` when none is published yet (the first publish marks the job). A mark already set
    is kept.

    While the lake holds writes no generation holds yet (``read_dirty``), the job is not marked: its run may
    have found days an earlier run of it wrote before the process stopped (a backfill whose parts are
    already in the lake), and the current generation does not hold them. The next publish marks it
    (``mark_published_jobs``); the dirty counter is bumped so a rebuild that started before the job finished
    does not clear the flag the job waits on (P11 review r1). The job is also recorded with that counter
    (``DEFERRED_JOBS_KEY``): a rebuild that read the counter after the deferral holds the job's data even
    when the scheduler records the job ``done`` only after the rebuild started, so that publish marks it
    (``mark_deferred_jobs``, P11 review r2)."""
    with _LOCK:
        if _parse(get_setting(engine, DIRTY_SINCE_KEY)) is not None:
            marks = get_setting(engine, DIRTY_MARKS_KEY)
            bumped = (marks if isinstance(marks, int) else 0) + 1
            set_setting(engine, DIRTY_MARKS_KEY, bumped)
            with engine.connect() as conn:
                started = conn.execute(select(jobs.c.started_at).where(jobs.c.job_id == int(job_id))).scalar()
            if isinstance(started, str):
                deferred = _deferred(engine)
                deferred.append([int(job_id), started, bumped])
                set_setting(engine, DEFERRED_JOBS_KEY, deferred)
            return None
    current = GenerationStore(engine).current()
    if current is None:
        return None
    j = jobs.c
    stmt = (
        update(jobs)
        .where(j.job_id == int(job_id), j.published_generation.is_(None))
        .values(published_generation=int(current.n))
    )
    with engine.begin() as conn:
        conn.execute(stmt)
    return int(current.n)


def _as_int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _deferred(engine: Engine) -> list[list[object]]:
    value = get_setting(engine, DEFERRED_JOBS_KEY)
    if not isinstance(value, list):
        return []
    return [
        list(entry)
        for entry in value
        if isinstance(entry, list)
        and len(entry) == 3
        and isinstance(entry[0], int)
        and isinstance(entry[1], str)
        and isinstance(entry[2], int)
    ]


def mark_deferred_jobs(engine: Engine, generation: int, marks: int) -> int:
    """After a successful publish whose rebuild read the dirty counter ``marks``: every deferred job
    (``mark_job_published_now``) whose deferral that counter includes is in ``generation`` (P11 review r2).

    Only the run that deferred is marked (its ``started_at`` is unchanged; a run claimed again decides by
    its own writes), and only while it is running or ``done``. The entries the counter includes are dropped;
    later ones wait for the next publish."""
    j = jobs.c
    count = 0
    with _LOCK:
        deferred = _deferred(engine)
        held = [entry for entry in deferred if _as_int(entry[2]) <= marks]
        if not held:
            return 0
        with engine.begin() as conn:
            for job_id, started, _ in held:
                stmt = (
                    update(jobs)
                    .where(
                        j.job_id == job_id,
                        j.started_at == started,
                        j.status.in_((JobStatus.RUNNING.value, JobStatus.DONE.value)),
                        j.published_generation.is_(None),
                    )
                    .values(published_generation=int(generation))
                )
                count += int(conn.execute(stmt).rowcount or 0)
        set_setting(engine, DEFERRED_JOBS_KEY, [entry for entry in deferred if _as_int(entry[2]) > marks])
    return count


def settle_deferred_jobs(engine: Engine) -> int:
    """After a restart: mark the deferred jobs the newest successful publish holds (P11.69).

    A stop between the publish record (``_published``) and ``mark_deferred_jobs`` leaves deferrals the
    published generation already holds; with the flag cleared and the newest lake pull published, no
    publish follows to mark them. Entries the recorded counter does not include wait for the next publish.

    A data folder of a version before P11.69 holds no ``published_marks`` (P11.70). While its flag is clear,
    the dirty counter has not moved since the publish that cleared it (only a dirty lake bumps it), so the
    current generation holds every deferral that counter includes; while the lake is dirty, the owed
    publish marks them."""
    value = get_setting(engine, PUBLISHED_MARKS_KEY)
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
    ):
        generation, marks = value
        return mark_deferred_jobs(engine, generation, marks)
    if not _deferred(engine) or read_dirty(engine) is not None:
        return 0
    current = GenerationStore(engine).current()
    if current is None:
        return 0
    return mark_deferred_jobs(engine, int(current.n), _as_int(get_setting(engine, DIRTY_MARKS_KEY)))


def publish_cap(engine: Engine) -> timedelta:
    value = get_setting(engine, CAP_KEY)
    if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        return timedelta(seconds=float(value))
    return DEFAULT_CAP


def lake_pulls(lake: Path) -> tuple[datetime | None, int]:
    """The newest ``pulled_at`` of the lake's pull records and their number, read from the manifest file
    names (one listing)."""
    root = lake / MANIFEST_DIR
    if not root.is_dir():
        return None, 0
    newest: datetime | None = None
    count = 0
    for path in root.rglob("pull=*.json"):
        count += 1
        stamp = path.name.removeprefix("pull=").split("-", 1)[0]
        try:
            moment = datetime.strptime(stamp, _STAMP).replace(tzinfo=UTC)
        except ValueError:
            continue
        if newest is None or moment > newest:
            newest = moment
    return newest, count


def newest_lake_pull(lake: Path) -> datetime | None:
    """The newest ``pulled_at`` of the lake's pull records, read from the manifest file names."""
    return lake_pulls(lake)[0]


# --- the publisher ------------------------------------------------------------------------------------------


class Publisher:
    """The writer's one warehouse publisher; ``refresh`` rebuilds and publishes (``refresh_warehouse``)."""

    def __init__(
        self,
        refresh: Refresh,
        lake: Path,
        *,
        clock: Callable[[], datetime] = utc_now,
        held: Held | None = None,
        history_paused: Callable[[], Collection[str]] | None = None,
        erase_pending: Callable[[Engine], object] | None = None,
    ) -> None:
        self._refresh = refresh
        self._lake = lake
        self._clock = clock
        self.held = held
        self.history_paused = history_paused  # P11.55: their queued backfill chunks wait
        self.erase_pending = erase_pending
        """The erasure a pull owes (``mia.lake.erasure.erase_pending_in_service``, P17 review r2): run first
        in every tick, in the publisher's worker thread, never on the event loop."""
        self._erase_failures = 0
        self._erase_retry_at: datetime | None = None
        self._requested = False
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # --- callers --------------------------------------------------------------------------------------

    def request(self) -> None:
        """A manual sync: publish as soon as no manual pull is ready or running (panel "Sync now")."""
        self._requested = True
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            with contextlib.suppress(RuntimeError):  # the loop has closed: nothing waits any more
                loop.call_soon_threadsafe(wake.set)

    def publish(self, engine: Engine) -> int:
        """Publish now through the one refresh path (runs in a worker thread); returns the generation.

        The publish is owed until it succeeds: a failure (or a backoff refusal) leaves the lake dirty, so
        the publisher's loop tries again. Raises what the refresh raises."""
        mark_dirty(engine, self._clock())
        return self._publish(engine)

    def _publish(self, engine: Engine) -> int:
        dirty = read_dirty(engine)
        marks = dirty.marks if dirty is not None else 0
        newest, pulls = lake_pulls(self._lake)
        started = self._clock()
        set_setting(engine, BUILD_STARTED_KEY, _iso(started))
        generation = self._refresh(engine)
        _published(engine, generation, marks, newest, pulls)
        mark_published_jobs(engine, generation, started)
        mark_deferred_jobs(engine, generation, marks)
        return generation

    # --- the loop -------------------------------------------------------------------------------------

    def _busy(self, queue: JobQueue, now: datetime, *, manual_only: bool) -> bool:
        def counts(priority: int) -> bool:
            return not manual_only or priority == Priority.MANUAL

        for job in queue.jobs(status=JobStatus.RUNNING):
            if job.kind in BUSY_KINDS and counts(job.priority):
                return True
        excluded: set[str] = set()
        paused = tuple(self.history_paused()) if self.history_paused is not None else ()
        while True:
            batch = queue.ready(
                now, limit=100, exclude_sources=excluded, kinds=BUSY_KINDS, skip_backfill_of=paused
            )
            if not batch:
                return False
            progressed = False
            for job in batch:
                if job.source_id in excluded:
                    continue
                if self.held is not None and self.held(job.source_id):
                    excluded.add(job.source_id)  # a held connection's jobs wait; they keep nothing back
                    progressed = True
                    continue
                if counts(job.priority):
                    return True
            if not progressed:
                return False  # only other priorities are ready (manual_only)

    def due(self, engine: Engine) -> bool:
        """Whether the loop publishes now."""
        now = self._clock()
        queue = JobQueue(engine)
        dirty = read_dirty(engine)
        if dirty is None:
            if self._requested and not self._busy(queue, now, manual_only=True):
                self._requested = False  # the manual pulls wrote nothing: nothing to publish
            return False
        if now - dirty.since >= publish_cap(engine):
            return True
        if not self._busy(queue, now, manual_only=False):
            return True
        return self._requested and not self._busy(queue, now, manual_only=True)

    def _erase_owed(self, engine: Engine) -> None:
        """Run the erasure a pull owes (``erase_pending``); a failure is logged and retried with a growing
        delay (30 s doubling to an hour), so a refused rebuild does not repeat every tick. Never raises."""
        if self.erase_pending is None:
            return
        now = self._clock()
        if self._erase_retry_at is not None and now < self._erase_retry_at:
            return
        try:
            self.erase_pending(engine)
        except Exception:
            self._erase_failures += 1
            delay = min(ERASE_RETRY_FIRST * 2 ** (self._erase_failures - 1), ERASE_RETRY_MAX)
            self._erase_retry_at = now + delay
            log.exception("erasing the rows of an id a pull linked to an erased person failed; retried later")
        else:
            self._erase_failures = 0
            self._erase_retry_at = None

    def tick(self, engine: Engine) -> int | None:
        """Run an owed erasure, then publish when due; returns the published generation, else ``None``.
        Never raises."""
        self._erase_owed(engine)
        if not self.due(engine):
            return None
        self._requested = False
        try:
            return self._publish(engine)
        except PublishDeferredError as exc:
            log.debug("warehouse publish deferred: %s", exc)
        except Exception:
            # refresh_warehouse recorded the failure (P11.32); the lake stays dirty and the next tick retries
            log.exception("warehouse publish failed; the pulled data stays in the lake until the next one")
        return None

    def recover(self, engine: Engine) -> bool:
        """After a restart: mark the lake dirty when it holds a pull the published warehouse does not: one
        newer than the published one, or more pull records than the newest publish saw (a pull committed
        with an older ``pulled_at``, P17 review r2). When no publish has recorded its pull count yet (an
        upgraded installation, P17.38), it publishes once so such a pull is not missed.

        It first settles the deferred jobs the newest publish already holds (``settle_deferred_jobs``)."""
        settled = settle_deferred_jobs(engine)
        if settled:
            log.info("marked %d deferred job(s) the published warehouse already holds", settled)
        if read_dirty(engine) is not None:
            return False
        newest, pulls = lake_pulls(self._lake)
        if newest is None:
            return False
        published = _parse(get_setting(engine, PUBLISHED_PULLED_AT_KEY))
        if published is None:
            current = GenerationStore(engine).current()
            published = current.published_at if current is not None else None
        seen = get_setting(engine, PUBLISHED_PULLS_KEY)
        # no count yet (the newest publish predates it, an upgraded installation, P17.38): a pull committed
        # with an older pulled_at cannot be ruled out, so publish once; that publish records the count
        more = isinstance(seen, bool) or not isinstance(seen, int) or pulls > seen
        if published is not None and newest <= published and not more:
            return False
        mark_dirty(engine, self._clock(), newest)
        log.info("the lake holds a pull the published warehouse does not; it is published")
        return True

    async def run(self, engine: Engine, stop: asyncio.Event, poll: timedelta = DEFAULT_POLL) -> None:
        """The publisher task of the writer's lifespan; returns once ``stop`` is set."""
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        try:
            await anyio.to_thread.run_sync(self.recover, engine)
        except Exception:
            log.exception("checking the lake for unpublished pulls failed")
        while not stop.is_set():
            self._wake.clear()
            try:
                await anyio.to_thread.run_sync(self.tick, engine)
            except Exception:
                log.exception("the warehouse publisher stopped on an error; it goes on at the next tick")
            waiters: Collection[asyncio.Task[object]] = {
                asyncio.ensure_future(stop.wait()),
                asyncio.ensure_future(self._wake.wait()),
            }
            await asyncio.wait(waiters, timeout=poll.total_seconds(), return_when=asyncio.FIRST_COMPLETED)
            for waiter in waiters:
                waiter.cancel()
