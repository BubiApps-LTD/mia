# SPDX-License-Identifier: AGPL-3.0-only

"""Connector pulls in the app's in-process scheduler (P11.13, ADR-0004, T-01, U-06).

The app is the writer process: its scheduler runs the saved connections' pulls next to the repo syncs.

- **Plans.** Every tick the scheduler asks ``plans()``: each ``active`` connection with a saved credential
  whose connector this build ships gets its declared streams as ``StreamPlan``s, with the panel's stream
  settings applied (``ConnectionStreamStore.plans``: switched-off streams dropped, overrides kept). A
  connection added, verified, switched off or disconnected since the last tick is planned accordingly; a
  rejected or disconnected one is held by ``credential_hold`` (J-09). Connections the demo registered have
  no credential and are never pulled. A connector that declares no credential (``auth.type: none``: the
  built-in ECB rates, ``mia.state.builtin``, P14.06) is planned and pulled without one, except in demo
  mode (the demo lake holds synthetic rates under the same account).
- **Handler.** One handler per job kind (``pull``, ``backfill``, ``gap_fill``), wrapped in
  ``credential_guard`` so a repeatedly rejected credential (three 401s from distinct jobs within an hour,
  one ``AuthStrikes`` per writer, P15.02) sets ``auth_error`` and holds the connection. A job names
  the connection (``Job.source_id``); the handler decrypts its credential here, in the writer (never shown,
  U-08), builds the connector with it and writes the stream's pull to the lake through the connector's
  ``pull_stream_to_lake``. A pull that wrote at least one lake record marks the lake dirty
  (``mia.warehouse.publisher.mark_dirty``); the job ends right after the lake write and the writer's one
  publisher publishes the coalesced writes (P11.33), so no job waits on the warehouse refresh lock. A job
  that ends without a lake write (its window wholly older than the source keeps, a backfill chunk every
  bound part already holds, a connector that found nothing) is marked visible at once with the current
  generation (``mark_job_published_now``, P11.62): no publish would ever follow it. While the lake holds
  unpublished writes (an earlier run of the job may have written those days) the next publish marks it.
- **Window.** A dated job (backfill chunk, gap fill) pulls its window. A scheduled or "Sync now" pull
  re-reads from the newest day this connection itself pulled (restatement window, ``pull_window``); a
  stream it never pulled starts at the newest published day (history comes from backfill). A
  ``full_snapshot`` stream is a snapshot taken now: its window is today.

- **Scope (P11.14).** A connector whose ``pull_stream_to_lake`` takes ``scope`` gets a ``PullScope``: the
  connection's bound parts (a RevenueCat project, a GA4 property) and the GA4 definitions the agent put on
  the schedule. A pull that needs a bound part and finds none stops with that reason (``NothingBound``).
  A connector that takes ``transport`` is built with the pulls' transport (tests drive the fake APIs).
- **Backfill (P11.14).** The first time a connection is planned (it passed its connection test), every
  ``date_window`` stream that is on and declares a history gets its backfill queued once
  (``JobQueue.enqueue_backfill``: ``[today - depth, today - publication lag]``, where depth is the
  declared ``backfill_depth_days`` limited by the connection's "History depth" (P11.55), in
  ``max_window_days`` chunks, newest first, at the lowest priority), so the newest days arrive first. A
  connector whose pulls read bound parts (``bound_selector``: RevenueCat projects, GA4 properties) is
  backfilled per part (P11 review r1): nothing is queued while no part is bound (the chunks would only stop
  with ``NothingBound``), and every part bound later gets the history queued again. While nothing of such a
  connection is bound it is not planned at all (P11.51): no scheduled pull, no ``next_due``, no gap scan. The
  parts whose backfill was queued are kept in the ``settings`` key ``pulls.backfilled.<connection id>``
  (stream → parts), so an app restart queues nothing twice. A backfill chunk of a gap-scanned stream reads
  only the bound parts whose lake days miss its window; when none does, it pulls nothing. A chunk already
  running when a part is bound read its scope before the binding and deduplicates the new part's chunk of that
  window, so the window is owed (``settings`` key ``pulls.backfill_owed.<connection id>``) and queued again
  once that run ends (P11 review r2).
- **Bound file listings (P11.41).** A connector with a ``listing_selector`` (Google Play ``store_app``)
  downloads only the bound parts' report files; account-wide files are always read and the connection is
  planned with nothing bound. Every part bound later gets one history pull of each ``file_listing`` stream
  (``_queue_listing_backfill``), recorded in ``pulls.backfilled.<connection id>`` like the part backfill.
  P14.04: the connector's ``part_streams`` (Play and App Store Connect per-app API streams) read only the
  bound apps; with none bound they are not planned (their ``plannable`` hook reads ``bound_selectors``), and
  a newly bound part gets the history of the ``date_window`` ones queued again.
- **Unplannable streams (P11.52).** A stream the connector's ``plannable(stream, connection)`` hook names a
  reason for cannot have data for the connection (RevenueCat ``transactions`` without an export bucket): it
  is not planned and its queued jobs and schedule row are dropped once. The hook reads ``ConnectionFacts``:
  the saved credential's filled field names, which every pull records (``record_credential_fields``).
- **Gap scan (P11.14).** ``ConnectionPulls`` is the scheduler's ``Coverage``: a stream the connector lists in
  ``gap_streams`` is covered on the days the lake holds for this connection's own accounts
  (``lake_accounts(scope)``, every one of them, ``LakeCoverage``); other streams (snapshots, file listings,
  report instances) are not gap-scanned. A connection without an account in the lake has no coverage. One
  scan asks ``for_scan()``, which reads the lake index once and shares it across the scan's streams (P11.35).
- **Lake accounts (KARAR review r1).** Every pull the handler writes records its lake account for the
  connection (``record_lake_account``) before the file is written, so deleting a project can leave its own
  connections' accounts out of the warehouse. A pull whose connection was deleted while it ran stops without
  writing (KARAR review r2). ``named_lake_accounts`` gives the accounts a connection's credential and bound
  parts name, so deleting a project also finds the accounts its connections pulled before revision 0023.

- **Restatements (P14.12).** A pull whose connector lists a ``Restatement`` afterwards (RevenueCat changed
  the measure layout of a chart) gets the stream's whole history depth queued again as backfill chunks, their
  ``requested_by`` naming the reason (``restatement: ...``), and the days to read again kept in the
  ``settings`` key ``pulls.restate.<connection id>`` (stream -> reason, time and day ranges). A backfill
  chunk that overlaps those days reads every bound part even where the lake holds its days; once it wrote,
  its days leave the record. History chunks queued again later (a released hold) restate the same way.

- **Stream holds (P11.39).** A pull that fails with a permanent error kind (``HOLDING_KINDS``: a missing
  permission, nothing bound, a refused egress host, a request rejected twice, a feed this version cannot
  read) puts only that stream on a "Needs attention" hold (``on_stopped``, the scheduler's ``stopped``
  hook; ``mia.state.holds``): its queued jobs and schedule row are dropped, and ``plans()`` leaves it out,
  so it gets no scheduled pull and no gap fill. ``plans()`` releases a hold whose basis changed (a new
  credential, a changed binding set or stream setting, another MIA version); Test and Sync now release the
  connection's holds in the panel. A released stream's history backfill is queued again.

A connector without ``pull_stream_to_lake`` cannot be pulled by this version: its job stops at once with a
message the panel shows ("Sync failed"), instead of waiting in the queue for a pull that never starts. A
shipped one is marked ``schedulable = False`` (P14.08), so the panel saves no key for it.
"""

import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import anyio.to_thread
import pyarrow as pa
from sqlalchemy import Engine

from mia import build
from mia.connectors.base.errors import CONFIG_UNBOUND, HOLDING_KINDS, UNKNOWN_STREAM, ConnectorError
from mia.connectors.base.http import Transport, make_client
from mia.connectors.base.jobs import AuthStrikes, credential_guard, credential_hold
from mia.connectors.base.plannable import ConnectionFacts, not_plannable
from mia.connectors.base.scope import NothingBound, PullScope, Restatement
from mia.connectors.base.spec import CONNECTOR_DISPATCH, AuthType, ConnectorSpec, Cursor, StreamSpec
from mia.connectors.base.windows import pull_window
from mia.lake.coverage import ConnectionLake, LakeCoverage
from mia.lake.manifest import LakeIndex, PullRecord
from mia.lake.suppression import pull_admission
from mia.lake.writer import LakeWriter, PullMeta
from mia.scheduler.buckets import BucketPolicy
from mia.scheduler.model import (
    Clock,
    Job,
    JobKind,
    JobStatus,
    Priority,
    StreamPlan,
    chunks_newest_first,
    utc_now,
)
from mia.scheduler.queue import JobQueue, day_range
from mia.scheduler.runner import DropJob, Handler, StopJob
from mia.state.builtin import builtin_pulls_on
from mia.state.connections import (
    ConnectionStreamStore,
    credential_record_id,
    record_credential_fields,
    record_lake_account,
    saved_credential_fields,
)
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, demo_connections
from mia.state.ga4 import SavedReportStore
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import Connection, ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.settings import get_setting, set_setting
from mia.warehouse.publisher import mark_dirty, mark_job_published_now

__all__ = ["PULL_KINDS", "ConnectionPulls", "named_lake_accounts", "shipped_connectors"]

log = logging.getLogger(__name__)

PULL_KINDS: Final = (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)
"""The job kinds that write a connection's data to the lake."""
BACKFILLED_KEY: Final = "pulls.backfilled."
"""``settings`` key prefix: a bound-part connection's backfilled parts by stream (``+ connection id``)."""
BACKFILL_OWED_KEY: Final = "pulls.backfill_owed."
"""``settings`` key prefix: chunks to queue again once their run ends, by stream (``+ connection id``)."""
RESTATE_KEY: Final = "pulls.restate."
"""``settings`` key prefix: days a restatement must read again, by stream (``+ connection id``, P14.12)."""
RESTATED_BY: Final = "restatement: "
"""``requested_by`` prefix of a restatement's chunks in the job history (P14.12)."""
PLANNED_STATUS: Final = "active"
"""Only a connection whose credential passed its test is pulled on schedule (P13.31); "Sync now" may queue
an untested one, and its pull then tests the credential the same way."""


Connectors = Callable[[], Mapping[str, Any]]
"""The connector instances of this build by connector id; a pull builds a new one with the credential."""
Credential = Callable[[str], Mapping[str, str]]


def _takes(function: Callable[..., object], name: str) -> bool:
    """Whether ``function`` accepts the keyword argument ``name``."""
    try:
        return name in inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False


def _no_credential(connector: Any) -> bool:
    """Whether ``connector`` declares no credential (``auth.type: none``, the built-in ECB rates, P14.06)."""
    spec = getattr(connector, "spec", None)
    return isinstance(spec, ConnectorSpec) and spec.auth.type is AuthType.NONE


def shipped_connectors() -> dict[str, Any]:
    """The connectors of this build with a declaration, by connector id (one instance each, no credential)."""
    from mia.connectors.registry import CONNECTORS  # every connector module loads only when pulls start

    found: dict[str, Any] = {}
    for factory in CONNECTORS:
        connector = factory()
        spec = getattr(connector, "spec", None)
        if isinstance(spec, ConnectorSpec):
            found[spec.id] = connector
    return found


def named_lake_accounts(
    engine: Engine, credential: Credential, connectors: Connectors
) -> Callable[[str], tuple[tuple[str, str], ...]]:
    """The lake accounts (source, account id) a connection's saved credential and bound parts name, by
    connection id (KARAR review r2): what its pulls write, also for pulls made before revision 0023 recorded
    them. Empty for a connection without a credential (the demo's), a connector of another version or without
    ``lake_accounts``, or a credential that names no account or cannot be read. Runs in the writer (U-08)."""

    def accounts(connection_id: str) -> tuple[tuple[str, str], ...]:
        snapshot = ProjectStore(engine).snapshot()
        connection = next((c for c in snapshot.connections if c.connection_id == connection_id), None)
        shipped = connectors().get(connection.source) if connection is not None else None
        if connection is None or shipped is None or getattr(shipped, "lake_accounts", None) is None:
            return ()
        bound: dict[str, set[str]] = {}
        for b in snapshot.bindings:
            if b.connection_id == connection_id:
                bound.setdefault(b.selector_type, set()).add(b.selector_value)
        try:
            connector = type(shipped)(dict(credential(connection_id)))
            named = connector.lake_accounts(PullScope({k: tuple(sorted(v)) for k, v in bound.items()}))
        except (LookupError, ConnectorError):
            return ()
        except Exception:
            # an unreadable credential never blocks a deletion; the recorded and bound accounts still count
            log.warning("connection %s: its credential could not be read for its accounts", connection_id)
            return ()
        return tuple((shipped.spec.id, a) for a in named)

    return accounts


class _RecordingWriter(LakeWriter):
    """The lake writer of one connection's job: records each pull's lake account first (KARAR review r1)
    and marks the lake dirty after each committed record, so the publisher publishes it (P11.33).

    A connection deleted while its pull ran (its project was deleted) writes nothing more: the pull stops
    (``StopJob``) instead of committing data the deletion has already left out (KARAR review r2). The pull's
    ``pulled_at`` is taken before the record, so a pull recorded just before a deletion is dated before its
    cutoff (the deletion takes it while holding the state write lock) and stays out of the warehouse too.
    """

    def __init__(
        self,
        lake: Path,
        engine: Engine,
        connection_id: str,
        clock: Clock = utc_now,
        *,
        marked: Clock = utc_now,
    ) -> None:
        super().__init__(lake, clock=self._stamp)
        self._marked = marked  # the scheduler's clock: when the write became unpublished
        self._engine = engine
        self._connection_id = connection_id
        self._now = clock
        self._pulled_at = clock()
        self.written = 0  # lake records this job committed (P11.62)
        self.rows = 0  # the rows those records hold, as the source returned them (P24.18)

    def _stamp(self) -> datetime:
        return self._pulled_at

    def now(self) -> datetime:
        """The job's clock (``_stamp`` serves the stamp of the pull being written)."""
        return self._now()

    def write_pull(
        self,
        meta: PullMeta,
        schema: pa.Schema,
        batches: Iterable[pa.RecordBatch],
        *,
        pulled_at: datetime | None = None,
        stored: list[pa.RecordBatch] | None = None,
    ) -> PullRecord:
        self._pulled_at = self._now() if pulled_at is None else pulled_at  # taken before the record
        if not record_lake_account(self._engine, self._connection_id, meta.source, meta.account_id):
            raise StopJob(
                f"connection {self._connection_id} was deleted while its pull ran; nothing is written"
            )
        record = super().write_pull(meta, schema, batches, pulled_at=self._pulled_at, stored=stored)
        mark_dirty(self._engine, self._marked(), record.pulled_at)
        self.written += 1
        self.rows += record.rows
        return record


class ConnectionPulls:
    def __init__(
        self,
        engine: Engine,
        lake: Path,
        credential: Credential,
        connectors: Connectors,
        *,
        transport: Transport | None = None,
        clock: Clock = utc_now,
    ) -> None:
        """``credential`` decrypts a connection's credential (``LookupError`` when none is saved);
        ``transport`` replaces the network in tests. The warehouse is published by the writer's publisher
        (``mia.warehouse.publisher``), never by a job."""
        self._engine = engine
        self._lake = lake
        self._credential = credential
        self._connectors = connectors
        self._transport = transport
        self._clock = clock
        self._projects = ProjectStore(engine)
        self._streams = ConnectionStreamStore(engine)
        self._queue = JobQueue(engine)
        self._backfilled: set[tuple[str, str]] = set()  # streams whose backfill is known to be queued
        self._waiting: set[str] = set()  # connections with nothing bound whose queue was dropped (P11.51)
        self._unplannable: set[tuple[str, str]] = set()  # streams that cannot have data, dropped (P11.52)
        self._holds = StreamHoldStore(engine)
        self._held: set[tuple[str, str]] = set()  # streams held at the last plan (P11.39)
        self._auth_strikes = AuthStrikes(clock)  # 401s per connection, before auth_error (P15.02)

    @property
    def auth_strikes(self) -> AuthStrikes:
        """The 401 strikes of each connection (P15.02), which ``sync_status`` shows (P16.05)."""
        return self._auth_strikes

    # --- planning ---------------------------------------------------------------------------------------

    def plans(self) -> list[StreamPlan]:
        """The scheduler's stream plans of every pullable connection, asked once per tick.

        A connector whose pulls read bound parts (``bound_selector``) is not planned while nothing of the
        connection is bound (P11.51): every pull would only stop with ``NothingBound``. It gets no
        scheduled pull, no ``next_due`` and no gap scan; its queued jobs and schedule are dropped once
        (``_wait_for_binding``). After the first binding the next tick plans its streams again (no
        ``next_due``: due at once) and the part backfill queues the history once.

        A stream its connector's ``plannable`` hook names a reason for (P11.52: it cannot have data, such
        as RevenueCat ``transactions`` without an export bucket) is not planned either; its queued jobs and
        schedule row are dropped once (``_drop_unplannable``). The hook reads non-secret connection facts
        only (the filled credential field names, never a value: U-08).
        """
        shipped = self._connectors()
        records = SqliteRecordStore(self._engine)
        snapshot = self._projects.snapshot()
        bound = {(b.connection_id, b.selector_type) for b in snapshot.bindings}
        held = self._current_holds()
        real_source = builtin_pulls_on(self._engine)
        made_by_demo = demo_connections(self._engine)
        out: list[StreamPlan] = []
        for c in snapshot.connections:
            connector = shipped.get(c.source)
            if connector is None or c.status != PLANNED_STATUS:
                continue
            if c.connection_id in made_by_demo:
                continue  # P22 review r1: its data is in the lake; an older saved key stays unused
            if _no_credential(connector) and not real_source:
                # P24.85: a built-in source (ECB) waits for the first real source; an empty or demo-only
                # install calls no host, and the demo's seeded rates serve demo answers
                self._wait_for_real_source(c.connection_id)
                continue
            if not _no_credential(connector) and records.load(credential_record_id(c.connection_id)) is None:
                continue  # the demo's connections: their data is in the lake, nothing to pull
            selector = getattr(connector, "bound_selector", None)
            if selector is not None and (c.connection_id, selector) not in bound:
                self._wait_for_binding(c.connection_id)
                continue
            self._waiting.discard(c.connection_id)
            spec: ConnectorSpec = connector.spec
            facts = ConnectionFacts(
                c.connection_id,
                saved_credential_fields(self._engine, c.connection_id),
                frozenset(t for cid, t in bound if cid == c.connection_id),
            )
            plannable = [s for s in spec.streams if self._plannable(connector, s.name, facts)]
            planned = self._streams.plans(c.connection_id, [s.plan(c.connection_id) for s in plannable])
            planned = [p for p in planned if (c.connection_id, p.stream) not in held]  # P11.39
            if getattr(connector, "pull_stream_to_lake", None) is not None and selector is not None:
                self._queue_part_backfill(c.connection_id, spec, planned, selector)
            elif getattr(connector, "pull_stream_to_lake", None) is not None:
                self._queue_backfill(c.connection_id, spec, planned)
                listing = getattr(connector, "listing_selector", None)
                if listing is not None:
                    parts = {
                        b.selector_value
                        for b in snapshot.bindings
                        if (b.connection_id, b.selector_type) == (c.connection_id, listing)
                    }
                    part_streams = frozenset(getattr(connector, "part_streams", frozenset()))
                    self._queue_listing_backfill(c.connection_id, spec, planned, parts, part_streams)
            out += planned
        return out

    def _current_holds(self) -> set[tuple[str, str]]:
        """The held streams now: a hold whose basis changed is released here, and a stream released since
        the last plan (here, or by Test or Sync now) gets its history backfill queued again (P11.39)."""
        holds = self._holds.holds()
        bases: dict[str, dict[str, Any]] = {}
        held: set[tuple[str, str]] = set()
        for key, hold in holds.items():
            basis = bases.get(hold.connection_id)
            if basis is None:
                basis = bases[hold.connection_id] = current_basis(
                    self._engine, hold.connection_id, build.build_id()
                )
            if self._holds.lapsed(hold, basis):
                self._holds.release(hold.connection_id, hold.stream)
                log.info("connection %s: the hold of %s lapsed (its basis changed)", *key)
                continue
            held.add(key)
        for connection_id, stream in self._held - held:
            self._forget_backfill(connection_id, stream)
        self._held = held
        return held

    def _forget_backfill(self, connection_id: str, stream: str) -> None:
        """A released stream's history chunks were dropped with its hold: queue them again on this plan."""
        self._backfilled.discard((connection_id, stream))
        key = BACKFILLED_KEY + connection_id
        stored = get_setting(self._engine, key)
        if isinstance(stored, dict) and stream in stored:
            set_setting(self._engine, key, {k: v for k, v in stored.items() if k != stream})

    def on_stopped(self, job: Job, kind: str, reason: str) -> None:
        """The scheduler's ``stopped`` hook: a permanent error holds only the job's stream (P11.39)."""
        if kind not in HOLDING_KINDS or job.kind not in PULL_KINDS:
            return
        if self._connection(job.source_id) is None:
            return  # deleted while it ran: nothing to hold
        self._holds.hold(
            job.source_id,
            job.stream,
            kind=kind,
            reason=reason,
            basis=current_basis(self._engine, job.source_id, build.build_id()),
            now=self._clock(),
        )
        self._queue.stop_stream(job.source_id, job.stream)
        self._held.add((job.source_id, job.stream))
        log.warning("connection %s: %s held for %s", job.source_id, job.stream, kind)

    def _plannable(self, connector: Any, stream: str, facts: ConnectionFacts) -> bool:
        """Whether ``stream`` can have data for the connection; else its queue and schedule go once."""
        key = (facts.connection_id, stream)
        if not_plannable(connector, stream, facts) is None:
            self._unplannable.discard(key)
            return True
        if key not in self._unplannable:
            self._queue.stop_stream(facts.connection_id, stream)
            self._unplannable.add(key)
        return False

    def _unplannable_now(self, connector: Any, job: Job) -> str | None:
        """The connector's reason ``job``'s stream cannot have data now (P14.14), dropping the stream's
        queued jobs and schedule row once; ``None`` when it is plannable."""
        bound = frozenset(
            b.selector_type for b in self._projects.snapshot().bindings if b.connection_id == job.source_id
        )
        facts = ConnectionFacts(job.source_id, saved_credential_fields(self._engine, job.source_id), bound)
        reason = not_plannable(connector, job.stream, facts)
        if reason is not None:
            self._plannable(connector, job.stream, facts)
        return reason

    def _wait_for_binding(self, connection_id: str) -> None:
        """Drop the queued jobs and the stream schedule of a connection with nothing bound, once per run.

        A running job finishes. The parts whose history was queued are forgotten too: nothing is bound,
        so a part bound again later gets its history queued again (its chunks read only the days it
        misses)."""
        if connection_id in self._waiting:
            return
        self._queue.stop_source(connection_id)
        key = BACKFILLED_KEY + connection_id
        if get_setting(self._engine, key):
            set_setting(self._engine, key, {})
        self._waiting.add(connection_id)

    def _wait_for_real_source(self, connection_id: str) -> None:
        """Drop the queued jobs and schedule of a built-in connection while the install holds no real source
        (P24.85), once per run; its history is queued again when the first real source arrives."""
        if connection_id in self._waiting:
            return
        self._wait_for_binding(connection_id)
        self._backfilled = {key for key in self._backfilled if key[0] != connection_id}

    def _queue_backfill(self, connection_id: str, spec: ConnectorSpec, planned: list[StreamPlan]) -> None:
        """Queue the history backfill of each planned ``date_window`` stream once (newest chunk first)."""
        wanted = [
            spec.stream(p.stream)
            for p in planned
            if (connection_id, p.stream) not in self._backfilled
            and spec.stream(p.stream).cursor is Cursor.DATE_WINDOW
            and spec.stream(p.stream).backfill_depth_days > 0
        ]
        if not wanted:
            return
        queued = {
            (j.source_id, j.stream) for j in self._queue.jobs(kind=JobKind.BACKFILL, source_id=connection_id)
        }
        for declared in wanted:
            self._backfilled.add((connection_id, declared.name))
            if (connection_id, declared.name) in queued:
                continue  # queued before (this run or an earlier one): never twice
            self._enqueue_history(connection_id, declared)

    def _queue_part_backfill(
        self, connection_id: str, spec: ConnectorSpec, planned: list[StreamPlan], selector: str
    ) -> None:
        """Queue the history backfill of each planned ``date_window`` stream for every newly bound part."""
        bound = set(self._scope(connection_id).bound(selector))
        if not bound:
            return  # nothing bound yet: a chunk would only stop with NothingBound and the history be lost
        key = BACKFILLED_KEY + connection_id
        stored = get_setting(self._engine, key)
        done: dict[str, list[str]] = dict(stored) if isinstance(stored, dict) else {}
        owed_key = BACKFILL_OWED_KEY + connection_id
        stored_owed = get_setting(self._engine, owed_key)
        owed: dict[str, list[list[Any]]] = dict(stored_owed) if isinstance(stored_owed, dict) else {}
        todo = [
            declared
            for declared in (spec.stream(p.stream) for p in planned)
            if declared.cursor is Cursor.DATE_WINDOW
            and declared.backfill_depth_days > 0
            and not bound <= set(done.get(declared.name, ()))  # else every bound part's history is queued
        ]
        if not todo and not any(owed.values()):
            return  # the steady state of every tick: no backfill row is read (P11.35)
        # only this connection's rows, read after ``bound``: see ``_requeue_owed``
        backfills = self._queue.jobs(kind=JobKind.BACKFILL, source_id=connection_id)
        changed = self._requeue_owed(connection_id, owed, {j.job_id: j for j in backfills})
        for declared in todo:
            had = set(done.get(declared.name, ()))
            # the chunks read every bound part; a part that holds a chunk's days is skipped when it runs
            windows = self._enqueue_history(connection_id, declared)
            running = {
                (j.window_start, j.window_end): j.job_id
                for j in backfills
                if (j.source_id, j.stream) == (connection_id, declared.name) and j.status is JobStatus.RUNNING
            }
            late = [[s.isoformat(), e.isoformat(), running[(s, e)]] for s, e in windows if (s, e) in running]
            if late:
                owed[declared.name] = [*owed.get(declared.name, []), *late]
            done[declared.name] = sorted(had | bound)
            changed = True
        if changed:
            set_setting(self._engine, owed_key, {k: v for k, v in owed.items() if v})
            set_setting(self._engine, key, done)

    def _queue_listing_backfill(
        self,
        connection_id: str,
        spec: ConnectorSpec,
        planned: list[StreamPlan],
        bound: set[str],
        part_streams: frozenset[str] = frozenset(),
    ) -> None:
        """Queue one history pull of each planned ``file_listing`` stream when a part is newly bound (P11.41).

        A connector with a ``listing_selector`` (Google Play: ``store_app``) lists every file but downloads
        only the bound parts' files whose generation the lake does not hold, so one pull now fetches a new
        part's whole history; the parts already covered are kept in ``pulls.backfilled.<connection id>``
        (stream -> parts), so a restart queues nothing twice. A history pull of the same day already active
        deduplicates it; the next scheduled pull then downloads the new part's files the same way.

        P14.04: a ``date_window`` stream among the connector's ``part_streams`` (Play ``vitals_daily``) reads
        only the bound parts, so a newly bound part gets that stream's history chunks queued again (they
        read every bound part; a part's unchanged days write nothing, V-08)."""
        if not bound:
            return
        key = BACKFILLED_KEY + connection_id
        stored = get_setting(self._engine, key)
        done: dict[str, list[str]] = dict(stored) if isinstance(stored, dict) else {}
        todo = [
            declared
            for declared in (spec.stream(p.stream) for p in planned)
            if (
                declared.cursor is Cursor.FILE_LISTING
                or (declared.cursor is Cursor.DATE_WINDOW and declared.name in part_streams)
            )
            and declared.backfill_depth_days > 0
            and not bound <= set(done.get(declared.name, ()))
        ]
        if not todo:
            return  # the steady state of every tick: one settings read
        now = self._clock()
        for declared in todo:
            if declared.cursor is Cursor.DATE_WINDOW:
                self._enqueue_history(connection_id, declared)
                done[declared.name] = sorted(set(done.get(declared.name, ())) | bound)
                continue
            self._queue.enqueue(
                JobKind.BACKFILL,
                connection_id,
                declared.name,
                priority=Priority.BACKFILL,
                now=now,
                window=(now.date(), now.date()),
            )
            done[declared.name] = sorted(set(done.get(declared.name, ())) | bound)
        set_setting(self._engine, key, done)

    def _requeue_owed(
        self, connection_id: str, owed: dict[str, list[list[Any]]], by_id: Mapping[int, Job]
    ) -> bool:
        """Queue again each owed chunk whose run (started before a part was bound, so without it) is over.

        A chunk running when a part is bound deduplicates that part's chunk of the same window, and its scope
        was read before the binding: the window is owed until that run ends. A chunk still queued (or
        retried) reads the bound parts when it runs, so it needs nothing more."""
        changed = False
        for stream, entries in owed.items():
            keep: list[list[Any]] = []
            for start, end, job_id in entries:
                job = by_id.get(int(job_id))
                if job is not None and job.status is JobStatus.RUNNING:
                    keep.append([start, end, job_id])
                    continue
                self._queue.enqueue(
                    JobKind.BACKFILL,
                    connection_id,
                    stream,
                    priority=Priority.BACKFILL,
                    now=self._clock(),
                    window=(date.fromisoformat(start), date.fromisoformat(end)),
                )  # an active job of the window (queued, or claimed since) reads the bound parts itself
                changed = True
            owed[stream] = keep
        return changed

    def _enqueue_history(
        self, connection_id: str, declared: StreamSpec, *, requested_by: str | None = None
    ) -> list[tuple[date, date]]:
        """Queue ``declared``'s history chunks; returns every chunk window (queued now or already active).
        ``requested_by`` is recorded on the chunks queued now (a restatement's reason, P14.12)."""
        now = self._clock()
        today = now.date()
        newest = today - timedelta(days=declared.schedule.publication_lag_days)
        # P11.55: the connection's history depth limits the declared one
        depth = self._streams.history(connection_id).depth_for(declared.backfill_depth_days)
        oldest = today - timedelta(days=depth)
        if oldest > newest:
            return []
        queued = self._queue.enqueue_backfill(
            connection_id,
            declared.name,
            oldest=oldest,
            newest=newest,
            max_window_days=declared.max_window_days,
            now=now,
        )
        if requested_by is not None:
            for job_id in queued:
                self._queue.set_requested_by(job_id, requested_by)
        return chunks_newest_first(oldest, newest, declared.max_window_days)

    def dispatch_policy(self, connection_id: str) -> BucketPolicy:
        """The job-dispatch policy of a connection (P11.36): its connector's ``dispatch`` declaration, or
        ``CONNECTOR_DISPATCH`` for an unknown connection or connector. Never derived from ``rate_limit``."""
        connection = self._connection(connection_id)
        shipped = self._connectors().get(connection.source) if connection is not None else None
        spec = getattr(shipped, "spec", None)
        return spec.dispatch if isinstance(spec, ConnectorSpec) else CONNECTOR_DISPATCH

    def history_paused(self) -> Callable[[], frozenset[str]]:
        """The dispatcher's ``history_paused``: connections whose history import is paused (P11.55)."""
        return self._streams.history_paused

    def held(self) -> Callable[[str], bool]:
        """The scheduler's ``held`` predicate: rejected or disconnected connections wait (J-09)."""
        return credential_hold(self._projects)

    def handlers(self) -> dict[JobKind, Handler]:
        guarded = credential_guard(self.handle, self._projects, self._auth_strikes)
        return dict.fromkeys(PULL_KINDS, guarded)

    # --- gap scan coverage ------------------------------------------------------------------------------

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        """The scheduler's ``Coverage``: the days of ``stream`` the lake holds for this connection's own
        accounts; empty for a stream its connector does not gap-scan or a connection without an account."""
        return self.covered_days_from(source_id, stream, None)

    def for_scan(self) -> "_ScanCoverage":
        """The coverage of one gap scan: the lake index is read once, at the first stream that needs it,
        and shared by the scan's other streams (P11.35)."""
        return _ScanCoverage(self, self._lake)

    def covered_days_from(
        self, source_id: str, stream: str, index: Callable[[], LakeIndex] | None
    ) -> set[date]:
        """``covered_days`` over the lake index ``index()`` gives (``None``: read the manifest now)."""
        connection = self._connection(source_id)
        shipped = self._connectors().get(connection.source) if connection is not None else None
        if connection is None or shipped is None or stream not in getattr(shipped, "gap_streams", ()):
            return set()
        try:
            values = self._credential(source_id)
            connector = self._build(shipped, values)
            accounts = tuple(connector.lake_accounts(self._scope(source_id)))
        except (LookupError, ConnectorError):
            return set()  # no credential, or one that names no account: nothing of this connection to scan
        if not accounts:
            return set()
        lake = {source_id: ConnectionLake(shipped.spec.id, accounts)}
        shared = index() if index is not None else None
        return LakeCoverage(self._lake, lake, index=shared).covered_days(source_id, stream)

    # --- running ----------------------------------------------------------------------------------------

    def _connection(self, connection_id: str) -> Connection | None:
        return next(
            (c for c in self._projects.snapshot().connections if c.connection_id == connection_id), None
        )

    def _scope(self, connection_id: str) -> PullScope:
        bound: dict[str, set[str]] = {}
        for b in self._projects.snapshot().bindings:
            if b.connection_id == connection_id:
                bound.setdefault(b.selector_type, set()).add(b.selector_value)
        saved = SavedReportStore(self._engine)

        def scheduled(property_id: str) -> list[str]:
            return [r.definition_json for r in saved.scheduled(property_id)]

        return PullScope({k: tuple(sorted(v)) for k, v in bound.items()}, scheduled)

    def build(self, shipped: Any, values: Mapping[str, str]) -> Any:
        """A connector of ``shipped``'s kind holding the credential (the start's re-test, P11.66)."""
        return self._build(shipped, values)

    def _build(self, shipped: Any, values: Mapping[str, str]) -> Any:
        """A new connector of ``shipped``'s kind holding the credential (and the pulls' transport and clock).

        The connector gets the pulls' clock: the window the pulls clamp to the source's retention is clamped
        again by a connector that needs its own time zone (Google Ads ``change_events``), and both must agree
        on now."""
        factory = type(shipped)
        options: dict[str, Any] = {}
        if self._transport is not None and _takes(factory, "transport"):
            options["transport"] = self._transport
        if _takes(factory, "now"):
            options["now"] = self._clock
        return factory(dict(values), **options)

    async def handle(self, job: Job) -> None:
        """Pull one stream of one connection into the lake; the publisher publishes it later (P11.33).

        A pull that wrote no lake record leaves nothing to publish: the job is visible at once in the current
        generation (P11.62)."""
        if not await self._pull(job):
            await anyio.to_thread.run_sync(mark_job_published_now, self._engine, job.job_id)

    async def _pull(self, job: Job) -> bool:
        """The pull of ``handle``; whether it wrote at least one lake record."""
        connection = self._connection(job.source_id)
        if connection is None:
            raise StopJob(f"connection {job.source_id} does not exist any more")
        shipped = self._connectors().get(connection.source)
        if shipped is None:
            raise StopJob(f"this version of MIA has no {connection.source} connector", kind=UNKNOWN_STREAM)
        spec: ConnectorSpec = shipped.spec
        try:
            declared = spec.stream(job.stream)
        except KeyError:
            raise StopJob(
                f"{spec.display_name} has no data feed {job.stream!r} in this version", kind=UNKNOWN_STREAM
            ) from None
        if getattr(shipped, "pull_stream_to_lake", None) is None:
            raise StopJob(
                f"MIA can't pull {spec.display_name} data on a schedule in this version yet",
                kind=UNKNOWN_STREAM,
            )
        values: Mapping[str, str] = {}
        if _no_credential(shipped) and not await anyio.to_thread.run_sync(builtin_pulls_on, self._engine):
            # P24.85: a chunk queued before the demo was chosen (or by an older version) is dropped with the
            # rest of the built-in's queue; no client is built, so no call leaves the install
            await anyio.to_thread.run_sync(self._wait_for_real_source, job.source_id)
            raise DropJob(
                "not scheduled: this install holds no real source yet, "
                "so the built-in ECB rates are not pulled"
            )
        if not _no_credential(shipped):  # P14.06: a built-in source (ECB) needs no credential
            if job.source_id in await anyio.to_thread.run_sync(demo_connections, self._engine):
                # P22 review r1: a demo connection runs on the sandbox; a key an earlier version saved for it
                # is never decrypted, so no pull of it reaches the provider
                raise StopJob(DEMO_CREDENTIAL_REFUSAL)
            try:
                values = await anyio.to_thread.run_sync(self._credential, job.source_id)
            except LookupError:
                raise StopJob("no credential is saved for this connection") from None
            # P11.52: the filled field names (never a value), so the planner needs no credential read
            await anyio.to_thread.run_sync(record_credential_fields, self._engine, job.source_id, values)
        reason = await anyio.to_thread.run_sync(self._unplannable_now, shipped, job)
        if reason is not None:
            # P14.14: planned while the credential's field names were unknown; it cannot pull anything, so
            # the job is dropped (no ``done`` row) and the stream's queue and schedule go with it
            raise DropJob(f"not scheduled: {reason}")
        window = self._window(job, declared)
        if window is None:
            log.info(
                "connection %s: %s window %s..%s is wholly older than the source keeps; not sent",
                job.source_id, job.stream, job.window_start, job.window_end,
            )  # fmt: skip
            return False
        start, end = window
        connector = self._build(shipped, values)
        client = make_client(spec.egress_domains, self._transport, rate_limit=spec.rate_limit)
        pull: Callable[..., Awaitable[object]] = connector.pull_stream_to_lake
        extra: dict[str, PullScope] = {}
        restating = job.kind is JobKind.BACKFILL and await anyio.to_thread.run_sync(
            self._restates, job.source_id, job.stream, start, end
        )
        if _takes(pull, "scope"):
            scope = self._scope(job.source_id)
            selector = getattr(shipped, "bound_selector", None)
            if (
                job.kind is JobKind.BACKFILL
                and not restating
                and selector is not None
                and scope.bound(selector)
            ):
                missing = await anyio.to_thread.run_sync(
                    self._missing_parts, connector, job, selector, scope, start, end
                )
                if not missing:
                    return False  # every bound part already holds this chunk's days: nothing to pull
                scope = replace(scope, bindings={**scope.bindings, selector: missing})
            extra = {"scope": scope}
        try:
            # P17 root cause: the erasure lock is waited for here without blocking the loop and held for the
            # whole pull; the connector's synchronous write_pull calls never wait on the loop
            async with pull_admission(self._lake.parent):
                writer = _RecordingWriter(self._lake, self._engine, job.source_id, marked=self._clock)
                await pull(client, writer, job.stream, start, end, **extra)
        except NothingBound as exc:
            raise StopJob(str(exc), kind=CONFIG_UNBOUND) from None
        except Exception:
            # review r1: a pull that asked for a re-read and then stopped (e.g. a later RevenueCat project of
            # the same pull refused) keeps that re-read; the next pull would not see the change again
            await self._plan_requested(connector, job, spec)
            raise
        if restating:
            await anyio.to_thread.run_sync(self._restated, job.source_id, job.stream, start, end)
        await self._plan_requested(connector, job, spec)
        if writer.written > 0:  # P24.18: the run history's Rows; a pull that recorded nothing keeps NULL
            await anyio.to_thread.run_sync(JobQueue(self._engine).record_rows, job.job_id, writer.rows)
        # the job ends here: the lake write marked the lake dirty and the publisher publishes it (P11.33)
        return writer.written > 0

    # --- restatements (P14.12) ---------------------------------------------------------------------------

    async def _plan_requested(self, connector: object, job: Job, spec: ConnectorSpec) -> None:
        """Plan the re-reads ``connector`` asked for during ``job``'s pull (``restatements``, P14.12)."""
        requested = tuple(getattr(connector, "restatements", None) or ())
        if requested:
            await anyio.to_thread.run_sync(self._plan_restatements, job.source_id, spec, requested)

    def _restate_days(self, connection_id: str) -> dict[str, dict[str, Any]]:
        stored = get_setting(self._engine, RESTATE_KEY + connection_id)
        return dict(stored) if isinstance(stored, dict) else {}

    def _plan_restatements(
        self, connection_id: str, spec: ConnectorSpec, requests: tuple[Restatement, ...]
    ) -> None:
        """Queue the whole history depth of each requested stream again and record the days to restate."""
        data = self._restate_days(connection_id)
        now = self._clock()
        for request in requests:
            try:
                declared = spec.stream(request.stream)
            except KeyError:
                continue
            if declared.cursor is not Cursor.DATE_WINDOW or declared.backfill_depth_days <= 0:
                continue
            windows = self._enqueue_history(
                connection_id, declared, requested_by=RESTATED_BY + request.reason
            )
            if not windows:
                continue
            before = data.get(request.stream, {}).get("days", [])
            ranges = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in before] + windows
            data[request.stream] = {
                "reason": request.reason,
                "requested_at": now.isoformat(),
                "days": [[a.isoformat(), b.isoformat()] for a, b in _merged(ranges)],
            }
            log.warning(
                "connection %s: %s is read again over %s..%s (%s)",
                connection_id, request.stream, min(w[0] for w in windows), max(w[1] for w in windows),
                request.reason,
            )  # fmt: skip
        set_setting(self._engine, RESTATE_KEY + connection_id, data)

    def _restates(self, connection_id: str, stream: str, start: date, end: date) -> bool:
        """Whether a backfill chunk of ``start``..``end`` overlaps days a restatement must read again."""
        days = self._restate_days(connection_id).get(stream, {}).get("days", [])
        return any(date.fromisoformat(a) <= end and start <= date.fromisoformat(b) for a, b in days)

    def _restated(self, connection_id: str, stream: str, start: date, end: date) -> None:
        """A restating chunk wrote: its days leave the record (the stream's entry goes when none is left)."""
        data = self._restate_days(connection_id)
        entry = data.get(stream)
        if not isinstance(entry, dict):
            return
        left: list[list[str]] = []
        for a, b in entry.get("days", []):
            first, last = date.fromisoformat(a), date.fromisoformat(b)
            if first < start:
                left.append([first.isoformat(), min(last, start - timedelta(days=1)).isoformat()])
            if last > end:
                left.append([max(first, end + timedelta(days=1)).isoformat(), last.isoformat()])
        if left:
            data[stream] = {**entry, "days": left}
        else:
            data.pop(stream)
        set_setting(self._engine, RESTATE_KEY + connection_id, data)

    def _missing_parts(
        self, connector: Any, job: Job, selector: str, scope: PullScope, start: date, end: date
    ) -> tuple[str, ...]:
        """The bound parts whose lake days of a gap-scanned stream miss ``[start, end]`` (all of them for any
        other stream): a part bound later is backfilled without reading the others' history again."""
        bound = scope.bound(selector)
        if job.stream not in getattr(connector, "gap_streams", ()):
            return bound
        days = set(day_range(start, end))
        missing: list[str] = []
        for part in bound:
            try:
                accounts = tuple(connector.lake_accounts(PullScope({selector: (part,)})))
            except ConnectorError:
                missing.append(part)  # the pull itself reports what is wrong with the part
                continue
            lake = {job.source_id: ConnectionLake(connector.spec.id, accounts)}
            covered = LakeCoverage(self._lake, lake).covered_days(job.source_id, job.stream)
            if not accounts or not days <= covered:
                missing.append(part)
        return tuple(missing)

    def _window(self, job: Job, declared: StreamSpec) -> tuple[date, date] | None:
        """The job's window, clamped at execution time to the days the source still keeps (a backfill or gap
        fill built on an earlier day, or one that waited in the queue); None when none is left (P11.42)."""
        start, end = self._job_window(job, declared)
        return retention_clamp(start, end, declared.retention_window_days, self._clock())

    def _job_window(self, job: Job, declared: StreamSpec) -> tuple[date, date]:
        if job.window_start is not None and job.window_end is not None:
            return job.window_start, job.window_end
        now = self._clock()
        if declared.cursor is Cursor.FULL_SNAPSHOT:
            return now.date(), now.date()  # a snapshot is taken now; its day is today's
        lag = declared.schedule.publication_lag_days
        # "today - lag" in the stream's publication time zone, after its publication time plus grace (P11.34):
        # an ASC pull at 00:26Z (16:26 PT) ends at the last Pacific day Apple has published
        newest = declared.schedule.newest_published_day(now)
        last = self._streams.last_pulled_day(job.source_id, job.stream, publication_lag_days=lag)
        window = pull_window(
            last,
            restatement_days=declared.restatement_days,
            backfill_depth_days=declared.backfill_depth_days,
            today=newest + timedelta(days=lag),
            publication_lag_days=lag,
        )
        # a history shorter than the publication lag leaves no day to re-read: pull the newest published one
        return window if window is not None else (newest, newest)


def _merged(ranges: Iterable[tuple[date, date]]) -> list[tuple[date, date]]:
    """Overlapping or adjacent inclusive day ranges joined, oldest first."""
    out: list[tuple[date, date]] = []
    for first, last in sorted(ranges):
        if out and first <= out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], max(out[-1][1], last))
        else:
            out.append((first, last))
    return out


def retention_clamp(
    start: date, end: date, retention_days: int | None, now: datetime
) -> tuple[date, date] | None:
    """``[start, end]`` without the days older than ``now`` - ``retention_days`` (UTC dates, the depth the
    history was queued with): a job that waited in the queue, or was built on an earlier day, never asks a
    source for days it no longer keeps (P11.42). None when every day is older; a source without a retention
    window keeps the window as is. A connector clamps further in its own time zone when its source needs it
    (Google Ads ``change_events``)."""
    if retention_days is None:
        return start, end
    oldest = (now - timedelta(days=retention_days)).date()
    first = max(start, oldest)
    return (first, end) if first <= end else None


class _ScanCoverage:
    """One gap scan's ``Coverage`` over ``ConnectionPulls``: one ``LakeIndex.read`` for all its streams."""

    def __init__(self, pulls: ConnectionPulls, lake: Path) -> None:
        self._pulls = pulls
        self._lake = lake
        self._index: LakeIndex | None = None

    def _read(self) -> LakeIndex:
        if self._index is None:
            self._index = LakeIndex.read(self._lake)
        return self._index

    def covered_days(self, source_id: str, stream: str) -> set[date]:
        return self._pulls.covered_days_from(source_id, stream, self._read)
