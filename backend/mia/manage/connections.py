# SPDX-License-Identifier: AGPL-3.0-only

"""A connection's Test, shared by the panel route and the MCP tool ``connection_test`` (P16.04, R-MCP).

``run_connection_test`` is the body of the panel's ``POST /api/connections/{id}/test`` (``testConnection``):
it releases the connection's stream holds (P11.39), proves the saved credential with the connector's
smallest call under a timeout, and on a pass marks the connection ``active`` with its check time (P15.05),
records the credential's field names (never values, P11.52, U-08), sets its identity hash (P11.49) and plans
its first sync where this process's scheduler pulls connectors (P13.31). A rejected credential marks the
connection ``auth_error``; any other failure leaves its status as it was. The outcome's texts are redacted
of every credential value (S-01).

``replace_credential`` is the body of ``PUT /api/connections/{id}/credential``, shared with the single-use
credential page of ``connection_credential_link`` (P16.11, ADR-0043): the values are sealed in the vault, the
status becomes ``untested`` in the same transaction, and only the field names are kept (U-08).
"""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine

from mia.connectors.base.card import CardConnector, ReadableError, readable_error
from mia.connectors.base.errors import AuthError, ConnectorError, TransientError
from mia.connectors.base.spec import ConnectorSpec
from mia.connectors.registry import CONNECTORS
from mia.connectors.stale_auth import AuthRecovery
from mia.manage.credentials import credential_fields
from mia.scheduler import JobQueue
from mia.scheduler.manual import unscheduled_streams
from mia.state.connections import (
    ConnectionStreamStore,
    StreamSetting,
    credential_record_id,
    record_credential_fields,
)
from mia.state.holds import StreamHoldStore
from mia.state.identity import identity_hash, set_identity_hash
from mia.state.projects import Connection, ProjectStore
from mia.vault import REDACTOR, Secret, Vault

__all__ = [
    "CALL_TIMEOUT_SECONDS",
    "ConnectionTestOutcome",
    "card_connectors",
    "identity_parts",
    "load_credential",
    "plan_first_sync",
    "redacted_error",
    "replace_credential",
    "run_connection_test",
    "status_after",
    "timeout_error",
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
    credential and status then stay (review r2 of P11.17-P11.18)."""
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
