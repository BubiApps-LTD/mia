# SPDX-License-Identifier: AGPL-3.0-only

"""Connections page endpoints (P2.05, docs/panel/panel.md#connections). Every route needs a session.

- ``GET /api/connections``: every connection with the projects it is bound to, whether a credential is
  saved, whether writes are enabled (a separate write credential, D-13; ``write_credentials``), its token
  expiry, how many of its streams are on and its last successful pull (``last_sync_at``).
- ``GET /api/connections/{id}``: one connection with its bindings, the credential form's fields, its
  streams (on/off, declared and effective schedule and why it is that, P11.57; restatement window,
  history depth, backfill progress, last success) and its most recent errors.
- ``PUT /api/connections/{id}/credential``: replace the saved credential. The value goes into the vault
  and is never returned, listed or logged afterwards (U-08, S-01): the page only says that one is saved.
  The status becomes ``untested``, which also ends the hold of a rejected credential (J-09); the credential
  and that status commit in one transaction (P11.17-P11.18 review r2), so a failed write keeps both old.
- ``PATCH /api/connections/{id}``: the connection's "Sync every" (``sync_every`` like ``3h``, 1 to 24 hours;
  ``null`` restores the 3-hour default, ADR-0038) and its history import controls (P11.55):
  ``history_paused`` (its backfill chunks stay queued) and ``history_depth_days`` (1 to the connector's
  deepest declared history; ``null`` restores the declared depth). Lowering the depth drops the queued chunks
  older than it; raising it queues the missing days once (``mia.scheduler.history``).
- ``PATCH /api/connections/{id}/streams/{stream}``: switch a stream on or off, or give it its own interval
  (``every`` like ``12h``, never shorter than the feed's freshness floor; ``null`` follows "Sync every").
- ``POST /api/connections/{id}/sync``: "Sync now" (P13.18). Queues a manual-priority pull of every stream
  that is on in the scheduler's own queue (``state.sqlite``), which the in-process scheduler of this writer
  process dispatches first (T-01, U-06: no other process or service). A pull already queued or running is
  not queued twice. Refused without a saved credential, while the source rejects it (J-09: renew it
  first), for an expired credential and when every stream is off.

- ``DELETE /api/connections/{id}``: "Disconnect" (P13.19). MIA stops syncing the connection and deletes
  its saved credential and write credential; its queued pulls and schedule are dropped and the scheduler
  holds it (status ``disconnected``). Data already synced stays: raw data is never deleted by this (U-04;
  erasure keeps its own path), and the connection and its assignments stay so that data keeps its
  project (U-09). Saving a new credential reconnects it (status ``untested``).

Every summary carries ``sync`` (P13.18): the data state next to the credential state. Whether a sync is
queued or running, whether data reached agents (``has_data``: the published warehouse's ``meta.pulls``
holds one of the connection's own lake accounts, P11.50) or was pulled but is not published yet
(``awaiting_publish``, "Synced, not yet published"), how many of the streams that are on have finished a
pull, and the next scheduled run (``next_due``). It is queue state, not a metric (U-01). Every summary also
carries ``warehouse``, the warehouse publish state (P11.32, P11.50; ``mia.panel_api.publish``), so the
Connections and Data pages can say that new data has not been published.

The streams come from the connector's ``connector.yaml`` (``app.state.connector_specs`` when set, else
the shipped connectors that carry a ``spec``); a source whose connector has not shipped lists none.
"""

import json
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector
from mia.connectors.base.errors import hold_hint
from mia.connectors.base.jobs import AUTH_ERROR, DISCONNECTED
from mia.connectors.base.spec import AuthType, ConnectorSpec, StreamSpec
from mia.connectors.registry import CONNECTORS
from mia.panel_api.auth import require_session
from mia.panel_api.forms import CredentialField, credential_fields, validate_credential
from mia.panel_api.publish import Published, WarehousePublish, published_view, warehouse_publish
from mia.scheduler import JobQueue
from mia.scheduler.history import apply_history_depth, max_history_depth
from mia.scheduler.manual import (
    SyncRefused,
    needs_sign_in,
    request_pulls,
    unscheduled_streams,
    uses_service_account,
    waiting_part,
)
from mia.scheduler.model import DEFAULT_SYNC_EVERY
from mia.state import SqliteRecordStore
from mia.state.builtin import is_builtin
from mia.state.connections import (
    FAILING,
    ConnectionStreamStore,
    HistoryProgress,
    HistorySettings,
    IntervalReason,
    StreamHealth,
    StreamSetting,
    SyncActivity,
    credential_record_id,
    effective_plan,
    interval_reason,
    publication_moment,
    record_credential_fields,
    write_credential_record_id,
)
from mia.state.holds import StreamHold, StreamHoldStore
from mia.state.part_names import PartNameStore
from mia.state.projects import (
    Connection,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.vault import Secret, Vault

__all__ = [
    "CredentialField",
    "connection_detail",
    "connector_specs",
    "plan_first_sync",
    "router",
    "source_connectors",
    "state_engine",
    "vault_of",
]

_EVERY = re.compile(r"^([1-9][0-9]{0,4})(m|h|d)$")
_UNITS = {"m": 60, "h": 3600, "d": 86400}
_MAX_EVERY = timedelta(days=30)


# --- bodies ----------------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionProject(_Body):
    """A project that has at least one part of the connection bound to it."""

    project_id: str
    name: str
    parts: int


class HistoryCounts(_Body):
    """History-lane parts (backfill and gap fill, P11.37): queue counts only, never a metric (U-01)."""

    done: int = 0
    failed: int = 0
    pending: int = 0
    """Queued or running."""
    oldest_day: str | None = None
    """The oldest day a finished successful part reached (ISO date)."""
    finished_last_hour: int = 0
    """Parts that finished, done or failed, in the last hour."""


class HistoryLane(HistoryCounts):
    """The connection's history import: totals over the feeds, and each feed's own parts."""

    streams: dict[str, HistoryCounts] = Field(default_factory=dict)


class IncrementalLane(_Body):
    """The connection's scheduled and manual pulls only (P11.37): backfill never shows here."""

    activity: Literal["idle", "queued", "running"] = "idle"
    last_success_at: str | None = None
    """The newest successful scheduled or manual pull of a feed (ISO 8601 UTC)."""
    next_run_at: str | None = None
    """The earliest next scheduled pull of a feed (ISO 8601 UTC)."""


class SyncInfo(_Body):
    """The connection's data state (P13.18): separate from the credential state, never a metric (U-01)."""

    activity: Literal["idle", "queued", "running"]
    """A pull of the connection is running now, waits in the queue, or neither."""
    has_data: bool
    """The published warehouse holds a pull of one of the connection's own lake accounts (P11.50)."""
    feeds_total: int
    """Streams that are on."""
    feeds_done: int
    """Streams that are on and have finished at least one pull."""
    next_run_at: str | None
    """The earliest next scheduled pull of a stream that is on (ISO 8601 UTC); ``None`` if none is set."""
    covered_through: str | None
    """The newest day the published warehouse covers for the connection's source."""
    can_sync_now: bool
    """"Sync now" is offered: a credential is saved and accepted, not expired, and a stream is on."""
    feeds_failed: int = 0
    """Streams that are on whose health is ``failed`` or ``retrying`` (P11.37): their newest finished
    scheduled or manual pull failed. Backfill and gap-fill parts never count."""
    feeds_retrying: int = 0
    """Of ``feeds_failed``, the streams whose own pull is queued or running again (health ``retrying``,
    P11.54): the panel reads "Retrying" when every failed feed is."""
    feeds_attention: int = 0
    """Streams that are on whose health is ``needs_attention`` (a permanent error holds them, P11.39);
    the panel adds "N feeds need attention" to the badge (P11.54)."""
    incremental: IncrementalLane = Field(default_factory=IncrementalLane)
    """The incremental lane (P11.37)."""
    history: HistoryLane = Field(default_factory=HistoryLane)
    """The history lane (P11.37), over the feeds that are on."""
    awaiting_publish: bool = False
    """A pull finished, but none of its lake accounts is in the published warehouse yet (P11.50):
    "Synced, not yet published"."""
    waiting_for: Literal["binding"] | None = None
    """``binding``: the source pulls only bound parts and none of this connection is bound, so nothing is
    scheduled until one is (P11.51): "Waits for a property to be bound" with the Assign action."""
    waiting_part: str | None = None
    """What has to be bound while ``waiting_for`` is ``binding`` ("property", "project")."""
    not_scheduled: dict[str, str] = Field(default_factory=dict)
    """Streams that are on but cannot have data, with the reason (P11.52): "Not scheduled: <reason>".
    They are left out of ``feeds_total``, ``feeds_done``, ``feeds_failed`` and ``next_run_at``."""


class ConnectionSummary(_Body):
    """A connection without any credential (U-08): only whether one is saved."""

    connection_id: str
    source: str
    display_name: str
    level: Literal["account", "project"]
    owner_project_id: str | None
    status: str
    expires_at: str | None
    """When the credential or token stops working (ISO 8601 UTC), if the source has an expiry."""
    credential_set: bool
    demo: bool
    """A connection of the demo data set (P13.27, R-04): it has demo data in the lake and never syncs."""
    needs_sign_in: bool
    """A saved user-OAuth client (Google Ads) without its sign-in token: nothing syncs (P13.25)."""
    writes_available: bool
    """The source has write actions (an ad network): the connection page offers "Enable writes"."""
    writes_enabled: bool
    """A separate write credential is saved ("Enable writes" completed, D-13); never the credential."""
    projects: list[ConnectionProject]
    streams_on: int
    streams_total: int
    last_sync_at: str | None
    """The newest successful pull of any of its streams (ISO 8601 UTC); ``None`` before the first one."""
    sync_every: str = "3h"
    """How often its streams are pulled ("Sync every", ADR-0038); a feed's floor or override can differ."""
    history_paused: bool = False
    """The owner paused its history import (P11.55): its backfill chunks wait in the queue."""
    history_depth_days: int | None = None
    """How many days back its history import reaches; ``None``: each feed's declared depth (P11.55)."""
    history_depth_max: int = 0
    """The deepest history its connector declares (days): the most ``history_depth_days`` may be; 0 when no
    feed imports history by date."""
    sync: SyncInfo
    warehouse: WarehousePublish
    """The warehouse publish state (P11.32): the same for every connection of the data folder."""


class ConnectionBindingInfo(_Body):
    project_id: str
    project_name: str
    selector_type: str
    selector_value: str
    method: Literal["auto", "manual"]
    name: str | None = None
    """The name the source reported for the part at its last discovery (P13.31, R-27); untrusted (S-08)."""


class BackfillInfo(_Body):
    total: int
    done: int
    failed: int
    pending: int


class StreamInfo(_Body):
    name: str
    enabled: bool
    every: str
    """The effective schedule (``30m``, ``6h``, ``1d``…): the override or "Sync every", never shorter than
    the feed's freshness floor (ADR-0038)."""
    effective_every: str
    """The interval the scheduler plans for this feed (P11.57); the same value as ``every``."""
    interval_reason: IntervalReason
    """Why (P11.57): ``sync_every`` (the connection's "Sync every"), ``freshness_floor`` (the feed is
    never pulled more often than ``min_every``), ``override`` (set for this feed) or ``publication`` (the
    source publishes it once a day: pulled once a day after ``publication_time``)."""
    min_every: str
    """The feed's freshness floor: the shortest schedule it takes (ADR-0038)."""
    publication_time: str | None = None
    """A daily-published feed's local pull moment (``HH:MM``, publication time + grace); ``None`` intraday."""
    publication_tz: str | None = None
    """The IANA time zone of ``publication_time``."""
    declared_every: str
    overridden: bool
    restatement_days: int
    backfill_depth_days: int
    retention_window_days: int | None
    last_success_at: str | None
    backfill: BackfillInfo
    activity: Literal["idle", "queued", "running"]
    """A pull of this feed runs now, waits in the queue, or neither (P13.25: rows agree with the header)."""
    health: StreamHealth = "never_synced"
    """The feed's health from its newest scheduled or manual pull only (P11.37)."""
    not_scheduled: str | None = None
    """Why this feed is never scheduled: it cannot have data for this connection (P11.52), shown as
    "Not scheduled: <reason>"; ``None`` when it is scheduled."""
    error_kind: str | None = None
    """While a permanent error holds the feed (health ``needs_attention``, P11.39): its kind
    (``permission``, ``config_unbound``, ``egress``, ``request_rejected``, ``unknown_stream``)."""
    reason: str | None = None
    """The held feed's error as the scheduler stored it (redacted, S-01; untrusted source text, S-08)."""
    hint: str | None = None
    """How to fix the held feed; Test or Sync now also releases the hold."""


class ErrorInfo(_Body):
    stream: str
    kind: str
    window_start: str | None
    window_end: str | None
    failed_at: str | None
    error: str
    """The job's error as the scheduler stored it (redacted, S-01)."""
    error_kind: str | None
    """The kind of a permanent error (``auth``, ``permission``...; P11.39); ``None`` for other failures."""
    resolved_at: str | None
    """When a later successful job of the same stream (whose window covers this one for history parts), or
    for a credential error any later good job or a passed connection test, resolved it (P15.05); ``None``
    while the error is open. Open errors are listed first."""


class ConnectionDetail(_Body):
    connection: ConnectionSummary
    connector_available: bool
    """False while the source's connector has not shipped: no streams and no credential form yet."""
    credential_fields: list[CredentialField]
    user_oauth: bool
    """True when the source signs in with the user's own OAuth client: the refresh token comes from the
    panel's sign-in (``/oauth/start``), not from the form."""
    bindings: list[ConnectionBindingInfo]
    streams: list[StreamInfo]
    errors: list[ErrorInfo]


class CredentialReplace(_Body):
    values: dict[str, str] = Field(max_length=50)
    """The credential's fields by name; replaces the whole saved credential."""


class ConnectionUpdate(_Body):
    """Only the fields sent change; ``sync_every: null`` restores the 3-hour default (ADR-0038) and
    ``history_depth_days: null`` the declared history depth (P11.55)."""

    sync_every: str | None = Field(default=None, max_length=8)
    history_paused: bool | None = None
    history_depth_days: int | None = None


class StreamUpdate(_Body):
    """Only the fields sent change; ``every: null`` makes the feed follow "Sync every" again."""

    enabled: bool | None = None
    every: str | None = Field(default=None, max_length=8)


# --- helpers ---------------------------------------------------------------------------------------------


def state_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def panel_now(request: Request) -> datetime:
    """The panel's clock: ``app.state.clock`` when set (tests), else the current UTC time."""
    clock = getattr(request.app.state, "clock", None)
    return clock() if callable(clock) else datetime.now(UTC)


def vault_of(request: Request) -> Vault:
    loaded = getattr(request.app.state, "master_key", None)
    if loaded is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return Vault(loaded.key, SqliteRecordStore(state_engine(request)))


def connector_specs(request: Request) -> Mapping[str, ConnectorSpec]:
    """The declared connectors: ``app.state.connector_specs``, else the specs of ``source_connectors``."""
    configured = getattr(request.app.state, "connector_specs", None)
    if configured is not None:
        return dict(configured)
    return {connector_id: c.spec for connector_id, c in source_connectors(request).items()}


def source_connectors(request: Request) -> Mapping[str, CardConnector]:
    """The connectors the source cards offer: ``app.state.source_connectors`` (tests), else shipped ones."""
    configured = getattr(request.app.state, "source_connectors", None)
    if configured is not None:
        return dict(configured)
    found: dict[str, CardConnector] = {}
    for factory in CONNECTORS:
        connector = factory()
        if isinstance(connector, CardConnector) and isinstance(connector.spec, ConnectorSpec):
            found[connector.spec.id] = connector
    return found


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment is not None else None


def _every_text(every: timedelta) -> str:
    seconds = int(every.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _parse_every(text: str) -> timedelta:
    match = _EVERY.fullmatch(text.strip())
    if match is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "the schedule must look like 30m, 6h or 1d"
        )
    every = timedelta(seconds=int(match.group(1)) * _UNITS[match.group(2)])
    if every > _MAX_EVERY:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the schedule can be at most 30d")
    return every


def _own_covered(pulled_through: date | None, published: str | None) -> str | None:
    """The newest day this connection itself pulled that the published warehouse also covers.

    The warehouse day is per source (``meta.pulls`` has no connection), so alone it would lend one
    connection's day to another of the same source, even another project's (U-09). The connection's own
    pulled window says the day is its own; the warehouse day (the newest day of data written, never a
    requested window end, P14.15) says it is published. A cursor pull without
    a window claims no day.
    """
    if pulled_through is None or published is None:
        return None
    return min(pulled_through.isoformat(), published)


def is_demo(status: str, credential_set: bool) -> bool:
    """A connection the demo data set registered (``mia demo`` or the wizard's demo choice, P13.27).

    The panel and the GitHub flow create a connection only together with its credential (``untested``
    or, for GitHub, ``active`` after its test); Disconnect sets ``disconnected``. So an ``active``
    connection without a saved credential is one the demo registered: its data sits in the lake and the
    scheduler never pulls it.
    """
    return status == "active" and not credential_set


def bound_selectors(
    request: Request, connectors: Mapping[str, CardConnector] | None = None
) -> dict[str, str]:
    """The ``selector_type`` a connector's pulls read, by connector id (``bound_selector``, P11.14)."""
    found: dict[str, str] = {}
    shipped = connectors if connectors is not None else source_connectors(request)
    for connector_id, connector in shipped.items():
        selector = getattr(connector, "bound_selector", None)
        if isinstance(selector, str):
            found[connector_id] = selector
    return found


def _sync(
    c: Connection,
    *,
    credential_set: bool,
    signed_out: bool,
    enabled: list[str],
    activity: SyncActivity,
    covered: str | None,
    published: bool,
    now: datetime,
    unbound: str | None = None,
    unscheduled: Mapping[str, str] | None = None,
) -> SyncInfo:
    skipped = {s: r for s, r in (unscheduled or {}).items() if s in enabled}
    enabled = [s for s in enabled if s not in skipped]  # P11.52: a stream that cannot have data is no feed
    due = [t for stream, t in (activity.next_due or {}).items() if stream in enabled]
    if unbound is not None:
        due = []  # nothing is scheduled until a part is bound (P11.51); a stale schedule row is not a plan
    expired = c.expires_at is not None and c.expires_at <= now
    lane = [activity.incremental[s] for s in enabled if s in activity.incremental]
    successes = [t for s, t in activity.last_pull_success.items() if s in enabled]
    parts = {s: _history(p) for s, p in activity.history.items() if s in enabled}
    oldest = [p.oldest_day for p in parts.values() if p.oldest_day is not None]
    return SyncInfo(
        activity="running" if activity.running else "queued" if activity.queued else "idle",
        has_data=published,
        awaiting_publish=bool(activity.done_streams) and not published,
        feeds_total=len(enabled),
        feeds_done=sum(1 for s in enabled if s in activity.done_streams),
        next_run_at=_iso(min(due)) if due else None,
        covered_through=_own_covered(activity.pulled_through, covered),
        can_sync_now=(
            credential_set
            and not signed_out
            and c.status != AUTH_ERROR
            and not expired
            and bool(enabled)
            and unbound is None
        ),
        feeds_failed=sum(1 for s in enabled if activity.health.get(s) in FAILING),
        feeds_retrying=sum(1 for s in enabled if activity.health.get(s) == "retrying"),
        feeds_attention=sum(1 for s in enabled if activity.health.get(s) == "needs_attention"),
        incremental=IncrementalLane(
            activity="running" if "running" in lane else "queued" if lane else "idle",
            last_success_at=_iso(max(successes)) if successes else None,
            next_run_at=_iso(min(due)) if due else None,
        ),
        history=HistoryLane(
            done=sum(p.done for p in parts.values()),
            failed=sum(p.failed for p in parts.values()),
            pending=sum(p.pending for p in parts.values()),
            oldest_day=min(oldest) if oldest else None,
            finished_last_hour=sum(p.finished_last_hour for p in parts.values()),
            streams=parts,
        ),
        waiting_for="binding" if unbound is not None and credential_set else None,
        waiting_part=unbound if credential_set else None,
        not_scheduled=skipped,
    )


def _history(p: HistoryProgress) -> HistoryCounts:
    return HistoryCounts(
        done=p.done,
        failed=p.failed,
        pending=p.pending,
        oldest_day=p.oldest_day.isoformat() if p.oldest_day is not None else None,
        finished_last_hour=p.finished_last_hour,
    )


def plan_first_sync(
    engine: Engine, connection_id: str, spec: ConnectorSpec, now: datetime, connector: object | None = None
) -> int:
    """Plan the first sync of a newly verified connection (P13.31, R-06, V-01): every stream that is on and
    has no scheduled run yet gets ``next_due`` = now, so every screen can say when the first sync starts
    ("Starts in a moment") instead of "No first sync is planned yet". A stream that already has a run
    planned keeps it (a repeated test never moves the schedule). Queue state only (U-01); the in-process
    scheduler queues the pulls on its next tick. The test route calls this only when the app's scheduler
    pulls connectors (``app.state.pulls_connectors``, P11.13), so no screen promises a sync that never
    starts. A stream ``connector`` does not schedule (``plannable``, P11.52) is not planned. Returns how many
    streams were planned.
    """
    settings = ConnectionStreamStore(engine).settings(connection_id)
    skipped = unscheduled_streams(engine, connector, spec, connection_id)
    queue = JobQueue(engine)
    planned = 0
    for s in spec.streams:
        if not settings.get(s.name, StreamSetting()).enabled or s.name in skipped:
            continue
        if queue.next_due(connection_id, s.name) is None:
            queue.set_next_due(connection_id, s.name, now)
            planned += 1
    return planned


def _connection(snapshot: ProjectSnapshot, connection_id: str) -> Connection:
    found = next((c for c in snapshot.connections if c.connection_id == connection_id), None)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} does not exist")
    return found


def _summary(
    c: Connection,
    snapshot: ProjectSnapshot,
    vault: Vault,
    spec: ConnectorSpec | None,
    settings: Mapping[str, StreamSetting],
    last_sync: datetime | None,
    activity: SyncActivity,
    published: Published,
    accounts: frozenset[tuple[str, str]],
    warehouse: WarehousePublish,
    selector: str | None = None,
    unscheduled: Mapping[str, str] | None = None,
    sync_every: timedelta = DEFAULT_SYNC_EVERY,
    history: HistorySettings = HistorySettings(),  # noqa: B008 - a frozen dataclass
) -> ConnectionSummary:
    parts: dict[str, int] = {}
    for b in snapshot.bindings:
        if b.connection_id == c.connection_id:
            parts[b.project_id] = parts.get(b.project_id, 0) + 1
    names = {p.project_id: p.name for p in snapshot.projects}
    streams = spec.streams if spec is not None else ()
    enabled = [s.name for s in streams if settings.get(s.name, StreamSetting()).enabled]
    credential_set = vault.exists(credential_record_id(c.connection_id))
    signed_out = credential_set and needs_sign_in(vault, spec, c.connection_id)
    return ConnectionSummary(
        connection_id=c.connection_id,
        source=c.source,
        display_name=c.display_name,
        level=c.level,  # type: ignore[arg-type]  # the store admits only LEVELS
        owner_project_id=c.owner_project_id,
        status=c.status,
        expires_at=_iso(c.expires_at),
        credential_set=credential_set,
        demo=is_demo(c.status, credential_set),
        needs_sign_in=signed_out,
        writes_available=c.source in PLATFORMS,
        writes_enabled=c.source in PLATFORMS and vault.exists(write_credential_record_id(c.connection_id)),
        projects=[
            ConnectionProject(project_id=pid, name=names.get(pid, pid), parts=count)
            for pid, count in sorted(parts.items())
        ],
        streams_on=len(enabled),
        streams_total=len(streams),
        last_sync_at=_iso(last_sync),
        sync_every=_every_text(sync_every),
        history_paused=history.paused,
        history_depth_days=history.depth_days,
        history_depth_max=max_history_depth(spec) if spec is not None else 0,
        sync=_sync(
            c,
            credential_set=credential_set,
            signed_out=signed_out,
            enabled=enabled,
            activity=activity,
            covered=published.covered.get(c.source),
            published=not accounts.isdisjoint(published.accounts),
            now=datetime.now(UTC),
            unbound=waiting_part(snapshot, c, selector),
            unscheduled=unscheduled,
        ),
        warehouse=warehouse,
    )


def _stream(
    s: StreamSpec,
    setting: StreamSetting,
    last: datetime | None,
    backfill: BackfillInfo,
    activity: Literal["idle", "queued", "running"] = "idle",
    not_scheduled: str | None = None,
    health: StreamHealth = "never_synced",
    hold: StreamHold | None = None,
    source: str = "",
    connection_id: str = "",
    sync_every: timedelta = DEFAULT_SYNC_EVERY,
) -> StreamInfo:
    plan = s.plan(connection_id)
    effective = _every_text(effective_plan(plan, sync_every, setting.every).every)
    moment = publication_moment(plan)
    return StreamInfo(
        name=s.name,
        enabled=setting.enabled,
        every=effective,
        effective_every=effective,
        interval_reason=interval_reason(plan, sync_every, setting.every),
        min_every=_every_text(plan.freshness_floor()),
        publication_time=moment[0] if moment is not None else None,
        publication_tz=moment[1] if moment is not None else None,
        declared_every=_every_text(s.schedule.every),
        overridden=setting.every is not None,
        restatement_days=s.restatement_days,
        backfill_depth_days=s.backfill_depth_days,
        retention_window_days=s.retention_window_days,
        last_success_at=_iso(last),
        backfill=backfill,
        activity=activity,
        health=health,
        not_scheduled=not_scheduled,
        error_kind=hold.kind if hold is not None else None,
        reason=hold.reason if hold is not None else None,
        hint=hold_hint(hold.kind, source) if hold is not None else None,
    )


def connection_detail(request: Request, connection_id: str) -> ConnectionDetail:
    engine = state_engine(request)
    snapshot = ProjectStore(engine).snapshot()
    c = _connection(snapshot, connection_id)
    spec = connector_specs(request).get(c.source)
    streams_store = ConnectionStreamStore(engine, clock=lambda: panel_now(request))
    settings = streams_store.settings(connection_id)
    activity = streams_store.activity(connection_id)
    sync_activity = streams_store.sync_activity().get(connection_id, SyncActivity())
    names = {p.project_id: p.name for p in snapshot.projects}
    part_names = PartNameStore(engine).all()
    published = published_view(request)
    shipped = source_connectors(request)
    unscheduled = unscheduled_streams(engine, shipped.get(c.source), spec, connection_id)
    holds = StreamHoldStore(engine).holds(connection_id)
    sync_every = streams_store.sync_every(connection_id)
    streams = []
    for s in spec.streams if spec is not None else ():
        progress = activity.backfill.get(s.name)
        backfill = BackfillInfo(
            total=progress.total if progress else 0,
            done=progress.done if progress else 0,
            failed=progress.failed if progress else 0,
            pending=progress.pending if progress else 0,
        )
        streams.append(
            _stream(
                s,
                settings.get(s.name, StreamSetting()),
                activity.last_success.get(s.name),
                backfill,
                sync_activity.streams.get(s.name, "idle"),
                unscheduled.get(s.name),
                sync_activity.health.get(s.name, "never_synced"),
                holds.get((connection_id, s.name)),
                spec.display_name if spec is not None else c.source,
                connection_id,
                sync_every,
            )
        )
    return ConnectionDetail(
        connection=_summary(
            c,
            snapshot,
            vault_of(request),
            spec,
            settings,
            max(activity.last_success.values(), default=None),
            sync_activity,
            published,
            streams_store.lake_accounts().get(connection_id, frozenset()),
            warehouse_publish(engine, published),
            bound_selectors(request, shipped).get(c.source),
            unscheduled,
            sync_every,
            streams_store.history(connection_id),
        ),
        connector_available=spec is not None,
        user_oauth=(
            spec is not None
            and spec.auth.type is AuthType.OAUTH2_USER
            and not uses_service_account(vault_of(request), connection_id)
        ),
        credential_fields=credential_fields(spec),
        bindings=[
            ConnectionBindingInfo(
                project_id=b.project_id,
                project_name=names.get(b.project_id, b.project_id),
                selector_type=b.selector_type,
                selector_value=b.selector_value,
                method=b.method,  # type: ignore[arg-type]  # the store admits only METHODS
                name=(
                    named.name
                    if (named := part_names.get((connection_id, b.selector_type, b.selector_value)))
                    else None
                ),
            )
            for b in snapshot.bindings
            if b.connection_id == connection_id
        ],
        streams=streams,
        errors=[
            ErrorInfo(
                stream=e.stream,
                kind=e.kind,
                window_start=e.window_start,
                window_end=e.window_end,
                failed_at=_iso(e.failed_at),
                error=e.error,
                error_kind=e.error_kind,
                resolved_at=_iso(e.resolved_at),
            )
            for e in activity.errors
        ],
    )


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/connections", tags=["connections"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]


@router.get("", operation_id="listConnections")
async def list_connections(request: Request) -> list[ConnectionSummary]:
    """Every connection, account-level ones first, then by name; never a credential (U-08)."""
    engine = state_engine(request)
    snapshot = ProjectStore(engine).snapshot()
    vault = vault_of(request)
    specs = connector_specs(request)
    streams = ConnectionStreamStore(engine)
    last = streams.last_syncs()
    activity = streams.sync_activity()
    accounts = streams.lake_accounts()
    published = published_view(request)
    warehouse = warehouse_publish(engine, published)
    shipped = source_connectors(request)
    selectors = bound_selectors(request, shipped)
    ordered = sorted(
        snapshot.connections, key=lambda c: (c.level != "account", c.display_name.lower(), c.connection_id)
    )
    return [
        _summary(
            c,
            snapshot,
            vault,
            specs.get(c.source),
            streams.settings(c.connection_id),
            last.get(c.connection_id),
            activity.get(c.connection_id, SyncActivity()),
            published,
            accounts.get(c.connection_id, frozenset()),
            warehouse,
            selectors.get(c.source),
            unscheduled_streams(engine, shipped.get(c.source), specs.get(c.source), c.connection_id),
            streams.sync_every(c.connection_id),
            streams.history(c.connection_id),
        )
        for c in ordered
    ]


@router.get("/{connection_id}", operation_id="getConnection")
async def get_connection(connection_id: ConnectionId, request: Request) -> ConnectionDetail:
    """The connection's bindings, credential form, streams and recent errors."""
    return connection_detail(request, connection_id)


@router.put("/{connection_id}/credential", operation_id="replaceConnectionCredential")
async def replace_credential(
    connection_id: ConnectionId, body: CredentialReplace, request: Request
) -> ConnectionDetail:
    """Replace the saved credential; the new value is sealed in the vault and never shown again (U-08)."""
    # The new credential is not proven yet, so the status becomes ``untested``: a connection held by a
    # rejected credential (``auth_error``, J-09) is pulled again, and its connection test sets ``active``.
    store = ProjectStore(state_engine(request))
    snapshot = store.snapshot()
    c = _connection(snapshot, connection_id)
    spec = connector_specs(request).get(c.source)
    if spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {c.source} has not shipped yet; no credential form"
        )
    values = validate_credential(spec, body.values)
    credential = vault_of(request).sealed(
        credential_record_id(connection_id), Secret(json.dumps(values, sort_keys=True))
    )
    try:
        # one transaction (review r2): never a saved credential behind a failed status write
        store.set_connection_status(connection_id, "untested", credential=credential)
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    record_credential_fields(state_engine(request), connection_id, values)  # names only (P11.52, U-08)
    return connection_detail(request, connection_id)


@router.patch("/{connection_id}", operation_id="updateConnection")
async def update_connection(
    connection_id: ConnectionId, body: ConnectionUpdate, request: Request
) -> ConnectionDetail:
    """Change the connection's "Sync every" (1 to 24 hours; ``null`` restores the 3-hour default) and its
    history import: pause or resume it, or set how many days back it reaches (P11.55).

    Every field sent is validated before any is saved, and all are saved in one transaction (P11.63): a
    422 leaves the connection, and its queued history chunks, as they were. A changed depth then drops or
    queues backfill chunks.
    """
    engine = state_engine(request)
    c = _connection(ProjectStore(engine).snapshot(), connection_id)
    fields = body.model_fields_set
    spec = connector_specs(request).get(c.source)
    depth_sent = "history_depth_days" in fields
    if depth_sent and spec is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"the connector for {c.source} has not shipped yet; no history to limit"
        )
    every_sent = "sync_every" in fields
    every = _parse_every(body.sync_every) if every_sent and body.sync_every is not None else None
    store = ConnectionStreamStore(engine)
    before = store.history(connection_id)
    try:
        after = store.update_settings(
            connection_id,
            max_depth_days=max_history_depth(spec) if spec is not None else 0,
            sync_every=every,
            sync_every_sent=every_sent,
            paused=body.history_paused if "history_paused" in fields else None,
            depth_days=body.history_depth_days if depth_sent else None,
            reset_depth=depth_sent and body.history_depth_days is None,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if spec is not None and after.depth_days != before.depth_days:
        apply_history_depth(engine, connection_id, spec, before, after, datetime.now(UTC))
    return connection_detail(request, connection_id)


@router.patch("/{connection_id}/streams/{stream}", operation_id="updateConnectionStream")
async def update_stream(
    connection_id: ConnectionId,
    stream: Annotated[str, Path(min_length=1, max_length=64)],
    body: StreamUpdate,
    request: Request,
) -> ConnectionDetail:
    """Switch a stream on or off, or change its schedule (never shorter than its freshness floor)."""
    engine = state_engine(request)
    c = _connection(ProjectStore(engine).snapshot(), connection_id)
    spec = connector_specs(request).get(c.source)
    declared = next((s for s in spec.streams if s.name == stream), None) if spec is not None else None
    if declared is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} has no stream {stream}")
    sent = body.model_fields_set
    if "enabled" in sent and body.enabled is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "enabled must be true or false")
    reset = "every" in sent and body.every is None
    every = _parse_every(body.every) if body.every is not None else None
    try:
        ConnectionStreamStore(engine).set_stream(
            connection_id,
            stream,
            min_every=declared.plan(connection_id).freshness_floor(),
            enabled=body.enabled,
            every=every,
            reset_every=reset,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return connection_detail(request, connection_id)


@router.post("/{connection_id}/sync", operation_id="syncConnectionNow")
async def sync_now(connection_id: ConnectionId, request: Request) -> ConnectionDetail:
    """ "Sync now": queue a manual-priority pull of every stream that is on (P13.18, P11.44).

    The pulls go into the scheduler's queue in ``state.sqlite``; the in-process scheduler of this writer
    process runs them before scheduled work (T-01, U-06), and the warehouse publisher publishes them as soon
    as they end (P11.33). Nothing is written to the source. A pull of a stream that is already running is
    not queued again; one already queued is promoted to manual priority and may start now, unless it waits
    for the source's rate limit (``mia.scheduler.manual``, shared with MCP). A connection whose source pulls
    only bound parts (a GA4 property, a RevenueCat project) and has none bound is refused with 409: every
    pull would stop (P11.51).
    """
    engine = state_engine(request)
    _connection(ProjectStore(engine).snapshot(), connection_id)
    try:
        request_pulls(
            engine,
            vault_of(request),
            connector_specs(request),
            connection_id,
            None,
            datetime.now(UTC),
            connectors=source_connectors(request),
            requested_by="panel",
        )
    except SyncRefused as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    publisher = getattr(request.app.state, "publisher", None)
    if publisher is not None:
        publisher.request()  # P11.33: published as soon as these pulls end, not at the publish cap
    return connection_detail(request, connection_id)


@router.post("/{connection_id}/streams/{stream}/retry-history", operation_id="retryConnectionStreamHistory")
async def retry_history(
    connection_id: ConnectionId,
    stream: Annotated[str, Path(min_length=1, max_length=64)],
    request: Request,
) -> ConnectionDetail:
    """ "Retry failed parts" (P11.44): queue the feed's failed history-import parts again.

    Exactly the failed backfill and gap-fill windows of the feed go back to the queue, each as it was
    (same window and priority, attempts start over); a window already queued or running again is left as
    it is. Pulls are idempotent (T-02). Refused with 409 when the feed has no failed part.
    """
    engine = state_engine(request)
    c = _connection(ProjectStore(engine).snapshot(), connection_id)
    spec = connector_specs(request).get(c.source)
    if spec is None or all(s.name != stream for s in spec.streams):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} has no stream {stream}")
    if not JobQueue(engine).retry_failed_history(connection_id, stream, datetime.now(UTC)):
        raise HTTPException(status.HTTP_409_CONFLICT, "this data feed has no failed history part to retry")
    return connection_detail(request, connection_id)


@router.delete("/{connection_id}", operation_id="disconnectConnection")
async def disconnect(connection_id: ConnectionId, request: Request) -> ConnectionDetail:
    """ "Disconnect": stop syncing and delete the saved credentials; synced data stays (P13.19, U-04).

    The read and write credentials leave the vault (never shown, U-08), queued pulls and the stream
    schedule are dropped and the status ``disconnected`` holds the connection in the scheduler. The
    connection, its assignments and every raw file and job record stay. Repeating it changes nothing. A
    built-in connection (ECB rates, P14.06) is always on and cannot be disconnected (409).
    """
    engine = state_engine(request)
    store = ProjectStore(engine)
    _connection(store.snapshot(), connection_id)
    if is_builtin(connection_id):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a built-in source is always on; it cannot be disconnected"
        )
    vault = vault_of(request)
    vault.delete(credential_record_id(connection_id))
    vault.delete(write_credential_record_id(connection_id))
    if store.connection_status(connection_id) != DISCONNECTED:
        store.set_connection_status(connection_id, DISCONNECTED)
    JobQueue(engine).stop_source(connection_id)
    return connection_detail(request, connection_id)
