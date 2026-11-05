# SPDX-License-Identifier: AGPL-3.0-only

"""Connector pulls in the app's in-process scheduler (P11.13, ADR-0004, T-01, U-06).

The app is the writer process: its scheduler runs the saved connections' pulls next to the repo syncs.

- **Plans.** Every tick the scheduler asks ``plans()``: each ``active`` connection with a saved credential
  whose connector this build ships gets its declared streams as ``StreamPlan``s, with the panel's stream
  settings applied (``ConnectionStreamStore.plans``: switched-off streams dropped, overrides kept). A
  connection added, verified, switched off or disconnected since the last tick is planned accordingly; a
  rejected or disconnected one is held by ``credential_hold`` (J-09). Connections the demo registered have
  no credential and are never pulled.
- **Handler.** One handler per job kind (``pull``, ``backfill``, ``gap_fill``), wrapped in
  ``credential_guard`` so a rejected credential sets ``auth_error`` and holds the connection. A job names
  the connection (``Job.source_id``); the handler decrypts its credential here, in the writer (never shown,
  U-08), builds the connector with it, writes the stream's pull to the lake through the connector's
  ``pull_stream_to_lake`` and then triggers the warehouse run, so the new data is published.
- **Window.** A dated job (backfill chunk, gap fill) pulls its window. A scheduled or "Sync now" pull
  re-reads from the newest day this connection itself pulled (restatement window, ``pull_window``); a
  stream it never pulled starts at the newest published day (history comes from backfill). A
  ``full_snapshot`` stream is a snapshot taken now: its window is today.

A connector without ``pull_stream_to_lake`` cannot be pulled by this version: its job stops at once with a
message the panel shows ("Sync failed"), instead of waiting in the queue for a pull that never starts.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

import anyio.to_thread
from sqlalchemy import Engine

from mia.connectors.base.http import Transport, make_client
from mia.connectors.base.jobs import credential_guard, credential_hold
from mia.connectors.base.spec import ConnectorSpec, Cursor, StreamSpec
from mia.connectors.base.windows import pull_window
from mia.lake.writer import LakeWriter
from mia.scheduler.model import Clock, Job, JobKind, StreamPlan, utc_now
from mia.scheduler.runner import Handler, StopJob
from mia.state.connections import ConnectionStreamStore, credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore

__all__ = ["PULL_KINDS", "ConnectionPulls", "shipped_connectors"]

log = logging.getLogger(__name__)

PULL_KINDS: Final = (JobKind.PULL, JobKind.BACKFILL, JobKind.GAP_FILL)
"""The job kinds that write a connection's data to the lake."""
PLANNED_STATUS: Final = "active"
"""Only a connection whose credential passed its test is pulled on schedule (P13.31); "Sync now" may queue
an untested one, and its pull then tests the credential the same way."""


Connectors = Callable[[], Mapping[str, Any]]
"""The connector instances of this build by connector id; a pull builds a new one with the credential."""
Credential = Callable[[str], Mapping[str, str]]
Refresh = Callable[[Engine], object]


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


class ConnectionPulls:
    def __init__(
        self,
        engine: Engine,
        lake: Path,
        credential: Credential,
        connectors: Connectors,
        refresh: Refresh,
        *,
        transport: Transport | None = None,
        clock: Clock = utc_now,
    ) -> None:
        """``credential`` decrypts a connection's credential (``LookupError`` when none is saved);
        ``refresh`` rebuilds and publishes the warehouse (runs in a worker thread); ``transport`` replaces
        the network in tests."""
        self._engine = engine
        self._lake = lake
        self._credential = credential
        self._connectors = connectors
        self._refresh = refresh
        self._transport = transport
        self._clock = clock
        self._projects = ProjectStore(engine)
        self._streams = ConnectionStreamStore(engine)

    # --- planning ---------------------------------------------------------------------------------------

    def plans(self) -> list[StreamPlan]:
        """The scheduler's stream plans of every pullable connection, asked once per tick."""
        shipped = self._connectors()
        records = SqliteRecordStore(self._engine)
        out: list[StreamPlan] = []
        for c in self._projects.snapshot().connections:
            connector = shipped.get(c.source)
            if connector is None or c.status != PLANNED_STATUS:
                continue
            if records.load(credential_record_id(c.connection_id)) is None:
                continue  # the demo's connections: their data is in the lake, nothing to pull
            spec: ConnectorSpec = connector.spec
            out += self._streams.plans(c.connection_id, [s.plan(c.connection_id) for s in spec.streams])
        return out

    def held(self) -> Callable[[str], bool]:
        """The scheduler's ``held`` predicate: rejected or disconnected connections wait (J-09)."""
        return credential_hold(self._projects)

    def handlers(self) -> dict[JobKind, Handler]:
        guarded = credential_guard(self.handle, self._projects)
        return dict.fromkeys(PULL_KINDS, guarded)

    # --- running ----------------------------------------------------------------------------------------

    async def handle(self, job: Job) -> None:
        """Pull one stream of one connection into the lake, then publish the warehouse."""
        connection = next(
            (c for c in self._projects.snapshot().connections if c.connection_id == job.source_id), None
        )
        if connection is None:
            raise StopJob(f"connection {job.source_id} does not exist any more")
        shipped = self._connectors().get(connection.source)
        if shipped is None:
            raise StopJob(f"this version of MIA has no {connection.source} connector")
        spec: ConnectorSpec = shipped.spec
        try:
            declared = spec.stream(job.stream)
        except KeyError:
            raise StopJob(f"{spec.display_name} has no data feed {job.stream!r} in this version") from None
        if getattr(shipped, "pull_stream_to_lake", None) is None:
            raise StopJob(f"MIA can't pull {spec.display_name} data on a schedule in this version yet")
        try:
            values = await anyio.to_thread.run_sync(self._credential, job.source_id)
        except LookupError:
            raise StopJob("no credential is saved for this connection") from None
        start, end = self._window(job, declared)
        connector = type(shipped)(dict(values))
        client = make_client(spec.egress_domains, self._transport, rate_limit=spec.rate_limit)
        pull: Callable[..., Awaitable[object]] = connector.pull_stream_to_lake
        await pull(client, LakeWriter(self._lake), job.stream, start, end)
        try:
            await anyio.to_thread.run_sync(self._refresh, self._engine)
        except Exception:
            # the pull is in the lake (write-once, V-01); the next pull's warehouse run publishes it
            log.exception("publishing the warehouse after the %s pull failed", job.stream)

    def _window(self, job: Job, declared: StreamSpec) -> tuple[date, date]:
        if job.window_start is not None and job.window_end is not None:
            return job.window_start, job.window_end
        today = self._clock().date()
        if declared.cursor is Cursor.FULL_SNAPSHOT:
            return today, today  # a snapshot is taken now; its day is today's
        lag = declared.schedule.publication_lag_days
        last = self._streams.last_pulled_day(job.source_id, job.stream, publication_lag_days=lag)
        window = pull_window(
            last,
            restatement_days=declared.restatement_days,
            backfill_depth_days=declared.backfill_depth_days,
            today=today,
            publication_lag_days=lag,
        )
        # a history shorter than the publication lag leaves no day to re-read: pull the newest published one
        newest = today - timedelta(days=lag)
        return window if window is not None else (newest, newest)
