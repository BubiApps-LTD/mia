# SPDX-License-Identifier: AGPL-3.0-only

"""What the Connections page (P2.05) keeps and reads per connection in ``state.sqlite``.

- **Sync every** (``connections.sync_every_seconds``, ADR-0038): how often the connection's streams are
  pulled, 1 to 24 hours; NULL means the default of 3 hours.
- **History import** (``connections.history_paused`` and ``history_depth_days``, P11.55): the owner can pause
  the connection's history import (its backfill chunks stay queued and the dispatcher skips them) and limit
  how many days back it reaches (NULL: the connector's declared depth; never deeper than that).
- **Stream settings** (``connection_streams``): a stream of a connection can be switched off or given its
  own interval. No row means "Sync every" applies. ``plans`` turns a connector's stream declarations into
  the scheduler's ``StreamPlan`` list with these settings applied: a switched-off stream gets no plan, and
  each plan's interval is ``max(Sync every, freshness floor)`` or the stream's override, which wins but is
  never shorter than the floor (``StreamPlan.freshness_floor``: 1 day for a daily-published stream).
  ``interval_reason`` and ``publication_moment`` say why, for the panel (P11.57).
- **Activity** (from the scheduler's ``jobs`` table, whose ``source_id`` is the connection ID: an
  account-level connection is pulled once, blueprint §3.4): backfill progress per stream, the last
  successful pull (per stream, and per connection for the list's "Last sync") and the most recent
  failures. Job errors are already redacted when written (S-01).
- **Sync activity** (P13.18): per connection the queued and running jobs, the streams with a successful
  pull and each stream's ``next_due`` from the scheduler's ``stream_schedule``. The panel turns this into
  the data-readiness line (key verified, first sync queued or running, data available); nothing here is a
  business metric (U-01).
- **Stream health** (P11.37): two lanes per stream. The incremental lane is the stream's scheduled or
  manual ``pull`` jobs only; its newest finished pull gives the stream's one health (``ok``, ``failed``,
  ``retrying`` while a pull of the same stream is queued or running after a failure, ``never_synced``;
  ``needs_attention`` while a permanent error holds the stream, P11.39, ``mia.state.holds``). Backfill and
  gap-fill parts form the history lane (done, failed, pending, oldest day reached, parts finished in the
  last hour): a history success never clears a pull failure and a history failure never fails the stream,
  so the health does not flip while backfill chunks start and stop.
- **Credential record**: the vault record ID of a connection's credential. The value is only ever
  replaced, never read back for display (U-08).
- **Write credential record** (D-13, P9.05): an ad network connection's write-scoped credential is a
  separate vault record, created only by the panel's "Enable writes" step and removed by "Disable writes".
  Its existence is what "writes are enabled for the connection" means; proposals and the approval engine
  check it, and only the dispatcher reads its value.
- **Credential fields** (P11.52, ``settings`` key ``connections.credential_fields.<connection id>``): the
  names of the saved read credential's fields that hold a value, never a value (U-08). Written when the
  credential is saved and when a pull reads it; the scheduler hands them to a connector's ``plannable``
  hook, so a stream that cannot have data (RevenueCat ``transactions`` without an export bucket) is not
  scheduled without decrypting the credential.
- **Lake accounts** (``connection_lake_accounts``, KARAR review r1): the lake accounts a connection's pulls
  wrote (``record_lake_account``, from the app's pull handler). Deleting a project leaves its own
  connections' accounts out of the warehouse (``mia.state.project_deletion``).
"""

from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import islice
from typing import Any, Final, Literal

from sqlalchemy import Engine, case, exists, func, literal, or_, select
from sqlalchemy.dialects.sqlite import insert

from mia.connectors.base.jobs import AUTH_ERROR
from mia.connectors.base.scope import NOTHING_BOUND_TEXT
from mia.scheduler.model import (
    DAILY_FLOOR,
    DEFAULT_SYNC_EVERY,
    SYNC_EVERY_MAX,
    SYNC_EVERY_MIN,
    JobKind,
    JobStatus,
    StreamPlan,
    from_text,
    to_text,
)
from mia.state.demo import note_pull_in
from mia.state.holds import StreamHoldStore
from mia.state.projects import (
    CREDENTIAL_ERRORS,
    CREDENTIAL_FIELDS_KEY,
    ProjectModelError,
    ProjectNotFoundError,
)
from mia.state.records import SqliteRecordStore, credential_record_id
from mia.state.schema import (
    connection_lake_accounts,
    connection_streams,
    connections,
    jobs,
    stream_schedule,
)
from mia.state.settings import get_setting, set_setting

__all__ = [
    "FAILING",
    "RECENT_ERRORS",
    "RECENT_RUNS",
    "BackfillProgress",
    "ConnectionActivity",
    "ConnectionStreamStore",
    "HistoryProgress",
    "HistorySettings",
    "IntervalReason",
    "JobFailure",
    "JobRun",
    "StreamHealth",
    "StreamSetting",
    "SyncActivity",
    "credential_record_id",
    "effective_plan",
    "interval_reason",
    "publication_moment",
    "record_credential_fields",
    "record_lake_account",
    "saved_credential_fields",
    "write_credential_record_id",
    "writes_enabled",
]

RECENT_ERRORS: Final = 10
"""The newest resolved sync errors a connection page lists (P15.05)."""
RECENT_RUNS: Final = 10
"""The newest runs a connection page and ``connection_get`` list (P24.05)."""
OPEN_ERRORS: Final = 20
"""The most open sync errors a connection page lists; resolved ones never push an open one out (P15.05)."""
RESOLVED_ERRORS_FOR: Final = timedelta(days=7)
"""How long a resolved sync error stays on the connection page (P15.05); the jobs table keeps it."""
ERRORS_LOOKBACK: Final = timedelta(days=30)
"""How far back a connection page reads failed jobs (P15.26): an older error is not listed, so the page never
loads the whole never-pruned jobs table; the jobs table keeps it and the stream's health still reports it.
Exception (P15.27): on ``auth_error`` the connection's open credential errors are read at any age."""
_DATA_PULLS: Final = (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)
"""Job kinds that write a source's data to the lake (not gap scans, maintenance or repo syncs)."""
_HISTORY: Final = (JobKind.BACKFILL, JobKind.GAP_FILL)
"""The history lane (P11.37): parts of the past, never the stream's health."""

StreamHealth = Literal["ok", "failed", "needs_attention", "retrying", "never_synced"]
"""A stream's one health from its incremental lane (scheduled or manual pulls only, P11.37)."""
FAILING: Final[frozenset[str]] = frozenset({"failed", "retrying"})
"""Healths whose newest finished pull failed: they count as a failed feed."""


def write_credential_record_id(connection_id: str) -> str:
    """The vault record of the connection's write-scoped credential (D-13); absent until "Enable writes"."""
    return f"connection_write.{connection_id}"


def record_credential_fields(engine: Engine, connection_id: str, values: Mapping[str, object]) -> None:
    """Note which fields of the connection's saved read credential hold a value (names only, U-08)."""
    names = sorted(str(k) for k, v in values.items() if v is not None and str(v).strip())
    key = CREDENTIAL_FIELDS_KEY + connection_id
    if get_setting(engine, key) != names:
        set_setting(engine, key, names)


def saved_credential_fields(engine: Engine, connection_id: str) -> frozenset[str] | None:
    """The filled field names of the connection's saved credential; ``None`` when not recorded yet."""
    stored = get_setting(engine, CREDENTIAL_FIELDS_KEY + connection_id)
    return frozenset(str(n) for n in stored) if isinstance(stored, list) else None


def record_lake_account(engine: Engine, connection_id: str, source: str, account_id: str) -> bool:
    """Note that ``connection_id``'s pulls write the lake account (``source``, ``account_id``); False when the
    connection is gone (a job still running when its project was deleted): nothing is recorded, and the
    pull must not be written (KARAR review r2)."""
    c, la = connections.c, connection_lake_accounts.c
    present = select(literal(connection_id), literal(source), literal(account_id)).where(
        exists().where(c.connection_id == connection_id)
    )
    with engine.begin() as conn:
        conn.execute(
            insert(connection_lake_accounts)
            .from_select([la.connection_id, la.source, la.account_id], present)
            .on_conflict_do_nothing()
        )
        found = conn.execute(select(c.connection_id).where(c.connection_id == connection_id)).first()
        if found is not None:
            note_pull_in(conn, connection_id)  # P21.04: a non-demo pull is real data (not a built-in one)
        return found is not None


def writes_enabled(engine: Engine, connection_id: str) -> bool:
    """The user completed "Enable writes" for the connection: its write credential record exists (D-13)."""
    return SqliteRecordStore(engine).load(write_credential_record_id(connection_id)) is not None


@dataclass(frozen=True)
class StreamSetting:
    enabled: bool = True
    every: timedelta | None = None
    """Schedule override; ``None`` means the connection's "Sync every" (ADR-0038)."""


def effective_plan(plan: StreamPlan, sync_every: timedelta, override: timedelta | None = None) -> StreamPlan:
    """The plan with its effective interval (ADR-0038): the stream's override, else ``Sync every``, never
    shorter than the stream's freshness floor (which stays fixed on the returned plan)."""
    floor = plan.freshness_floor()
    every = max(override if override is not None else sync_every, floor)
    return replace(plan, every=every, min_every=floor)


@dataclass(frozen=True)
class HistorySettings:
    """A connection's history import controls (P11.55)."""

    paused: bool = False
    """Its backfill chunks stay queued; scheduled pulls, gap fills and "Sync now" are unaffected."""
    depth_days: int | None = None
    """How many days back the import reaches; ``None`` means each stream's declared depth."""

    def depth_for(self, declared_days: int) -> int:
        """A stream's effective history depth: its declared depth, limited by the connection's."""
        return declared_days if self.depth_days is None else min(declared_days, self.depth_days)


IntervalReason = Literal["sync_every", "freshness_floor", "override", "publication"]
"""Why a stream's effective interval is what it is (P11.57): the connection's "Sync every", the stream's
freshness floor, its own override, or its once-a-day publication time."""


def interval_reason(
    plan: StreamPlan, sync_every: timedelta, override: timedelta | None = None
) -> IntervalReason:
    """Why ``effective_plan(plan, sync_every, override).every`` is that interval (P11.57, ADR-0038).

    An override at or above the floor wins (``override``); otherwise a daily-published stream pulled once a
    day lands after its publication moment (``publication``); an intraday stream follows "Sync every"
    unless its floor is longer (``freshness_floor``), as does a daily stream whose floor exceeds a day."""
    floor = plan.freshness_floor()
    if override is not None and override >= floor:
        return "override"
    effective = max(sync_every, floor)
    if plan.publishes_daily:
        return "publication" if effective <= DAILY_FLOOR else "freshness_floor"
    return "sync_every" if sync_every >= floor else "freshness_floor"


def publication_moment(plan: StreamPlan) -> tuple[str, str] | None:
    """A daily-published stream's local pull moment (publication time + grace, ``HH:MM``) and its IANA
    time zone; ``None`` for an intraday stream. Midnight UTC when the source declares no time (ADR-0038)."""
    if not plan.publishes_daily:
        return None
    start = plan.publication_time.hour * 60 + plan.publication_time.minute if plan.publication_time else 0
    minutes = (start + int(plan.publication_grace.total_seconds()) // 60) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}", plan.publication_tz or "UTC"


@dataclass(frozen=True)
class BackfillProgress:
    """Backfill chunks of one stream: ``done`` of ``total`` finished, ``failed`` gave up."""

    total: int = 0
    done: int = 0
    failed: int = 0
    pending: int = 0  # queued or running


@dataclass(frozen=True)
class HistoryProgress:
    """A stream's history lane (backfill and gap-fill parts, P11.37): queue counts only, never a metric."""

    done: int = 0
    failed: int = 0
    pending: int = 0  # queued or running
    oldest_day: date | None = None
    """The oldest ``window_start`` of a finished successful part."""
    finished_last_hour: int = 0
    """Parts that finished (done or failed) in the hour before the read."""


@dataclass(frozen=True)
class JobFailure:
    stream: str
    kind: str
    window_start: str | None
    window_end: str | None
    failed_at: datetime | None
    error: str
    job_id: int = 0
    error_kind: str | None = None
    tested_at: datetime | None = None
    """The first passed connection test after this credential error (P15.31); ``None`` = none recorded."""
    resolved_at: datetime | None = None
    """When a later successful job or passed connection test resolved this error (P15.05); ``None`` = open."""


@dataclass(frozen=True)
class SyncActivity:
    """A connection's sync state from the job queue (P13.18): no number here is computed from data."""

    queued: int = 0
    """Jobs waiting in the queue (a scheduled pull, a "Sync now" request, backfill chunks)."""
    running: int = 0
    done_streams: frozenset[str] = frozenset()
    """Streams with at least one successful pull."""
    next_due: Mapping[str, datetime] | None = None
    """Per stream, when the scheduler queues its next pull (``stream_schedule``)."""
    streams: Mapping[str, Literal["queued", "running"]] = field(default_factory=dict)
    """Per stream with a job in the queue: ``running`` while one runs, else ``queued`` (P13.25)."""
    pulled_through: date | None = None
    """The newest ``window_end`` of this connection's own successful data pulls; ``None`` for cursor pulls.

    ``meta.pulls`` is keyed by source and vendor account, not by connection, so the warehouse alone
    cannot say which connection a day came from (U-09)."""
    failed_streams: frozenset[str] = frozenset()
    """Streams whose newest finished incremental pull failed (health ``failed`` or ``retrying``, P11.37)."""
    health: Mapping[str, StreamHealth] = field(default_factory=dict)
    """Per stream, its health from the incremental lane; a stream missing here is ``never_synced``."""
    incremental: Mapping[str, Literal["queued", "running"]] = field(default_factory=dict)
    """Per stream with a scheduled or manual pull queued: ``running`` while one runs, else ``queued``."""
    last_pull_success: Mapping[str, datetime] = field(default_factory=dict)
    """Per stream, the newest finished successful scheduled or manual pull."""
    history: Mapping[str, HistoryProgress] = field(default_factory=dict)
    """Per stream, its backfill and gap-fill parts."""


@dataclass(frozen=True)
class JobRun:
    """One started job of a connection, as its run history lists it (P24.05); ``error`` is stored redacted."""

    job_id: int
    stream: str
    kind: str
    status: str
    window_start: str | None
    window_end: str | None
    started_at: datetime | None
    finished_at: datetime | None
    error_kind: str | None
    error: str | None
    rows: int | None = None
    """The rows of the lake pulls the job recorded, as the source returned them (P24.18); ``None`` when it
    recorded none, for another kind and for a job older than revision 0046."""


@dataclass(frozen=True)
class ConnectionActivity:
    backfill: Mapping[str, BackfillProgress]
    last_success: Mapping[str, datetime]
    errors: tuple[JobFailure, ...]


class ConnectionStreamStore:
    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    # --- settings -----------------------------------------------------------------------------------------

    def settings(self, connection_id: str) -> dict[str, StreamSetting]:
        s = connection_streams.c
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(s.stream, s.enabled, s.every_seconds)
                .where(s.connection_id == connection_id)
                .order_by(s.stream)
            ).all()
        return {
            r.stream: StreamSetting(
                enabled=bool(r.enabled),
                every=timedelta(seconds=r.every_seconds) if r.every_seconds is not None else None,
            )
            for r in rows
        }

    def sync_every(self, connection_id: str) -> timedelta:
        """The connection's "Sync every" (ADR-0038); the default 3 hours while none is saved."""
        with self._engine.connect() as conn:
            value = conn.execute(
                select(connections.c.sync_every_seconds).where(connections.c.connection_id == connection_id)
            ).scalar_one_or_none()
        return timedelta(seconds=value) if value is not None else DEFAULT_SYNC_EVERY

    def set_sync_every(self, connection_id: str, every: timedelta | None) -> timedelta:
        """Save the connection's "Sync every" (1 to 24 hours); ``None`` goes back to the default."""
        self.update_settings(connection_id, max_depth_days=0, sync_every=every, sync_every_sent=True)
        return every if every is not None else DEFAULT_SYNC_EVERY

    def update_settings(
        self,
        connection_id: str,
        *,
        max_depth_days: int,
        sync_every: timedelta | None = None,
        sync_every_sent: bool = False,
        paused: bool | None = None,
        depth_days: int | None = None,
        reset_depth: bool = False,
    ) -> HistorySettings:
        """Change "Sync every" (when ``sync_every_sent``; ``None`` is the default) and the history controls
        (``set_history``) together: every value is validated before any is saved, and all are saved in one
        transaction (P11.63), so a refused change leaves the connection as it was."""
        if sync_every_sent and sync_every is not None and not SYNC_EVERY_MIN <= sync_every <= SYNC_EVERY_MAX:
            low, high = (int(b.total_seconds()) // 3600 for b in (SYNC_EVERY_MIN, SYNC_EVERY_MAX))
            raise ProjectModelError(f"Sync every must be between {low} and {high} hours")
        if depth_days is not None and not reset_depth and not 1 <= depth_days <= max_depth_days:
            if max_depth_days < 1:
                raise ProjectModelError("this source imports no history, so its depth cannot be set")
            raise ProjectModelError(f"History depth must be between 1 and {max_depth_days} days")
        values: dict[str, object] = {}
        if sync_every_sent:
            values["sync_every_seconds"] = int(sync_every.total_seconds()) if sync_every is not None else None
        if paused is not None:
            values["history_paused"] = int(paused)
        if reset_depth:
            values["history_depth_days"] = None
        elif depth_days is not None:
            values["history_depth_days"] = depth_days
        if values:
            with self._engine.begin() as conn:
                result = conn.execute(
                    connections.update().where(connections.c.connection_id == connection_id).values(values)
                )
                if result.rowcount == 0:
                    raise ProjectNotFoundError(f"connection {connection_id} does not exist")
        return self.history(connection_id)

    def history(self, connection_id: str) -> HistorySettings:
        """The connection's history import controls (P11.55); the defaults for an unknown connection."""
        with self._engine.connect() as conn:
            row = conn.execute(
                select(connections.c.history_paused, connections.c.history_depth_days).where(
                    connections.c.connection_id == connection_id
                )
            ).first()
        if row is None:
            return HistorySettings()
        return HistorySettings(bool(row.history_paused), row.history_depth_days)

    def history_paused(self) -> frozenset[str]:
        """The connections whose history import is paused (the dispatcher's ``history_paused``, P11.55)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(connections.c.connection_id).where(connections.c.history_paused != 0)
            ).scalars()
            return frozenset(str(r) for r in rows)

    def set_history(
        self,
        connection_id: str,
        *,
        max_depth_days: int,
        paused: bool | None = None,
        depth_days: int | None = None,
        reset_depth: bool = False,
    ) -> HistorySettings:
        """Change the given history controls (P11.55). ``depth_days`` is 1 to ``max_depth_days`` (the
        connector's deepest declared history); ``reset_depth`` goes back to the declared depth."""
        return self.update_settings(
            connection_id,
            max_depth_days=max_depth_days,
            paused=paused,
            depth_days=depth_days,
            reset_depth=reset_depth,
        )

    def set_stream(
        self,
        connection_id: str,
        stream: str,
        *,
        min_every: timedelta,
        enabled: bool | None = None,
        every: timedelta | None = None,
        reset_every: bool = False,
    ) -> StreamSetting:
        """Change the given fields of one stream; ``reset_every`` goes back to "Sync every". An override is
        never shorter than the stream's freshness floor ``min_every`` (ADR-0038)."""
        current = self.settings(connection_id).get(stream, StreamSetting())
        changed = current
        if enabled is not None:
            changed = replace(changed, enabled=enabled)
        if reset_every:
            changed = replace(changed, every=None)
        elif every is not None:
            if every < min_every:
                raise ProjectModelError(
                    f"the schedule cannot be shorter than this feed's freshness floor ({_label(min_every)})"
                )
            changed = replace(changed, every=every)
        values = {
            "connection_id": connection_id,
            "stream": stream,
            "enabled": 1 if changed.enabled else 0,
            "every_seconds": int(changed.every.total_seconds()) if changed.every is not None else None,
            "updated_at": self._clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        with self._engine.begin() as conn:
            exists = conn.execute(
                select(connections.c.connection_id).where(connections.c.connection_id == connection_id)
            ).first()
            if exists is None:
                raise ProjectNotFoundError(f"connection {connection_id} does not exist")
            conn.execute(
                insert(connection_streams)
                .values(values)
                .on_conflict_do_update(
                    index_elements=[connection_streams.c.connection_id, connection_streams.c.stream],
                    set_={k: values[k] for k in ("enabled", "every_seconds", "updated_at")},
                )
            )
        return changed

    def plans(self, connection_id: str, declared: Iterable[StreamPlan]) -> list[StreamPlan]:
        """The scheduler's plans of a connection: switched-off streams dropped, each interval effective
        (``effective_plan``: the override or "Sync every", never shorter than the floor, ADR-0038)."""
        settings = self.settings(connection_id)
        sync_every = self.sync_every(connection_id)
        out: list[StreamPlan] = []
        for plan in declared:
            setting = settings.get(plan.stream, StreamSetting())
            if not setting.enabled:
                continue
            out.append(effective_plan(plan, sync_every, setting.every))
        return out

    # --- activity -----------------------------------------------------------------------------------------

    def lake_accounts(self) -> dict[str, frozenset[tuple[str, str]]]:
        """Per connection, the (source, lake account) pairs its pulls wrote (``connection_lake_accounts``).

        The panel's "Data available" needs one of them in the published ``meta.pulls`` (P11.50): an
        account of another connection, even of the same source, never counts (U-09)."""
        la = connection_lake_accounts.c
        out: dict[str, set[tuple[str, str]]] = {}
        with self._engine.connect() as conn:
            for r in conn.execute(select(la.connection_id, la.source, la.account_id)):
                out.setdefault(r.connection_id, set()).add((r.source, r.account_id))
        return {k: frozenset(v) for k, v in out.items()}

    def recent_runs(
        self, connection_id: str, limit: int = RECENT_RUNS, include: frozenset[int] = frozenset()
    ) -> tuple[JobRun, ...]:
        """The newest ``limit`` started jobs of the connection (running, done or failed) plus every started
        job of ``include`` not already among them, newest first by finish (a running job by start).

        ``include`` carries the job ids of the connection's open sync errors (P24.56): a failed run stays in
        the run history after a later cycle of ``limit`` or more good runs. Bounded by ``limit`` plus the
        include set (itself capped by ``OPEN_ERRORS``); a job of another connection is never read (U-09)."""
        j = jobs.c
        moment = func.coalesce(j.finished_at, j.started_at)
        columns = (
            j.job_id,
            j.stream,
            j.kind,
            j.status,
            j.window_start,
            j.window_end,
            j.started_at,
            j.finished_at,
            j.error_kind,
            j.error,
            j.row_count,
        )
        mine = (j.source_id == connection_id, j.started_at.is_not(None))
        with self._engine.connect() as conn:
            rows = list(
                conn.execute(
                    select(*columns).where(*mine).order_by(moment.desc(), j.job_id.desc()).limit(limit)
                ).all()
            )
            missing = set(include) - {int(r.job_id) for r in rows}
            if missing:
                rows += conn.execute(select(*columns).where(*mine, j.job_id.in_(sorted(missing)))).all()
        rows.sort(key=lambda r: (r.finished_at or r.started_at, int(r.job_id)), reverse=True)
        return tuple(
            JobRun(
                job_id=int(r.job_id),
                stream=r.stream,
                kind=r.kind,
                status=r.status,
                window_start=r.window_start,
                window_end=r.window_end,
                started_at=from_text(r.started_at) if r.started_at is not None else None,
                finished_at=from_text(r.finished_at) if r.finished_at is not None else None,
                error_kind=r.error_kind,
                error=r.error,
                rows=None if r.row_count is None else int(r.row_count),
            )
            for r in rows
        )

    def last_syncs(self) -> dict[str, datetime]:
        """The newest finished successful pull of every connection that has one (the list's "Last sync")."""
        j = jobs.c
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(j.source_id, func.max(j.finished_at))
                .where(j.status == JobStatus.DONE.value, j.finished_at.is_not(None))
                .group_by(j.source_id)
            ).all()
        return {source_id: from_text(at) for source_id, at in rows if at is not None}

    def last_pulled_day(self, connection_id: str, stream: str, *, publication_lag_days: int) -> date | None:
        """The newest day this connection's own successful data pulls of ``stream`` reached (P11.13).

        A windowed pull (backfill, gap fill, a dated scheduled pull) reached its ``window_end``; a pull that
        chose its window when it ran reached the newest published day of the day it finished
        (``finished_at - publication_lag_days``). Read from this connection's jobs only, never from another
        connection's lake files of the same source (U-09). ``None``: it never pulled the stream.
        """
        j = jobs.c
        done = (
            (j.source_id == connection_id)
            & (j.stream == stream)
            & (j.status == JobStatus.DONE.value)
            & j.kind.in_([k.value for k in _DATA_PULLS])
        )
        with self._engine.connect() as conn:
            window_end = conn.execute(select(func.max(j.window_end)).where(done)).scalar_one_or_none()
            finished = conn.execute(
                select(func.max(j.finished_at)).where(done, j.window_end.is_(None))
            ).scalar_one_or_none()
        days: list[date] = []
        if window_end is not None:
            days.append(date.fromisoformat(window_end))
        if finished is not None:
            days.append(from_text(finished).date() - timedelta(days=publication_lag_days))
        return max(days, default=None)

    def sync_activity(self) -> dict[str, SyncActivity]:
        """Every connection's queued and running jobs, streams with a success and next run (P13.18)."""
        j = jobs.c
        with self._engine.connect() as conn:
            job_rows = conn.execute(
                select(j.source_id, j.stream, j.status, func.count())
                .where(
                    or_(
                        j.status.in_([s.value for s in (JobStatus.QUEUED, JobStatus.RUNNING)]),
                        (j.status == JobStatus.DONE.value) & j.kind.in_([k.value for k in _DATA_PULLS]),
                    )
                )
                .group_by(j.source_id, j.stream, j.status)
            ).all()
            due_rows = conn.execute(select(stream_schedule)).all()
            window_rows = conn.execute(
                select(j.source_id, func.max(j.window_end))
                .where(
                    j.status == JobStatus.DONE.value,
                    j.kind.in_([k.value for k in _DATA_PULLS]),
                    j.window_end.is_not(None),
                )
                .group_by(j.source_id)
            ).all()
            ranked = (
                select(
                    j.source_id,
                    j.stream,
                    j.status,
                    j.finished_at,
                    func.row_number()
                    .over(
                        partition_by=[j.source_id, j.stream],
                        order_by=[j.finished_at.desc(), j.job_id.desc()],
                    )
                    .label("rank"),
                )
                .where(
                    j.status.in_([JobStatus.DONE.value, JobStatus.FAILED.value]),
                    j.kind == JobKind.PULL.value,
                    j.finished_at.is_not(None),
                    # P11.51: a pull that stopped only because nothing was bound is not a failed feed
                    ~(
                        (j.status == JobStatus.FAILED.value)
                        & func.coalesce(j.error, "").contains(NOTHING_BOUND_TEXT)
                    ),
                )
                .subquery()
            )
            newest_rows = conn.execute(
                select(ranked.c.source_id, ranked.c.stream, ranked.c.status).where(ranked.c.rank == 1)
            ).all()
            pull_success_rows = conn.execute(
                select(j.source_id, j.stream, func.max(j.finished_at))
                .where(
                    j.status == JobStatus.DONE.value,
                    j.kind == JobKind.PULL.value,
                    j.finished_at.is_not(None),
                )
                .group_by(j.source_id, j.stream)
            ).all()
            active_pull_rows = conn.execute(
                select(j.source_id, j.stream, j.status)
                .where(
                    j.kind == JobKind.PULL.value,
                    j.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
                )
                .distinct()
            ).all()
            hour_ago = to_text(self._clock() - timedelta(hours=1))
            finished = j.status.in_([JobStatus.DONE.value, JobStatus.FAILED.value])
            history_rows = conn.execute(
                select(
                    j.source_id,
                    j.stream,
                    func.sum(case((j.status == JobStatus.DONE.value, 1), else_=0)),
                    func.sum(case((j.status == JobStatus.FAILED.value, 1), else_=0)),
                    func.sum(case((finished, 0), else_=1)),
                    func.min(case((j.status == JobStatus.DONE.value, j.window_start), else_=None)),
                    func.sum(case((finished & (j.finished_at >= hour_ago), 1), else_=0)),
                )
                .where(j.kind.in_([k.value for k in _HISTORY]))
                .group_by(j.source_id, j.stream)
            ).all()
        pulled = {sid: date.fromisoformat(end) for sid, end in window_rows}
        incremental: dict[str, dict[str, Literal["queued", "running"]]] = {}
        for source_id, stream, status in active_pull_rows:
            lane = incremental.setdefault(source_id, {})
            if status == JobStatus.RUNNING.value or stream not in lane:
                lane[stream] = "running" if status == JobStatus.RUNNING.value else "queued"
        # the stream's health is its newest finished scheduled or manual pull only (P11.37)
        health: dict[str, dict[str, StreamHealth]] = {}
        failed: dict[str, set[str]] = {}
        for source_id, stream, status in newest_rows:
            state: StreamHealth = "ok"
            if status == JobStatus.FAILED.value:
                state = "retrying" if stream in incremental.get(source_id, {}) else "failed"
                failed.setdefault(source_id, set()).add(stream)
            health.setdefault(source_id, {})[stream] = state
        # P11.39: a held stream needs attention; it is not a failed feed
        for source_id, stream in StreamHoldStore(self._engine).holds():
            health.setdefault(source_id, {})[stream] = "needs_attention"
            failed.get(source_id, set()).discard(stream)
        pull_success: dict[str, dict[str, datetime]] = {}
        for source_id, stream, at in pull_success_rows:
            pull_success.setdefault(source_id, {})[stream] = from_text(at)
        history: dict[str, dict[str, HistoryProgress]] = {}
        for source_id, stream, h_done, h_failed, h_pending, oldest, recent in history_rows:
            history.setdefault(source_id, {})[stream] = HistoryProgress(
                done=int(h_done or 0),
                failed=int(h_failed or 0),
                pending=int(h_pending or 0),
                oldest_day=date.fromisoformat(oldest) if oldest is not None else None,
                finished_last_hour=int(recent or 0),
            )
        counts: dict[str, dict[str, int]] = {}
        done: dict[str, set[str]] = {}
        per_stream: dict[str, dict[str, Literal["queued", "running"]]] = {}
        for source_id, stream, status, n in job_rows:
            if status == JobStatus.DONE.value:
                done.setdefault(source_id, set()).add(stream)
            else:
                per = counts.setdefault(source_id, {})
                per[status] = per.get(status, 0) + int(n)
                states = per_stream.setdefault(source_id, {})
                if status == JobStatus.RUNNING.value or stream not in states:
                    states[stream] = "running" if status == JobStatus.RUNNING.value else "queued"
        due: dict[str, dict[str, datetime]] = {}
        for r in due_rows:
            due.setdefault(r.source_id, {})[r.stream] = from_text(r.next_due)
        return {
            sid: SyncActivity(
                queued=counts.get(sid, {}).get(JobStatus.QUEUED.value, 0),
                running=counts.get(sid, {}).get(JobStatus.RUNNING.value, 0),
                done_streams=frozenset(done.get(sid, ())),
                streams=per_stream.get(sid, {}),
                next_due=due.get(sid, {}),
                pulled_through=pulled.get(sid),
                failed_streams=frozenset(failed.get(sid, ())),
                health=health.get(sid, {}),
                incremental=incremental.get(sid, {}),
                last_pull_success=pull_success.get(sid, {}),
                history=history.get(sid, {}),
            )
            for sid in {*counts, *done, *due, *pulled, *health, *history}
        }

    def activity(
        self,
        connection_id: str,
        *,
        recent_errors: int = RECENT_ERRORS,
        open_errors: int = OPEN_ERRORS,
    ) -> ConnectionActivity:
        """Backfill counts, last success per stream and the connection's sync errors (P15.05): every open
        error (at most ``open_errors``, newest first), then the newest ``recent_errors`` errors resolved in
        the last ``RESOLVED_ERRORS_FOR`` (newest resolution first). Resolution is read from state only.

        Bounded as the job history grows (P15.26): only the failed jobs of the last ``ERRORS_LOOKBACK`` are
        read (light columns; the error text only of the errors returned), only the good jobs that
        finished after the oldest of them, once, and each failure is resolved through a per-stream index
        instead of a scan of every later good job (P15 review r1: never one scan per failure). On
        ``auth_error`` the open credential errors older than the lookback (at most ``open_errors``) are read
        too (P15.27), so the page keeps the red section; one that a good pull had resolved before the
        connection was held stays resolved (P15.30).

        The limits apply after resolution, to open and resolved errors apart: many failures of one stream,
        open or resolved, never push an open error (P15.28) or a newer resolution (P15.32) out."""
        j = jobs.c
        status = j.status
        lookback = to_text(self._clock() - ERRORS_LOOKBACK)
        with self._engine.connect() as conn:
            backfill_rows = conn.execute(
                select(
                    j.stream,
                    func.count(),
                    func.sum(case((status == JobStatus.DONE.value, 1), else_=0)),
                    func.sum(case((status == JobStatus.FAILED.value, 1), else_=0)),
                )
                .where(j.source_id == connection_id, j.kind == JobKind.BACKFILL.value)
                .group_by(j.stream)
                .order_by(j.stream)
            ).all()
            success_rows = conn.execute(
                select(j.stream, func.max(j.finished_at))
                .where(
                    j.source_id == connection_id,
                    status == JobStatus.DONE.value,
                    j.finished_at.is_not(None),
                )
                .group_by(j.stream)
            ).all()
            held = conn.execute(
                select(connections.c.credential_checked_at, connections.c.status).where(
                    connections.c.connection_id == connection_id
                )
            ).one_or_none()
            failed_columns = (
                j.job_id,
                j.stream,
                j.kind,
                j.window_start,
                j.window_end,
                j.finished_at,
                j.error_kind,
                j.credential_checked_at,
            )
            rejected = held is not None and held.status == AUTH_ERROR
            # P15.28, P15.32: every failure of the lookback (light columns, no error text) is resolved in
            # Python against one read of the good jobs below, so no row cap hides an open or a resolved error;
            # the text is read only for the errors listed (review r1: no per-failure scan of the good jobs)
            candidates = conn.execute(
                select(*failed_columns)
                .where(
                    j.source_id == connection_id,
                    status == JobStatus.FAILED.value,
                    j.error.is_not(None),
                    j.finished_at >= lookback,
                )
                .order_by(j.finished_at.desc(), j.job_id.desc())
            ).all()
            # P15.30: the start of the newest good pull; a credential error that finished before it had been
            # resolved before this hold (``_resolved_at``: a held connection starts no pull)
            newest_start = (
                conn.execute(
                    select(func.max(j.started_at)).where(
                        j.source_id == connection_id,
                        status == JobStatus.DONE.value,
                        j.kind.in_([k.value for k in _DATA_PULLS]),
                        j.finished_at.is_not(None),
                    )
                ).scalar_one_or_none()
                if rejected
                else None
            )
            # P15.27: on auth_error a credential error after the last passed test and the last good pull's
            # start stays open (P15.25), so the lookback must not hide it; at most ``open_errors`` of them
            stale_credential = (
                conn.execute(
                    select(*failed_columns)
                    .where(
                        j.source_id == connection_id,
                        status == JobStatus.FAILED.value,
                        j.error.is_not(None),
                        j.error_kind.in_(sorted(CREDENTIAL_ERRORS)),
                        j.finished_at < lookback,
                        *(
                            # not resolved by the last passed test (``_resolved_at``: test after failure)
                            (j.finished_at >= to_text(datetime.fromisoformat(held.credential_checked_at)),)
                            if held is not None and held.credential_checked_at
                            else ()
                        ),
                        *((j.finished_at >= newest_start,) if newest_start is not None else ()),
                    )
                    .order_by(j.finished_at.desc(), j.job_id.desc())
                    .limit(open_errors)
                ).all()
                if rejected
                else []
            )
            oldest = min((r.finished_at for r in candidates if r.finished_at is not None), default=None)
            done_rows = (
                conn.execute(
                    select(j.stream, j.kind, j.window_start, j.window_end, j.started_at, j.finished_at)
                    .where(
                        j.source_id == connection_id,
                        status == JobStatus.DONE.value,
                        j.finished_at.is_not(None),
                        j.finished_at > oldest,
                    )
                    .order_by(j.finished_at, j.job_id)
                ).all()
                if oldest is not None
                else []
            )
            checked = held.credential_checked_at if held is not None else None
            checked_at = datetime.fromisoformat(checked) if checked else None
            successes = _DoneIndex(
                [
                    _Done(
                        r.stream,
                        r.kind,
                        r.window_start,
                        r.window_end,
                        from_text(r.finished_at),
                        from_text(r.started_at) if r.started_at is not None else None,
                    )
                    for r in done_rows
                ]
            )
            resolved = [
                replace(f, resolved_at=_resolved_at(f, successes, checked_at, rejected))
                for f in map(_failure, (*candidates, *stale_credential))  # newest first
            ]
            since = self._clock() - RESOLVED_ERRORS_FOR
            still_open = [f for f in resolved if f.resolved_at is None][:open_errors]
            recent = sorted(
                (f for f in resolved if f.resolved_at is not None and f.resolved_at >= since),
                key=lambda f: (f.resolved_at, f.job_id),
                reverse=True,
            )[:recent_errors]
            listed = (*still_open, *recent)
            texts = {
                int(job_id): error
                for job_id, error in conn.execute(
                    select(j.job_id, j.error).where(j.job_id.in_([f.job_id for f in listed]))
                )
            }
        backfill = {}
        for stream, total, done, failed in backfill_rows:
            total, done, failed = int(total), int(done or 0), int(failed or 0)
            backfill[stream] = BackfillProgress(
                total=total, done=done, failed=failed, pending=total - done - failed
            )
        return ConnectionActivity(
            backfill=backfill,
            last_success={stream: from_text(at) for stream, at in success_rows if at is not None},
            errors=tuple(replace(f, error=texts[f.job_id]) for f in listed if f.job_id in texts),
        )


def _failure(row: Any) -> JobFailure:
    """A failed ``jobs`` row as a ``JobFailure`` without its error text (read later, for the listed ones)."""
    return JobFailure(
        stream=row.stream,
        kind=row.kind,
        window_start=row.window_start,
        window_end=row.window_end,
        failed_at=from_text(row.finished_at) if row.finished_at is not None else None,
        error="",
        job_id=int(row.job_id),
        error_kind=row.error_kind,
        tested_at=datetime.fromisoformat(row.credential_checked_at) if row.credential_checked_at else None,
    )


@dataclass(frozen=True)
class _Done:
    stream: str
    kind: str
    window_start: str | None
    window_end: str | None
    finished_at: datetime
    started_at: datetime | None = None


class _DoneIndex:
    """Good jobs ordered by parsed finish time, overall and per stream, for the first one after a moment."""

    def __init__(self, done: list[_Done]) -> None:
        self.all = sorted(done, key=lambda d: d.finished_at)
        self.times = [d.finished_at for d in self.all]
        self.by_stream: dict[str, list[_Done]] = {}
        for d in self.all:
            self.by_stream.setdefault(d.stream, []).append(d)
        self.stream_times = {s: [d.finished_at for d in ds] for s, ds in self.by_stream.items()}

    def first_after(self, at: datetime) -> _Done | None:
        i = bisect_right(self.times, at)
        return self.all[i] if i < len(self.all) else None

    def first_pull_started_after(self, at: datetime, *, before: datetime | None = None) -> _Done | None:
        """The first good data pull (any stream) that started after ``at`` and finished before ``before``.
        A held connection starts none; it does start a repo sync asked for by hand, so that never counts."""
        for d in islice(self.all, bisect_right(self.times, at), None):
            if before is not None and d.finished_at >= before:
                return None
            if d.kind in _DATA_PULLS and d.started_at is not None and d.started_at > at:
                return d
        return None

    def stream_after(self, stream: str, at: datetime) -> Iterator[_Done]:
        same = self.by_stream.get(stream, [])
        return islice(same, bisect_right(self.stream_times.get(stream, []), at), None)


_PULL_RESOLVERS: Final = frozenset({JobKind.PULL.value, JobKind.BACKFILL.value})
"""A failed scheduled or manual pull is resolved by a later good pull or backfill of its stream."""


def _resolved_at(
    failure: JobFailure, successes: _DoneIndex, checked_at: datetime | None, rejected: bool = False
) -> datetime | None:
    """When ``failure`` was resolved (P15.05), from job and connection state only (U-01); ``None`` = open.

    A credential error (``auth``/``permission``) is resolved by a later passed connection test, at its time
    (only a test moves a connection off ``auth_error`` and records when), unless it was no longer open then
    (P15.29): a good pull of any stream that started after it (a held connection starts no pull) and finished
    before the test resolved it first, at that pull's finish. That test is the first one after the error
    (``tested_at``, P15.31), so a second passed test re-dates nothing; ``checked_at`` (the newest test) stands
    in only for an error recorded after a test that had passed later than it. Without a test, while the
    connection is ``auth_error`` (``rejected``), only such a pull resolves it: it ran before this hold, so a
    new hold does not reopen the error (P15.30); a repo sync or an in-flight pull finishing after the 401
    proves nothing and it stays open (P15.25). A stray 401 that never stopped the connection, or one whose
    credential was replaced, is resolved by the first later good job of any stream. A pull error is resolved
    by the first later good pull or backfill of the same stream; a backfill or gap-fill error by the first
    later good data job of the same stream whose window covers its window; any other job by a later good job
    of the same kind and stream."""
    failed_at = failure.failed_at
    if failed_at is None:
        return None
    if failure.error_kind in CREDENTIAL_ERRORS:
        checked_at = failure.tested_at or checked_at
        if checked_at is not None and checked_at > failed_at:
            # P15.29: the test resolves it only if it was still open then: a good pull that started after
            # the failure (so the connection was not held, ``credential_hold``) and finished before the test
            # resolved it first; an in-flight pull started before the failure proves nothing (P15.25)
            earlier = successes.first_pull_started_after(failed_at, before=checked_at)
            return earlier.finished_at if earlier is not None else checked_at
        first = (
            successes.first_pull_started_after(failed_at) if rejected else successes.first_after(failed_at)
        )
        return first.finished_at if first is not None else None
    same = successes.stream_after(failure.stream, failed_at)
    if failure.kind == JobKind.PULL.value:
        match = next((d for d in same if d.kind in _PULL_RESOLVERS), None)
    elif failure.kind in _HISTORY:
        match = next((d for d in same if d.kind in _DATA_PULLS and _covers(d, failure)), None)
    else:
        match = next((d for d in same if d.kind == failure.kind), None)
    return match.finished_at if match is not None else None


def _covers(done: _Done, failure: JobFailure) -> bool:
    """``done``'s window holds every day of ``failure``'s window (a failure without a window: any window)."""
    if failure.window_start is None or failure.window_end is None:
        return True
    if done.window_start is None or done.window_end is None:
        return False
    return done.window_start <= failure.window_start and done.window_end >= failure.window_end


def _label(every: timedelta) -> str:
    seconds = int(every.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"
