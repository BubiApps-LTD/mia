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

import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.connectors.base.card import CardConnector
from mia.connectors.base.jobs import DISCONNECTED
from mia.connectors.base.spec import ConnectorSpec
from mia.manage.connection_view import (
    ConnectionDetail,
    ConnectionNotFoundError,
    ConnectionSummary,
    ConnectionView,
    connection_summaries,
    find_connection,
)
from mia.manage.connection_view import connection_detail as manage_connection_detail
from mia.manage.connections import card_connectors, plan_first_sync
from mia.manage.connections import replace_credential as manage_replace_credential
from mia.panel_api.auth import require_session
from mia.panel_api.forms import CredentialField, validate_credential
from mia.panel_api.publish import published_view
from mia.scheduler import JobQueue
from mia.scheduler.history import apply_history_depth, max_history_depth
from mia.scheduler.manual import (
    SyncRefused,
    request_pulls,
)
from mia.state import SqliteRecordStore
from mia.state.builtin import is_builtin
from mia.state.connections import (
    ConnectionStreamStore,
    credential_record_id,
    write_credential_record_id,
)
from mia.state.projects import (
    Connection,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectSnapshot,
    ProjectStore,
)
from mia.vault import Vault

__all__ = [
    "ConnectionDetail",
    "CredentialField",
    "connection_detail",
    "connection_view",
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
    return card_connectors(getattr(request.app.state, "source_connectors", None))


def connection_view(request: Request) -> ConnectionView:
    """The request's state for the shared connection views (``mia.manage.connection_view``)."""
    return ConnectionView(
        engine=state_engine(request),
        vault=vault_of(request),
        specs=connector_specs(request),
        connectors=source_connectors(request),
        published=published_view(request),
        clock=lambda: panel_now(request),
    )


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


def _connection(snapshot: ProjectSnapshot, connection_id: str) -> Connection:
    try:
        return find_connection(snapshot, connection_id)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


def connection_detail(request: Request, connection_id: str) -> ConnectionDetail:
    """``GET /api/connections/{id}``'s body (``mia.manage.connection_view.connection_detail``)."""
    try:
        return manage_connection_detail(connection_view(request), connection_id)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(prefix="/connections", tags=["connections"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]


@router.get("", operation_id="listConnections")
async def list_connections(request: Request) -> list[ConnectionSummary]:
    """Every connection, account-level ones first, then by name; never a credential (U-08)."""
    return connection_summaries(connection_view(request))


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
    try:
        # one transaction (review r2): never a saved credential behind a failed status write; the same
        # steps save a key typed on the single-use credential page (P16.11)
        manage_replace_credential(store.engine, vault_of(request), connection_id, values)
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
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
