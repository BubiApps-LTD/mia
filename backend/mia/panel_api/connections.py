# SPDX-License-Identifier: AGPL-3.0-only

"""Connections page endpoints (P2.05, docs/panel/panel.md#connections). Every route needs a session.

- ``GET /api/connections``: every connection with the projects it is bound to, whether a credential is
  saved, whether writes are enabled (a separate write credential, D-13; ``write_credentials``), its token
  expiry, how many of its streams are on and its last successful pull (``last_sync_at``).
- ``GET /api/connections/{id}``: one connection with its bindings, the credential form's fields, its
  streams (on/off, declared and effective schedule, restatement window, history depth, backfill progress,
  last success) and its most recent errors.
- ``PUT /api/connections/{id}/credential``: replace the saved credential. The value goes into the vault
  and is never returned, listed or logged afterwards (U-08, S-01): the page only says that one is saved.
  The status becomes ``untested``, which also ends the hold of a rejected credential (J-09).
- ``PATCH /api/connections/{id}/streams/{stream}``: switch a stream on or off, or pull it less often
  than the connector declares (``every`` like ``12h``; ``null`` restores the declared interval).

The streams come from the connector's ``connector.yaml`` (``app.state.connector_specs`` when set, else
the shipped connectors that carry a ``spec``); a source whose connector has not shipped lists none.
"""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector
from mia.connectors.base.spec import AuthType, ConnectorSpec, StreamSpec
from mia.connectors.registry import CONNECTORS
from mia.panel_api.auth import require_session
from mia.panel_api.forms import CredentialField, credential_fields, validate_credential
from mia.state import SqliteRecordStore
from mia.state.connections import (
    ConnectionStreamStore,
    StreamSetting,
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
from mia.vault import Secret, Vault

__all__ = [
    "CredentialField",
    "connection_detail",
    "connector_specs",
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
    writes_available: bool
    """The source has write actions (an ad network): the connection page offers "Enable writes"."""
    writes_enabled: bool
    """A separate write credential is saved ("Enable writes" completed, D-13); never the credential."""
    projects: list[ConnectionProject]
    streams_on: int
    streams_total: int
    last_sync_at: str | None
    """The newest successful pull of any of its streams (ISO 8601 UTC); ``None`` before the first one."""


class ConnectionBindingInfo(_Body):
    project_id: str
    project_name: str
    selector_type: str
    selector_value: str
    method: Literal["auto", "manual"]


class BackfillInfo(_Body):
    total: int
    done: int
    failed: int
    pending: int


class StreamInfo(_Body):
    name: str
    enabled: bool
    every: str
    """The effective schedule (``30m``, ``6h``, ``1d``…)."""
    declared_every: str
    overridden: bool
    restatement_days: int
    backfill_depth_days: int
    retention_window_days: int | None
    last_success_at: str | None
    backfill: BackfillInfo


class ErrorInfo(_Body):
    stream: str
    kind: str
    window_start: str | None
    window_end: str | None
    failed_at: str | None
    error: str
    """The job's error as the scheduler stored it (redacted, S-01)."""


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


class StreamUpdate(_Body):
    """Only the fields sent change; ``every: null`` restores the connector's declared interval."""

    enabled: bool | None = None
    every: str | None = Field(default=None, max_length=8)


# --- helpers ---------------------------------------------------------------------------------------------


def state_engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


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
) -> ConnectionSummary:
    parts: dict[str, int] = {}
    for b in snapshot.bindings:
        if b.connection_id == c.connection_id:
            parts[b.project_id] = parts.get(b.project_id, 0) + 1
    names = {p.project_id: p.name for p in snapshot.projects}
    streams = spec.streams if spec is not None else ()
    return ConnectionSummary(
        connection_id=c.connection_id,
        source=c.source,
        display_name=c.display_name,
        level=c.level,  # type: ignore[arg-type]  # the store admits only LEVELS
        owner_project_id=c.owner_project_id,
        status=c.status,
        expires_at=_iso(c.expires_at),
        credential_set=vault.exists(credential_record_id(c.connection_id)),
        writes_available=c.source in PLATFORMS,
        writes_enabled=c.source in PLATFORMS and vault.exists(write_credential_record_id(c.connection_id)),
        projects=[
            ConnectionProject(project_id=pid, name=names.get(pid, pid), parts=count)
            for pid, count in sorted(parts.items())
        ],
        streams_on=sum(1 for s in streams if settings.get(s.name, StreamSetting()).enabled),
        streams_total=len(streams),
        last_sync_at=_iso(last_sync),
    )


def _stream(
    s: StreamSpec, setting: StreamSetting, last: datetime | None, backfill: BackfillInfo
) -> StreamInfo:
    effective = setting.every if setting.every is not None else s.schedule.every
    return StreamInfo(
        name=s.name,
        enabled=setting.enabled,
        every=_every_text(effective),
        declared_every=_every_text(s.schedule.every),
        overridden=setting.every is not None,
        restatement_days=s.restatement_days,
        backfill_depth_days=s.backfill_depth_days,
        retention_window_days=s.retention_window_days,
        last_success_at=_iso(last),
        backfill=backfill,
    )


def connection_detail(request: Request, connection_id: str) -> ConnectionDetail:
    engine = state_engine(request)
    snapshot = ProjectStore(engine).snapshot()
    c = _connection(snapshot, connection_id)
    spec = connector_specs(request).get(c.source)
    streams_store = ConnectionStreamStore(engine)
    settings = streams_store.settings(connection_id)
    activity = streams_store.activity(connection_id)
    names = {p.project_id: p.name for p in snapshot.projects}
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
            _stream(s, settings.get(s.name, StreamSetting()), activity.last_success.get(s.name), backfill)
        )
    return ConnectionDetail(
        connection=_summary(
            c,
            snapshot,
            vault_of(request),
            spec,
            settings,
            max(activity.last_success.values(), default=None),
        ),
        connector_available=spec is not None,
        user_oauth=spec is not None and spec.auth.type is AuthType.OAUTH2_USER,
        credential_fields=credential_fields(spec),
        bindings=[
            ConnectionBindingInfo(
                project_id=b.project_id,
                project_name=names.get(b.project_id, b.project_id),
                selector_type=b.selector_type,
                selector_value=b.selector_value,
                method=b.method,  # type: ignore[arg-type]  # the store admits only METHODS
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
    vault_of(request).put(credential_record_id(connection_id), Secret(json.dumps(values, sort_keys=True)))
    if c.status != "untested":
        store.set_connection_status(connection_id, "untested")
    return connection_detail(request, connection_id)


@router.patch("/{connection_id}/streams/{stream}", operation_id="updateConnectionStream")
async def update_stream(
    connection_id: ConnectionId,
    stream: Annotated[str, Path(min_length=1, max_length=64)],
    body: StreamUpdate,
    request: Request,
) -> ConnectionDetail:
    """Switch a stream on or off, or change its schedule (never shorter than the declared interval)."""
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
            declared_every=declared.schedule.every,
            enabled=body.enabled,
            every=every,
            reset_every=reset,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return connection_detail(request, connection_id)
