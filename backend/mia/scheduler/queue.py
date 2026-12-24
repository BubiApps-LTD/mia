# SPDX-License-Identifier: AGPL-3.0-only

"""The job queue, stream schedule and gap records in ``state.sqlite`` (ADR-0004: no external queue)."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import ColumnElement, Engine, Row, and_, delete, func, select, update
from sqlalchemy.dialects.sqlite import insert

from mia.scheduler.model import (
    RATE_LIMITED,
    GapStatus,
    Job,
    JobKind,
    JobStatus,
    Priority,
    chunks_newest_first,
    from_text,
    to_text,
)
from mia.state.db import immediate
from mia.state.schema import gaps, jobs, stream_schedule
from mia.vault import REDACTOR

MAX_ERROR_CHARS = 500
_ACTIVE = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


@dataclass(frozen=True, slots=True)
class GapRecord:
    source_id: str
    stream: str
    source_date: date
    status: GapStatus
    reason: str


ManualState = Literal["queued", "promoted", "already_queued", "already_running"]


@dataclass(frozen=True, slots=True)
class ManualEnqueue:
    """What queueing a manual pull did (P11.44): a new job, a promoted one, or one already there."""

    job_id: int
    state: ManualState
    waiting_until: datetime | None = None
    """The end of the source's rate-limit wait the job keeps; ``None`` when it may start now."""


def _job(row: Row[tuple[object, ...]]) -> Job:
    m = row._mapping
    return Job(
        job_id=int(m["job_id"]),
        kind=JobKind(m["kind"]),
        source_id=str(m["source_id"]),
        stream=str(m["stream"]),
        window_start=date.fromisoformat(m["window_start"]) if m["window_start"] else None,
        window_end=date.fromisoformat(m["window_end"]) if m["window_end"] else None,
        priority=int(m["priority"]),
        attempts=int(m["attempts"]),
        status=JobStatus(m["status"]),
    )


def dedupe_key(kind: JobKind, source_id: str, stream: str, start: date | None, end: date | None) -> str:
    window = f"{start.isoformat() if start else '-'}..{end.isoformat() if end else '-'}"
    return f"{kind.value}:{source_id}:{stream}:{window}"


class JobQueue:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # --- enqueue ---------------------------------------------------------------------------------------

    def enqueue(
        self,
        kind: JobKind,
        source_id: str,
        stream: str,
        *,
        priority: int,
        now: datetime,
        window: tuple[date, date] | None = None,
        not_before: datetime | None = None,
        requested_by: str | None = None,
    ) -> int | None:
        """Queue a job; an identical queued or running job makes this a no-op (returns ``None``)."""
        start, end = window if window is not None else (None, None)
        if start is not None and end is not None and start > end:
            raise ValueError("a job window starts after it ends")
        stmt = (
            insert(jobs)
            .values(
                kind=kind.value,
                source_id=source_id,
                stream=stream,
                window_start=start.isoformat() if start else None,
                window_end=end.isoformat() if end else None,
                priority=int(priority),
                status=JobStatus.QUEUED.value,
                attempts=0,
                not_before=to_text(not_before or now),
                dedupe_key=dedupe_key(kind, source_id, stream, start, end),
                created_at=to_text(now),
                requested_by=requested_by,
            )
            .on_conflict_do_nothing(
                index_elements=[jobs.c.dedupe_key],
                index_where=jobs.c.status.in_(_ACTIVE),
            )
        )
        with self._engine.begin() as conn:
            result = conn.execute(stmt)
        if result.rowcount == 0:
            return None
        key = result.inserted_primary_key
        return int(key[0]) if key is not None else None

    def enqueue_manual(
        self, source_id: str, stream: str, now: datetime, *, requested_by: str | None = None
    ) -> ManualEnqueue:
        """Queue a manual pull of the stream, or promote the one already waiting (P11.44, P11.46).

        A queued pull of the stream (a scheduled one held to a later ``not_before``, say) gets ``MANUAL``
        priority and ``not_before = min(not_before, now)``, so "Sync now" never silently does nothing. A
        rate-limit wait (``error_kind`` ``rate_limited``) keeps its ``not_before`` and is reported in
        ``waiting_until``. A running pull is left alone (``already_running``). ``requested_by`` records the
        initiator (``panel``, ``mcp:<token_id>``, ``oauth:<client>``) when inserting or promoting.
        """
        key = dedupe_key(JobKind.PULL, source_id, stream, None, None)
        active = select(
            jobs.c.job_id, jobs.c.status, jobs.c.priority, jobs.c.not_before, jobs.c.error_kind
        ).where(jobs.c.dedupe_key == key, jobs.c.status.in_(_ACTIVE))
        # it reads, then writes: IMMEDIATE, or a writer committing in between fails it (P17.32)
        with immediate(self._engine).begin() as conn:
            row = conn.execute(active).first()
            if row is None:
                result = conn.execute(
                    insert(jobs)
                    .values(
                        kind=JobKind.PULL.value,
                        source_id=source_id,
                        stream=stream,
                        priority=int(Priority.MANUAL),
                        status=JobStatus.QUEUED.value,
                        attempts=0,
                        not_before=to_text(now),
                        dedupe_key=key,
                        created_at=to_text(now),
                        requested_by=requested_by,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[jobs.c.dedupe_key], index_where=jobs.c.status.in_(_ACTIVE)
                    )
                )
                inserted = result.inserted_primary_key if result.rowcount == 1 else None
                if inserted is not None:
                    return ManualEnqueue(int(inserted[0]), "queued")
                row = conn.execute(active).first()  # another writer queued it in between
                if row is None:  # pragma: no cover - the conflicting job ended in between
                    raise RuntimeError("the manual pull could not be queued")
            job_id = int(row.job_id)
            if row.status == JobStatus.RUNNING.value:
                return ManualEnqueue(job_id, "already_running")
            waiting = row.error_kind == RATE_LIMITED and row.not_before > to_text(now)
            not_before = row.not_before if waiting else min(row.not_before, to_text(now))
            if int(row.priority) <= Priority.MANUAL and not_before == row.not_before:
                state: ManualState = "already_queued"
            else:
                values: dict[str, object] = {"priority": int(Priority.MANUAL), "not_before": not_before}
                if requested_by is not None:
                    values["requested_by"] = requested_by
                conn.execute(
                    update(jobs)
                    .where(jobs.c.job_id == job_id, jobs.c.status == JobStatus.QUEUED.value)
                    .values(**values)
                )
                state = "promoted"
            return ManualEnqueue(job_id, state, from_text(row.not_before) if waiting else None)

    def retry_failed_history(self, source_id: str, stream: str, now: datetime) -> list[int]:
        """Queue the stream's failed history parts again (backfill and gap-fill windows, P11.44).

        Each failed part goes back to the queue as it was (same kind, window and priority; attempts start
        over), so the failed count drops by exactly the parts queued again. A part whose window is already
        queued or running again stays as it is. Returns the ids queued again.
        """
        history = [JobKind.BACKFILL.value, JobKind.GAP_FILL.value]
        again = jobs.alias("again")
        busy = (
            select(again.c.job_id)
            .where(again.c.dedupe_key == jobs.c.dedupe_key, again.c.status.in_(_ACTIVE))
            .exists()
        )
        with self._engine.begin() as conn:
            failed = [
                (int(job_id), str(key))
                for job_id, key in conn.execute(
                    select(jobs.c.job_id, jobs.c.dedupe_key)
                    .where(
                        jobs.c.source_id == source_id,
                        jobs.c.stream == stream,
                        jobs.c.kind.in_(history),
                        jobs.c.status == JobStatus.FAILED.value,
                        ~busy,
                    )
                    .order_by(jobs.c.window_end.desc(), jobs.c.job_id.desc())
                )
            ]
            ids: list[int] = []
            seen: set[str] = set()
            for job_id, key in failed:
                if key in seen:
                    continue  # one window failed twice: queue it once
                seen.add(key)
                conn.execute(
                    update(jobs)
                    .where(jobs.c.job_id == job_id)
                    .values(
                        status=JobStatus.QUEUED.value,
                        not_before=to_text(now),
                        attempts=0,
                        started_at=None,
                        finished_at=None,
                        error_kind=None,
                    )
                )
                ids.append(job_id)
        return ids

    def enqueue_backfill(
        self, source_id: str, stream: str, *, oldest: date, newest: date, max_window_days: int, now: datetime
    ) -> list[int]:
        """Queue a backfill in ``max_window_days`` chunks at low priority, newest chunk first."""
        ids = []
        for window in chunks_newest_first(oldest, newest, max_window_days):
            job_id = self.enqueue(
                JobKind.BACKFILL, source_id, stream, priority=Priority.BACKFILL, now=now, window=window
            )
            if job_id is not None:
                ids.append(job_id)
        return ids

    # --- dispatch --------------------------------------------------------------------------------------

    def ready(
        self,
        now: datetime,
        limit: int = 200,
        *,
        exclude_sources: Collection[str] = (),
        kinds: Collection[JobKind] | None = None,
        skip_backfill_of: Collection[str] = (),
    ) -> list[Job]:
        """Queued jobs whose time has come, in dispatch order, leaving out ``exclude_sources``.

        Priority first; within a priority the newest window first (backfill runs newest → oldest), then
        the order of arrival. The dispatcher excludes sources whose bucket is closed, so a long queue of a
        paused source cannot fill the page and hide other sources' jobs. ``kinds`` keeps only those kinds;
        ``skip_backfill_of`` leaves out the backfill jobs of those sources (a paused history import, P11.55).
        """
        query = (
            select(jobs)
            .where(
                jobs.c.status == JobStatus.QUEUED.value,
                jobs.c.not_before <= to_text(now),
                jobs.c.source_id.not_in(list(exclude_sources)),
                *([jobs.c.kind.in_([k.value for k in kinds])] if kinds is not None else []),
                *_not_paused_backfill(skip_backfill_of),
            )
            .order_by(
                jobs.c.priority,
                jobs.c.window_end.is_(None),
                jobs.c.window_end.desc(),
                jobs.c.job_id,
            )
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [_job(r) for r in conn.execute(query)]

    def ready_by_source(
        self,
        now: datetime,
        *,
        incremental: bool,
        per_source: int = 8,
        limit: int = 500,
        exclude_sources: Collection[str] = (),
        kinds: Collection[JobKind] | None = None,
        skip_backfill_of: Collection[str] = (),
    ) -> list[tuple[Job, int]]:
        """The ready jobs of one lane, at most ``per_source`` per source and priority, with their rank.

        The rank is the job's place in its source's dispatch order within its priority (1 = next: the newest
        window first, then the order of arrival), so the dispatcher can take one job of each source in turn
        (P11.36: round-robin by source within a priority). ``incremental`` keeps priority ≤ ``PULL`` ("Sync
        now" and scheduled pulls), otherwise the rest (gap fills, maintenance, backfill). The page is ordered
        by priority, then rank; the dispatcher orders the sources within one rank. ``skip_backfill_of``
        leaves out the backfill jobs of those sources (P11.55: their history import is paused; the jobs stay
        queued, and the sources' other jobs are ready as usual).
        """
        lane = jobs.c.priority <= int(Priority.PULL) if incremental else jobs.c.priority > int(Priority.PULL)
        rank = (
            func.row_number()
            .over(
                partition_by=[jobs.c.source_id, jobs.c.priority],
                order_by=[jobs.c.window_end.is_(None), jobs.c.window_end.desc(), jobs.c.job_id],
            )
            .label("rank")
        )
        ranked = (
            select(jobs, rank)
            .where(
                jobs.c.status == JobStatus.QUEUED.value,
                jobs.c.not_before <= to_text(now),
                jobs.c.source_id.not_in(list(exclude_sources)),
                lane,
                *([jobs.c.kind.in_([k.value for k in kinds])] if kinds is not None else []),
                *_not_paused_backfill(skip_backfill_of),
            )
            .subquery()
        )
        query = (
            select(ranked)
            .where(ranked.c.rank <= per_source)
            .order_by(ranked.c.priority, ranked.c.rank, ranked.c.job_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [(_job(r), int(r._mapping["rank"])) for r in conn.execute(query)]

    def claim(self, job_id: int, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                update(jobs)
                .where(jobs.c.job_id == job_id, jobs.c.status == JobStatus.QUEUED.value)
                .values(
                    status=JobStatus.RUNNING.value,
                    started_at=to_text(now),
                    attempts=jobs.c.attempts + 1,
                    published_generation=None,  # this run's own lake writes decide it (P11.62)
                )
            )
        return result.rowcount == 1

    def complete(self, job_id: int, now: datetime) -> None:
        self._finish(job_id, JobStatus.DONE, now, None, None)

    def record_rows(self, job_id: int, rows: int) -> None:
        """The rows of the lake pulls a running job recorded, as the source returned them (P24.18); the run
        history's Rows. Set by the pull runner when its pull ends; nothing computed (U-01)."""
        with self._engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.job_id == job_id).values(row_count=rows))

    def fail(self, job_id: int, now: datetime, error: str, *, error_kind: str | None = None) -> None:
        """Fail a job; ``error_kind`` classifies a permanent error (P11.39), ``None`` when none applies."""
        self._finish(job_id, JobStatus.FAILED, now, error, error_kind)

    def _finish(
        self, job_id: int, status: JobStatus, now: datetime, error: str | None, error_kind: str | None
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(jobs)
                .where(jobs.c.job_id == job_id)
                .values(
                    status=status.value, finished_at=to_text(now), error=_clean(error), error_kind=error_kind
                )
            )

    def retry(
        self,
        job_id: int,
        not_before: datetime,
        error: str,
        *,
        count_attempt: bool = True,
        error_kind: str | None = None,
    ) -> None:
        """Put a running job back in the queue; a rate-limit wait does not use up an attempt.

        The reason is also kept as ``last_retry_error``, which a later ``done`` does not clear (P11.38).
        ``error_kind`` marks a permanent error that is retried once (P11.39); any other retry clears it.
        """
        clean = _clean(error)
        values: dict[str, object] = {
            "status": JobStatus.QUEUED.value,
            "not_before": to_text(not_before),
            "error": clean,
            "last_retry_error": clean,
            "error_kind": error_kind,
            "started_at": None,
        }
        if not count_attempt:
            values["attempts"] = jobs.c.attempts - 1
        with self._engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.job_id == job_id).values(**values))

    def recover(self, kinds: Collection[JobKind] | None = None) -> int:
        """After a crash, jobs left ``running`` go back to the queue (they are idempotent, T-02).

        ``kinds`` limits this to the kinds the recovering scheduler runs.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                update(jobs)
                .where(
                    jobs.c.status == JobStatus.RUNNING.value,
                    *([jobs.c.kind.in_([k.value for k in kinds])] if kinds is not None else []),
                )
                .values(status=JobStatus.QUEUED.value, started_at=None)
            )
        return int(result.rowcount)

    def status_counts(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(jobs.c.status, func.count()).group_by(jobs.c.status))
            return {str(s): int(n) for s, n in rows}

    def jobs(
        self, *, kind: JobKind | None = None, status: JobStatus | None = None, source_id: str | None = None
    ) -> list[Job]:
        query = select(jobs).order_by(jobs.c.job_id)
        if source_id is not None:
            query = query.where(jobs.c.source_id == source_id)
        if kind is not None:
            query = query.where(jobs.c.kind == kind.value)
        if status is not None:
            query = query.where(jobs.c.status == status.value)
        with self._engine.connect() as conn:
            return [_job(r) for r in conn.execute(query)]

    def active(self, kind: JobKind, source_id: str, stream: str) -> Job | None:
        """The queued or running job of ``kind`` for the stream without a window, if there is one."""
        key = dedupe_key(kind, source_id, stream, None, None)
        query = select(jobs).where(jobs.c.dedupe_key == key, jobs.c.status.in_(_ACTIVE))
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        return None if row is None else _job(row)

    def active_windows(self, source_id: str, stream: str) -> list[tuple[JobKind, date | None, date | None]]:
        """Kind and window of each queued or running job of the stream (``None``: chosen when it runs)."""
        query = select(jobs.c.kind, jobs.c.window_start, jobs.c.window_end).where(
            jobs.c.source_id == source_id, jobs.c.stream == stream, jobs.c.status.in_(_ACTIVE)
        )
        with self._engine.connect() as conn:
            return [
                (
                    JobKind(kind),
                    date.fromisoformat(start) if start else None,
                    date.fromisoformat(end) if end else None,
                )
                for kind, start, end in conn.execute(query)
            ]

    def error_of(self, job_id: int) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(select(jobs.c.error).where(jobs.c.job_id == job_id)).scalar_one_or_none()
        return None if value is None else str(value)

    def error_kind_of(self, job_id: int) -> str | None:
        """The job's ``error_kind`` (P11.39): its permanent error's kind, or the kind it is retried for."""
        with self._engine.connect() as conn:
            value = conn.execute(
                select(jobs.c.error_kind).where(jobs.c.job_id == job_id)
            ).scalar_one_or_none()
        return None if value is None else str(value)

    def last_retry_error_of(self, job_id: int) -> str | None:
        """The reason of the job's last retry (``None`` when it never went back to the queue)."""
        with self._engine.connect() as conn:
            value = conn.execute(
                select(jobs.c.last_retry_error).where(jobs.c.job_id == job_id)
            ).scalar_one_or_none()
        return None if value is None else str(value)

    def requested_by_of(self, job_id: int) -> str | None:
        """Who requested the job (``panel``, ``mcp:<token_id>``, ``oauth:<client>`` or ``None``)."""
        with self._engine.connect() as conn:
            value = conn.execute(
                select(jobs.c.requested_by).where(jobs.c.job_id == job_id)
            ).scalar_one_or_none()
        return None if value is None else str(value)

    def set_requested_by(self, job_id: int, requested_by: str) -> None:
        """Record who took over an already-queued job (e.g. a manual repo sync)."""
        with self._engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.job_id == job_id).values(requested_by=requested_by))

    def stop_source(self, source_id: str) -> int:
        """Drop a source's queued jobs and its stream schedule (a disconnected connection, P13.19).

        A running job finishes; finished and failed jobs stay as the record of what was pulled. Returns how
        many queued jobs were dropped. The scheduler plans the source again once its hold ends.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                delete(jobs).where(jobs.c.source_id == source_id, jobs.c.status == JobStatus.QUEUED.value)
            )
            conn.execute(delete(stream_schedule).where(stream_schedule.c.source_id == source_id))
        return int(result.rowcount)

    def discard(self, job_id: int) -> None:
        """Delete one job row: a run whose stream cannot have data any more (P14.14, ``DropJob``)."""
        with self._engine.begin() as conn:
            conn.execute(delete(jobs).where(jobs.c.job_id == job_id))

    def stop_stream(self, source_id: str, stream: str) -> int:
        """Drop one stream's queued jobs and schedule row: a stream that cannot have data (P11.52).

        A running job finishes; finished and failed jobs stay. Returns how many queued jobs were dropped.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                delete(jobs).where(
                    jobs.c.source_id == source_id,
                    jobs.c.stream == stream,
                    jobs.c.status == JobStatus.QUEUED.value,
                )
            )
            conn.execute(
                delete(stream_schedule).where(
                    stream_schedule.c.source_id == source_id, stream_schedule.c.stream == stream
                )
            )
        return int(result.rowcount)

    def drop_queued_backfill_before(self, source_id: str, stream: str, oldest: date) -> int:
        """Drop the stream's queued backfill chunks that end before ``oldest`` (a lowered history depth,
        P11.55). A chunk that reaches ``oldest`` or later stays; running, done and failed rows stay, and so
        do the lake files they wrote (U-04). Returns how many were dropped."""
        with self._engine.begin() as conn:
            result = conn.execute(
                delete(jobs).where(
                    jobs.c.source_id == source_id,
                    jobs.c.stream == stream,
                    jobs.c.kind == JobKind.BACKFILL.value,
                    jobs.c.status == JobStatus.QUEUED.value,
                    jobs.c.window_end < oldest.isoformat(),
                )
            )
        return int(result.rowcount)

    # --- stream schedule -------------------------------------------------------------------------------

    def next_due(self, source_id: str, stream: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                select(stream_schedule.c.next_due).where(
                    stream_schedule.c.source_id == source_id, stream_schedule.c.stream == stream
                )
            ).scalar_one_or_none()
        return None if value is None else str(value)

    def set_next_due(self, source_id: str, stream: str, moment: datetime) -> None:
        stmt = insert(stream_schedule).values(source_id=source_id, stream=stream, next_due=to_text(moment))
        stmt = stmt.on_conflict_do_update(
            index_elements=[stream_schedule.c.source_id, stream_schedule.c.stream],
            set_={"next_due": stmt.excluded.next_due},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    # --- gaps (source of meta.gaps, V-06) --------------------------------------------------------------

    def record_gaps(self, records: Iterable[GapRecord], now: datetime) -> None:
        """Upsert gaps; a permanent gap never goes back to open."""
        stamp = to_text(now)
        with self._engine.begin() as conn:
            for rec in records:
                stmt = insert(gaps).values(
                    source_id=rec.source_id,
                    stream=rec.stream,
                    source_date=rec.source_date.isoformat(),
                    status=rec.status.value,
                    reason=rec.reason,
                    detected_at=stamp,
                    updated_at=stamp,
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[gaps.c.source_id, gaps.c.stream, gaps.c.source_date],
                    set_={
                        "status": stmt.excluded.status,
                        "reason": stmt.excluded.reason,
                        "updated_at": stmt.excluded.updated_at,
                    },
                    where=and_(gaps.c.status == GapStatus.OPEN.value, stmt.excluded.status != gaps.c.status),
                )
                conn.execute(stmt)

    def close_open_gaps(self, source_id: str, stream: str, covered: Iterable[date]) -> int:
        days = [d.isoformat() for d in covered]
        if not days:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                delete(gaps).where(
                    gaps.c.source_id == source_id,
                    gaps.c.stream == stream,
                    gaps.c.status == GapStatus.OPEN.value,
                    gaps.c.source_date.in_(days),
                )
            )
        return int(result.rowcount)

    def gaps(self, source_id: str | None = None, stream: str | None = None) -> list[GapRecord]:
        query = select(gaps).order_by(gaps.c.source_id, gaps.c.stream, gaps.c.source_date)
        if source_id is not None:
            query = query.where(gaps.c.source_id == source_id)
        if stream is not None:
            query = query.where(gaps.c.stream == stream)
        with self._engine.connect() as conn:
            return [
                GapRecord(
                    source_id=r.source_id,
                    stream=r.stream,
                    source_date=date.fromisoformat(r.source_date),
                    status=GapStatus(r.status),
                    reason=r.reason,
                )
                for r in conn.execute(query)
            ]


def _clean(error: str | None) -> str | None:
    """S-01: a stored error is scrubbed of every registered secret and capped."""
    if error is None:
        return None
    return REDACTOR.redact(error)[:MAX_ERROR_CHARS]


def _not_paused_backfill(sources: Collection[str]) -> list[ColumnElement[bool]]:
    """The filter that leaves out the backfill jobs of ``sources`` (paused history imports, P11.55)."""
    if not sources:
        return []
    return [~and_(jobs.c.kind == JobKind.BACKFILL.value, jobs.c.source_id.in_(list(sources)))]


def day_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]
