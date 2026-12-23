# SPDX-License-Identifier: AGPL-3.0-only

"""A connection's Test, shared by the panel route and the MCP tool ``connection_test`` (P16.04, R-MCP).

``run_connection_test`` is the body of the panel's ``POST /api/connections/{id}/test`` (``testConnection``):
it releases the connection's stream holds (P11.39), proves the saved credential with the connector's
smallest call under a timeout, and on a pass marks the connection ``active`` with its check time (P15.05),
records the credential's field names (never values, P11.52, U-08), sets its identity hash (P11.49), binds a
project-only connection's reached parts to its owner (``bind_owned_parts``, P24.30) and plans its first sync
where this process's scheduler pulls connectors (P13.31). A rejected credential marks the
connection ``auth_error``; any other failure leaves its status as it was. The outcome's texts are redacted
of every credential value (S-01).

``replace_credential`` is the body of ``PUT /api/connections/{id}/credential``, shared with the single-use
credential page of ``connection_credential_link`` (P16.11, ADR-0043): the values are sealed in the vault, the
status becomes ``untested`` in the same transaction, and only the field names are kept (U-08).

``update_connection_settings`` and ``set_stream_settings`` are the bodies of ``PATCH /api/connections/{id}``
(``updateConnection``) and ``PATCH /api/connections/{id}/streams/{stream}`` (``updateConnectionStream``),
shared with the MCP tools ``connection_update`` and ``stream_set`` (P17.05, R-MCP): "Sync every" (1 to 24
hours), the history import's pause and depth, and a stream's on/off and own interval, never shorter than its
freshness floor (ADR-0038). Every refusal is a ``SettingsRefusedError`` whose text both surfaces show.

``retry_stream_history`` is the body of ``POST /api/connections/{id}/streams/{stream}/retry-history``
(``retryConnectionStreamHistory``, "Retry failed parts"), shared with the MCP tool ``stream_history_retry``
(P17.06): the feed's failed backfill and gap-fill windows go back to MIA's own queue (no source write).

``disconnect_connection`` and ``disable_writes`` are the bodies of ``DELETE /api/connections/{id}``
(``disconnectConnection``, "Disconnect") and ``DELETE /api/connections/{id}/writes``
(``disableConnectionWrites``), shared with the MCP tools ``connection_disconnect`` and
``connection_writes_disable`` (P17.09). Both only reduce what can happen: credentials leave the vault, synced
data stays (U-04). The write record is deleted through ``mia.manage.write_credentials`` (D-13).
"""

import asyncio
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import Engine

from mia.actions.catalog import PLATFORMS
from mia.connectors.base.card import CardConnector, ReadableError, readable_error
from mia.connectors.base.errors import AuthError, ConnectorError, TransientError
from mia.connectors.base.jobs import DISCONNECTED
from mia.connectors.base.spec import ConnectorSpec
from mia.connectors.registry import CONNECTORS
from mia.connectors.stale_auth import AuthRecovery
from mia.manage.credentials import credential_fields
from mia.manage.write_credentials import delete_write_credential
from mia.scheduler import JobQueue
from mia.scheduler.history import apply_history_depth, max_history_depth
from mia.scheduler.manual import unscheduled_streams
from mia.state.builtin import is_builtin
from mia.state.connections import (
    ConnectionStreamStore,
    StreamSetting,
    credential_record_id,
    record_credential_fields,
)
from mia.state.demo import refuse_demo_credential
from mia.state.holds import StreamHoldStore
from mia.state.identity import identity_hash, set_identity_hash
from mia.state.projects import Connection, ProjectModelError, ProjectNotFoundError, ProjectStore
from mia.vault import REDACTOR, Secret, Vault

__all__ = [
    "CALL_TIMEOUT_SECONDS",
    "NO_FAILED_HISTORY",
    "ConnectionTestOutcome",
    "DisconnectOutcome",
    "SettingsRefusedError",
    "card_connectors",
    "disable_writes",
    "disconnect_connection",
    "identity_parts",
    "load_credential",
    "parse_every",
    "plan_first_sync",
    "redacted_error",
    "replace_credential",
    "retry_stream_history",
    "run_connection_test",
    "set_stream_settings",
    "status_after",
    "timeout_error",
    "update_connection_settings",
]

CALL_TIMEOUT_SECONDS = 60.0
"""How long a Test or discovery call may take before it fails as a timeout."""


@dataclass(frozen=True)
class ConnectionTestOutcome:
    """What a Test found: ``ok``, the source's message on a pass, the readable error on a failure (both
    redacted of the credential, S-01) and the connection's status after the test."""

    ok: bool
    message: str | None
    error: ReadableError | None
    status: str


def card_connectors(configured: Mapping[str, CardConnector] | None = None) -> dict[str, CardConnector]:
    """The connectors a source card (and ``connection_test``) can test: ``configured`` (tests), else the
    shipped ones."""
    if configured is not None:
        return dict(configured)
    found: dict[str, CardConnector] = {}
    for factory in CONNECTORS:
        connector = factory()
        if isinstance(connector, CardConnector) and isinstance(connector.spec, ConnectorSpec):
            found[connector.spec.id] = connector
    return found


def load_credential(vault: Vault, connection_id: str) -> dict[str, str] | None:
    """The connection's saved credential fields, each registered with the redactor (S-01); ``None`` when no
    credential is saved."""
    record = credential_record_id(connection_id)
    if not vault.exists(record):
        return None
    values = json.loads(vault.get(record).reveal())
    credential = {str(k): str(v) for k, v in values.items()} if isinstance(values, Mapping) else {}
    for value in credential.values():
        REDACTOR.register(value)  # each field, not only the whole record (S-01)
    return credential


def replace_credential(engine: Engine, vault: Vault, connection_id: str, values: Mapping[str, str]) -> None:
    """Seal validated ``values`` as the connection's credential and set it ``untested`` (one transaction).

    The new credential is not proven yet, so a connection held by a rejected one (``auth_error``, J-09) is
    pulled again once its test passes. Raises ``ProjectNotFoundError`` for an unknown connection; the old
    credential and status then stay (review r2 of P11.17-P11.18). A demo connection takes no credential
    (``DemoConnectionError``, P22.06): nothing is saved."""
    refuse_demo_credential(engine, connection_id)
    credential = vault.sealed(
        credential_record_id(connection_id), Secret(json.dumps(dict(values), sort_keys=True))
    )
    ProjectStore(engine).set_connection_status(connection_id, "untested", credential=credential)
    record_credential_fields(engine, connection_id, values)  # names only (P11.52, U-08)


def identity_parts(spec: ConnectorSpec, values: Mapping[str, str]) -> list[str]:
    """Who a credential is, never a secret (P11.49): a service-account key's ``client_email`` (the JSON is
    parsed here, not stored) and the values of the required visible fields that are ids, not choices."""
    parts: list[str] = []
    for field in credential_fields(spec):
        value = values.get(field.name, "").strip()
        if not value:
            continue
        if field.secret:
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            email = parsed.get("client_email") if isinstance(parsed, Mapping) else None
            if isinstance(email, str) and email.strip():
                parts.append(f"client_email={email.strip().lower()}")
        elif field.required and field.options is None:
            parts.append(f"{field.name}={value}")
    return parts


def timeout_error(spec: ConnectorSpec) -> TransientError:
    return TransientError(f"no answer from {spec.display_name} within {int(CALL_TIMEOUT_SECONDS)} seconds")


def redacted_error(error: ConnectorError, spec: ConnectorSpec) -> ReadableError:
    """The card's readable error with every known credential value removed from its reason (S-01)."""
    readable = readable_error(error, spec)
    return ReadableError(
        kind=readable.kind, reason=REDACTOR.redact(readable.reason), fix_url=readable.fix_url
    )


def status_after(
    store: ProjectStore, connection: Connection, error: ConnectorError | None, at: datetime
) -> str:
    """A passed test makes the connection active and records when (``credential_checked_at``, P15.05); a
    rejected credential marks it ``auth_error``."""
    if error is None:
        new = "active"
        store.mark_credential_checked(connection.connection_id, at)
    elif isinstance(error, AuthError):
        new = "auth_error"
    else:
        return connection.status
    if new != connection.status:
        store.set_connection_status(connection.connection_id, new)
    return new


def plan_first_sync(
    engine: Engine, connection_id: str, spec: ConnectorSpec, now: datetime, connector: object | None = None
) -> int:
    """Plan the first sync of a newly verified connection (P13.31, R-06, V-01): every stream that is on and
    has no scheduled run yet gets ``next_due`` = now, so every screen can say when the first sync starts
    ("Starts in a moment") instead of "No first sync is planned yet". A stream that already has a run
    planned keeps it (a repeated test never moves the schedule). Queue state only (U-01); the in-process
    scheduler queues the pulls on its next tick. A test calls this only when the app's scheduler pulls
    connectors (``app.state.pulls_connectors``, P11.13), so no screen promises a sync that never starts. A
    stream ``connector`` does not schedule (``plannable``, P11.52) is not planned. Returns how many streams
    were planned.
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


async def run_connection_test(
    engine: Engine,
    connector: CardConnector,
    connection: Connection,
    credential: Mapping[str, str],
    *,
    pulls_connectors: bool,
    now: datetime,
    recovery: AuthRecovery | None = None,
) -> ConnectionTestOutcome:
    """Test ``connection``'s saved ``credential`` with ``connector`` (the panel's Test, see the module doc).

    ``now`` is the caller's clock for the check time; ``pulls_connectors`` says whether this process's
    scheduler pulls connectors, so a passed test plans the first sync only where something consumes it.
    ``recovery`` (the app's) records the outcome, redacted, for ``sync_status`` (P16.05).
    """
    store = ProjectStore(engine)
    connection_id = connection.connection_id
    StreamHoldStore(engine).release(connection_id)  # P11.39: pressing Test ends the feeds' holds
    try:
        check = await asyncio.wait_for(connector.test_connection(dict(credential)), CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        failure: ConnectorError = timeout_error(connector.spec)
    except ConnectorError as exc:
        failure = exc
    else:
        new_status = status_after(store, connection, None, now)
        record_credential_fields(engine, connection_id, credential)  # names only (P11.52, U-08)
        # P11.49: a connection saved before the guard gets its identity on its next passed test
        digest = identity_hash(engine, connector.spec.id, identity_parts(connector.spec, credential))
        set_identity_hash(engine, connection_id, digest)
        # P13.31 (R-06, V-01): a verified key gets its first sync planned right away, but only where this
        # process's scheduler pulls connectors: a plan nothing consumes would promise a sync that never
        # starts (P11.13, P13 review r1)
        # P24.30: a project-only key binds the parts it reaches to its owner before the plan, so its feeds
        # are planned instead of waiting for a binding nobody else can give
        from mia.manage.bindings import bind_owned_parts  # bindings imports this module

        await bind_owned_parts(engine, connector, connection, credential)
        if pulls_connectors:
            plan_first_sync(engine, connection_id, connector.spec, datetime.now(UTC), connector)
        if recovery is not None:
            recovery.tested(connection_id, now, None)
        return ConnectionTestOutcome(
            ok=True, message=REDACTOR.redact(check.message), error=None, status=new_status
        )
    error = redacted_error(failure, connector.spec)
    if recovery is not None:
        recovery.tested(connection_id, now, f"{error.kind}: {error.reason}")
    return ConnectionTestOutcome(
        ok=False, message=None, error=error, status=status_after(store, connection, failure, now)
    )


# --- connection and stream settings (P17.05) -------------------------------------------------------------

_EVERY = re.compile(r"^([1-9][0-9]{0,4})(m|h|d)$")
_UNITS = {"m": 60, "h": 3600, "d": 86400}
_MAX_EVERY = timedelta(days=30)

RefusalKind = Literal["invalid", "not_found", "conflict"]


class SettingsRefusedError(Exception):
    """A settings change was refused; ``kind`` maps to the panel's status (422, 404, 409) and the text is
    the same on the panel and over MCP."""

    def __init__(self, message: str, kind: RefusalKind = "invalid") -> None:
        super().__init__(message)
        self.kind: RefusalKind = kind


def parse_every(text: str) -> timedelta:
    """A schedule like ``30m``, ``6h`` or ``1d`` (at most 30 days)."""
    match = _EVERY.fullmatch(text.strip())
    if match is None:
        raise SettingsRefusedError("the schedule must look like 30m, 6h or 1d")
    every = timedelta(seconds=int(match.group(1)) * _UNITS[match.group(2)])
    if every > _MAX_EVERY:
        raise SettingsRefusedError("the schedule can be at most 30d")
    return every


def _connection_source(engine: Engine, connection_id: str) -> str:
    found = next(
        (c for c in ProjectStore(engine).snapshot().connections if c.connection_id == connection_id), None
    )
    if found is None:
        raise SettingsRefusedError(f"connection {connection_id} does not exist", "not_found")
    return found.source


def update_connection_settings(
    engine: Engine,
    specs: Mapping[str, ConnectorSpec],
    connection_id: str,
    sent: Mapping[str, object],
    *,
    now: datetime,
) -> None:
    """Change the connection's "Sync every" and history import controls named in ``sent`` (only those).

    ``sync_every: None`` restores the 3-hour default (ADR-0038) and ``history_depth_days: None`` the declared
    depth (P11.55). Every field is validated before any is saved, and all are saved in one transaction
    (P11.63); a changed depth then drops or queues backfill chunks (``mia.scheduler.history``)."""
    source = _connection_source(engine, connection_id)
    spec = specs.get(source)
    depth_sent = "history_depth_days" in sent
    if depth_sent and spec is None:
        raise SettingsRefusedError(
            f"the connector for {source} has not shipped yet; no history to limit", "conflict"
        )
    every_sent = "sync_every" in sent
    raw_every = sent.get("sync_every")
    every = parse_every(str(raw_every)) if every_sent and raw_every is not None else None
    depth = sent.get("history_depth_days")
    paused = sent.get("history_paused")
    store = ConnectionStreamStore(engine)
    before = store.history(connection_id)
    try:
        after = store.update_settings(
            connection_id,
            max_depth_days=max_history_depth(spec) if spec is not None else 0,
            sync_every=every,
            sync_every_sent=every_sent,
            paused=bool(paused) if paused is not None else None,
            depth_days=int(str(depth)) if depth_sent and depth is not None else None,
            reset_depth=depth_sent and depth is None,
        )
    except ProjectNotFoundError as exc:
        raise SettingsRefusedError(str(exc), "not_found") from None
    except ProjectModelError as exc:
        raise SettingsRefusedError(str(exc)) from None
    if spec is not None and after.depth_days != before.depth_days:
        apply_history_depth(engine, connection_id, spec, before, after, now)


def set_stream_settings(
    engine: Engine,
    specs: Mapping[str, ConnectorSpec],
    connection_id: str,
    stream: str,
    sent: Mapping[str, object],
) -> None:
    """Switch a stream on or off (``enabled``) or give it its own interval (``every``; ``None`` follows "Sync
    every" again), only the fields named in ``sent``. The interval is never shorter than the stream's
    freshness floor (ADR-0038)."""
    spec = specs.get(_connection_source(engine, connection_id))
    declared = next((s for s in spec.streams if s.name == stream), None) if spec is not None else None
    if declared is None:
        raise SettingsRefusedError(f"connection {connection_id} has no stream {stream}", "not_found")
    enabled = sent.get("enabled")
    if "enabled" in sent and not isinstance(enabled, bool):
        raise SettingsRefusedError("enabled must be true or false")
    raw_every = sent.get("every")
    reset = "every" in sent and raw_every is None
    every = parse_every(str(raw_every)) if raw_every is not None else None
    try:
        ConnectionStreamStore(engine).set_stream(
            connection_id,
            stream,
            min_every=declared.plan(connection_id).freshness_floor(),
            enabled=enabled if isinstance(enabled, bool) else None,
            every=every,
            reset_every=reset,
        )
    except ProjectNotFoundError as exc:
        raise SettingsRefusedError(str(exc), "not_found") from None
    except ProjectModelError as exc:
        raise SettingsRefusedError(str(exc)) from None


NO_FAILED_HISTORY = "this data feed has no failed history part to retry"
"""The answer when a feed has no failed history part: the panel's 409 text, the MCP tool's note."""


def retry_stream_history(
    engine: Engine, specs: Mapping[str, ConnectorSpec], connection_id: str, stream: str, *, now: datetime
) -> list[int]:
    """Queue the feed's failed history-import parts again (P11.44); returns the job IDs queued again.

    Exactly the failed backfill and gap-fill windows go back, each as it was (same window and priority,
    attempts start over); a window already queued or running again stays as it is, so a repeat queues
    nothing (``[]``; the panel answers that with ``NO_FAILED_HISTORY``). An unknown connection or feed is a
    ``not_found`` refusal with the panel's text.
    """
    source = _connection_source(engine, connection_id)
    spec = specs.get(source)
    if spec is None or all(s.name != stream for s in spec.streams):
        raise SettingsRefusedError(f"connection {connection_id} has no stream {stream}", "not_found")
    return JobQueue(engine).retry_failed_history(connection_id, stream, now)


# --- disconnect and disable writes (P17.09) ---------------------------------------------------------------

BUILTIN_DISCONNECT = "a built-in source is always on; it cannot be disconnected"
"""The panel's 409 text for the built-in ECB connection (P14.06)."""


@dataclass(frozen=True)
class DisconnectOutcome:
    """What "Disconnect" removed: whether a read and a write credential were saved, and whether the status
    changed (``False`` on a repeat: nothing changed)."""

    credential_removed: bool
    write_credential_removed: bool
    status_changed: bool


def disconnect_connection(engine: Engine, vault: Vault, connection_id: str) -> DisconnectOutcome:
    """ "Disconnect" (P13.19): stop syncing and delete the saved credentials; synced data stays (U-04).

    The read and write credentials leave the vault (never shown, U-08), queued pulls and the stream schedule
    are dropped and the status ``disconnected`` holds the connection in the scheduler. The connection, its
    assignments and every raw file and job record stay. Repeating it changes nothing. A built-in connection
    is refused (``conflict``), an unknown one is ``not_found``, with the panel's texts."""
    store = ProjectStore(engine)
    _connection_source(engine, connection_id)
    if is_builtin(connection_id):
        raise SettingsRefusedError(BUILTIN_DISCONNECT, "conflict")
    record = credential_record_id(connection_id)
    had_credential = vault.exists(record)
    vault.delete(record)
    had_write = delete_write_credential(vault, connection_id)
    changed = store.connection_status(connection_id) != DISCONNECTED
    if changed:
        store.set_connection_status(connection_id, DISCONNECTED)
    JobQueue(engine).stop_source(connection_id)
    return DisconnectOutcome(
        credential_removed=had_credential, write_credential_removed=had_write, status_changed=changed
    )


def disable_writes(engine: Engine, vault: Vault, connection_id: str) -> bool:
    """ "Disable writes" (P9.05, D-13): the write credential is deleted and the connection is read-only again;
    the read credential stays. ``True`` when a write credential was saved; a repeat changes nothing.

    Only an ad network of the action catalog has the step: any other source is refused (``conflict``), an
    unknown connection is ``not_found``, with the panel's texts."""
    source = _connection_source(engine, connection_id)
    if source not in PLATFORMS:
        raise SettingsRefusedError(f"{source} has no write actions", "conflict")
    return delete_write_credential(vault, connection_id)
