# SPDX-License-Identifier: AGPL-3.0-only

"""The connection views of the Connections page, shared by the panel and MCP (P17.03, R-MCP, ADR-0046).

``connection_summaries`` is the body of ``GET /api/connections`` (``listConnections``) and of the MCP tool
``connections_list``; ``connection_detail`` is the body of ``GET /api/connections/{id}`` (``getConnection``)
and of ``connection_get``. They take a ``ConnectionView`` (engine, vault, connector specs and card
connectors, the published warehouse view and the clock) instead of a request, so the two cannot drift. The
module doc of ``mia.panel_api.connections`` explains every field; nothing here holds a credential value, only
whether one is saved and the credential form's field names (U-08). No number here is computed from data
(U-01): queue state and declared settings only.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector
from mia.connectors.base.errors import hold_hint
from mia.connectors.base.jobs import AUTH_ERROR
from mia.connectors.base.spec import AuthType, ConnectorSpec, StreamSpec
from mia.manage.credentials import CredentialField, credential_fields
from mia.manage.guardrails import connectable
from mia.manage.publish import Published, WarehousePublish, warehouse_publish
from mia.scheduler.history import max_history_depth
from mia.scheduler.manual import needs_sign_in, unscheduled_streams, uses_service_account, waiting_part
from mia.scheduler.model import DEFAULT_SYNC_EVERY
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
    writes_enabled,
)
from mia.state.demo import demo_connections
from mia.state.holds import StreamHold, StreamHoldStore
from mia.state.part_names import PartNameStore
from mia.state.projects import REPO_SOURCE, Connection, ProjectSnapshot, ProjectStore
from mia.vault import REDACTED, REDACTOR, Vault

__all__ = [
    "BackfillInfo",
    "ConnectionBindingInfo",
    "ConnectionDetail",
    "ConnectionNotFoundError",
    "ConnectionProject",
    "ConnectionSummary",
    "ConnectionView",
    "ErrorInfo",
    "HistoryCounts",
    "HistoryLane",
    "IncrementalLane",
    "RunInfo",
    "StreamInfo",
    "SyncInfo",
    "bound_selectors",
    "connection_detail",
    "connection_summaries",
    "every_text",
    "find_connection",
    "is_demo",
]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ConnectionNotFoundError(LookupError):
    """No connection has that ID."""


@dataclass(frozen=True)
class ConnectionView:
    """What the connection views read: the panel builds it from its request, MCP from the app's state."""

    engine: Engine
    vault: Vault
    specs: Mapping[str, ConnectorSpec]
    """The declared connectors (``connector.yaml``) by connector ID."""
    connectors: Mapping[str, CardConnector]
    """The card connectors (``mia.manage.connections.card_connectors``)."""
    published: Published = field(default_factory=Published)
    clock: Callable[[], datetime] = _utc_now


# --- views -----------------------------------------------------------------------------------------------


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
    demo_data: bool = False
    """``mia demo`` registered it (P20.13): its demo rows stay in the lake after Disconnect, so this stays
    true when ``demo`` (the state) turns false. An owner's own connection never says it."""
    needs_sign_in: bool
    """A saved user-OAuth client (Google Ads) without its sign-in token: nothing syncs (P13.25)."""
    writes_available: bool
    """The source has write actions (an ad network): the connection page offers "Enable writes"."""
    writes_enabled: bool
    """A separate write credential is saved ("Enable writes" completed, D-13); never the credential."""
    available_in_this_version: bool
    """MIA can connect its source for real in this version (P24.55): the shipped connector syncs on a schedule
    (``mia.manage.guardrails.connectable``); the built-in ECB rates and GitHub too. False for Meta Ads and
    TikTok Ads, which ship as demo data only."""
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


class RunInfo(_Body):
    """One of the connection's last runs (P24.05): the panel's run history and ``connection_get``'s
    ``recent_runs``. Queue state plus the source-reported rows of the pulls a run recorded (P24.18; U-01:
    nothing computed)."""

    stream: str
    kind: str
    """``pull``, ``backfill``, ``gap_fill`` or ``gap_scan``."""
    status: Literal["running", "done", "failed", "queued"]
    window_start: str | None
    window_end: str | None
    started_at: str | None
    finished_at: str | None
    error_kind: str | None
    """A failed run's error kind (``auth``, ``permission``...); ``None`` otherwise."""
    error: str | None
    """A failed run's error, first line, at most ``RUN_ERROR_CHARS`` characters, every credential shape
    masked (S-01; untrusted source text, S-08); ``None`` for a run without one."""
    rows: int | None
    """The rows of the lake pulls the run recorded, as the source returned them (P24.18); ``None`` when
    unknown: a run that recorded no pull, a gap scan, a run older than this field."""


RUN_ERROR_CHARS = 200
"""The most characters of a run's error the run history serves: a summary line, never a raw body."""


def scrub_secrets(text: str) -> str:
    """``text`` with every value the process redactor knows and every credential shape masked (P24.05)."""
    from mia.mcp.secret_guard import secret_shapes  # the shapes come from the connector registry

    text = REDACTOR.redact(text)
    for shape in secret_shapes():
        text = shape.sub(REDACTED, text)
    return text


def _run_error(error: str | None) -> str | None:
    if not error:
        return None
    first = scrub_secrets(error).strip().splitlines()[0] if error.strip() else ""
    return (first[: RUN_ERROR_CHARS - 1] + "…") if len(first) > RUN_ERROR_CHARS else (first or None)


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
    recent_runs: list[RunInfo] = Field(default_factory=list)
    """The connection's last ``RECENT_RUNS`` started jobs plus the failed run of every open sync error not
    among them, newest first (P24.05, P24.56)."""


# --- builders ---------------------------------------------------------------------------------------------


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment is not None else None


def every_text(every: timedelta) -> str:
    seconds = int(every.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def find_connection(snapshot: ProjectSnapshot, connection_id: str) -> Connection:
    found = next((c for c in snapshot.connections if c.connection_id == connection_id), None)
    if found is None:
        raise ConnectionNotFoundError(f"connection {connection_id} does not exist")
    return found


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


def is_demo(connection_id: str, status: str, credential_set: bool) -> bool:
    """A connection the demo data set registered (``mia demo`` or the wizard's demo choice, P13.27).

    The panel and the GitHub flow create a connection only together with its credential (``untested``
    or, for GitHub, ``active`` after its test); Disconnect sets ``disconnected``. So an ``active``
    connection without a saved credential is one the demo registered: its data sits in the lake and the
    scheduler never pulls it. A built-in connection (``builtin-``, P14.06) is active without a credential
    too, but it is public reference data, never the demo's (P24.85).
    """
    return status == "active" and not credential_set and not is_builtin(connection_id)


def bound_selectors(connectors: Mapping[str, CardConnector]) -> dict[str, str]:
    """The ``selector_type`` a connector's pulls read, by connector id (``bound_selector``, P11.14)."""
    found: dict[str, str] = {}
    for connector_id, connector in connectors.items():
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
    *,
    engine: Engine,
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
        demo=is_demo(c.connection_id, c.status, credential_set),
        demo_data=is_demo(c.connection_id, c.status, credential_set)
        or (c.connection_id in demo_connections(engine) and not is_builtin(c.connection_id)),
        needs_sign_in=signed_out,
        writes_available=c.source in PLATFORMS,
        writes_enabled=c.source in PLATFORMS and writes_enabled(engine, c.connection_id),
        available_in_this_version=c.source == REPO_SOURCE or connectable(c.source),
        projects=[
            ConnectionProject(project_id=pid, name=names.get(pid, pid), parts=count)
            for pid, count in sorted(parts.items())
        ],
        streams_on=len(enabled),
        streams_total=len(streams),
        last_sync_at=_iso(last_sync),
        sync_every=every_text(sync_every),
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
    effective = every_text(effective_plan(plan, sync_every, setting.every).every)
    moment = publication_moment(plan)
    return StreamInfo(
        name=s.name,
        enabled=setting.enabled,
        every=effective,
        effective_every=effective,
        interval_reason=interval_reason(plan, sync_every, setting.every),
        min_every=every_text(plan.freshness_floor()),
        publication_time=moment[0] if moment is not None else None,
        publication_tz=moment[1] if moment is not None else None,
        declared_every=every_text(s.schedule.every),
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


def connection_detail(view: ConnectionView, connection_id: str) -> ConnectionDetail:
    """One connection as the panel's connection page shows it (``GET /api/connections/{id}``).

    Raises ``ConnectionNotFoundError`` for an unknown connection."""
    engine = view.engine
    snapshot = ProjectStore(engine).snapshot()
    c = find_connection(snapshot, connection_id)
    spec = view.specs.get(c.source)
    streams_store = ConnectionStreamStore(engine, clock=view.clock)
    settings = streams_store.settings(connection_id)
    activity = streams_store.activity(connection_id)
    sync_activity = streams_store.sync_activity().get(connection_id, SyncActivity())
    names = {p.project_id: p.name for p in snapshot.projects}
    part_names = PartNameStore(engine).all()
    published = view.published
    shipped = view.connectors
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
            view.vault,
            spec,
            settings,
            max(activity.last_success.values(), default=None),
            sync_activity,
            published,
            streams_store.lake_accounts().get(connection_id, frozenset()),
            warehouse_publish(engine, published),
            bound_selectors(shipped).get(c.source),
            unscheduled,
            sync_every,
            streams_store.history(connection_id),
            engine=engine,
        ),
        connector_available=spec is not None,
        user_oauth=(
            spec is not None
            and spec.auth.type is AuthType.OAUTH2_USER
            and not uses_service_account(view.vault, connection_id)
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
                error=scrub_secrets(e.error),
                error_kind=e.error_kind,
                resolved_at=_iso(e.resolved_at),
            )
            for e in activity.errors
        ],
        recent_runs=[
            RunInfo(
                stream=r.stream,
                kind=r.kind,
                status=r.status,  # type: ignore[arg-type]  # the scheduler writes only JobStatus values
                window_start=r.window_start,
                window_end=r.window_end,
                started_at=_iso(r.started_at),
                finished_at=_iso(r.finished_at),
                error_kind=r.error_kind,
                error=_run_error(r.error),
                rows=r.rows,
            )
            for r in streams_store.recent_runs(
                connection_id,
                include=frozenset(e.job_id for e in activity.errors if e.resolved_at is None and e.job_id),
            )
        ],
    )


def connection_summaries(
    view: ConnectionView, visible: Callable[[Connection], bool] | None = None
) -> list[ConnectionSummary]:
    """Every connection (``visible`` narrows them), account-level ones first, then by name; never a
    credential (U-08). The panel's ``GET /api/connections``."""
    engine = view.engine
    snapshot = ProjectStore(engine).snapshot()
    vault = view.vault
    specs = view.specs
    streams = ConnectionStreamStore(engine)
    last = streams.last_syncs()
    activity = streams.sync_activity()
    accounts = streams.lake_accounts()
    published = view.published
    warehouse = warehouse_publish(engine, published)
    shipped = view.connectors
    selectors = bound_selectors(shipped)
    ordered = sorted(
        (c for c in snapshot.connections if visible is None or visible(c)),
        key=lambda c: (c.level != "account", c.display_name.lower(), c.connection_id),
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
            engine=engine,
        )
        for c in ordered
    ]
