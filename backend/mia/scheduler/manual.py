# SPDX-License-Identifier: AGPL-3.0-only

"""Manual pulls: the guard-and-enqueue logic behind "Sync now" (P11.44), shared by the panel and MCP.

``request_pulls`` checks the connection the way the panel's Sync now always did (no connector, no saved
credential, a sign-in still missing, a credential the source rejected or that expired, every feed off,
nothing bound per P11.51, no feed that can have data per P11.52) and raises ``SyncRefused`` with the
panel's reason. Otherwise it ends the requested feeds' holds (P11.39) and queues one manual pull per feed
through ``JobQueue.enqueue_manual``: a pull already waiting is promoted to manual priority and may start now
(only a source rate-limit wait is kept, reported as ``waiting_for``), a running pull is reported as
``already_running``. It only enqueues: the in-process scheduler runs the pulls (ADR-0004, T-01). Queue
state only, never a metric (U-01). Nothing here reads or returns a credential value (U-08).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

from sqlalchemy import Engine

from mia.build import build_id
from mia.connectors.base.jobs import AUTH_ERROR
from mia.connectors.base.plannable import ConnectionFacts, not_plannable
from mia.connectors.base.spec import AuthType, ConnectorSpec
from mia.scheduler.queue import JobQueue
from mia.state.connections import (
    ConnectionStreamStore,
    StreamSetting,
    credential_record_id,
    saved_credential_fields,
)
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import Connection, ProjectNotFoundError, ProjectSnapshot, ProjectStore
from mia.vault import Vault

__all__ = [
    "ConnectionPlan",
    "StreamRequest",
    "SyncRefused",
    "binding_refusal",
    "needs_sign_in",
    "prepare_connection",
    "request_pulls",
    "unscheduled_streams",
    "uses_service_account",
    "waiting_part",
]

RequestState = Literal["queued", "promoted", "already_queued", "already_running", "refused"]

_PART_WORDS: Final[Mapping[str, str]] = {"ga4_property": "property", "rc_project": "project"}
"""The word for a bound part by ``selector_type`` (P11.51); any other reads "part"."""


class SyncRefused(Exception):  # noqa: N818 - a refusal with the reason the owner reads
    """The connection cannot be synced now; the message says why and what to do (the panel's 409)."""


@dataclass(frozen=True, slots=True)
class StreamRequest:
    """What a manual pull request did for one feed."""

    stream: str
    job_id: int | None
    state: RequestState
    reason: str | None = None
    """Why the feed was refused; ``None`` otherwise."""
    waiting_for: str | None = None
    """``rate limit until <ISO time>`` when the promoted pull keeps a source rate-limit wait."""


def uses_service_account(vault: Vault, connection_id: str) -> bool:
    """Whether a saved credential carries a ``service_account_json`` key (instead of OAuth user sign-in)."""
    record = credential_record_id(connection_id)
    if not vault.exists(record):
        return False
    try:
        values = json.loads(vault.get(record).reveal())
    except (ValueError, RuntimeError):
        return False
    return isinstance(values, dict) and bool(str(values.get("service_account_json") or "").strip())


def needs_sign_in(vault: Vault, spec: ConnectorSpec | None, connection_id: str) -> bool:
    """A saved OAuth-user credential (client ID and secret) without the token the browser sign-in adds.

    Only whether the field is filled leaves this function; the value is never returned or logged (S-01).
    """
    field = spec.auth.sign_in_field if spec is not None else None
    if spec is None or spec.auth.type is not AuthType.OAUTH2_USER or field is None:
        return False
    record = credential_record_id(connection_id)
    if not vault.exists(record):
        return False
    try:
        values = json.loads(vault.get(record).reveal())
    except (ValueError, RuntimeError):
        return False  # unreadable: the connection test says what is wrong
    if isinstance(values, dict) and str(values.get("service_account_json") or "").strip():
        return False
    return not (isinstance(values, dict) and str(values.get(field) or "").strip())


def waiting_part(snapshot: ProjectSnapshot, c: Connection, selector: str | None) -> str | None:
    """What must be bound before the connection is scheduled (P11.51), or ``None`` when nothing must."""
    if selector is None:
        return None
    if any(b.connection_id == c.connection_id and b.selector_type == selector for b in snapshot.bindings):
        return None
    return _PART_WORDS.get(selector, "part")


def binding_refusal(part: str) -> str:
    """Sync now's refusal while nothing of the connection is bound (P11.51)."""
    return f"MIA waits for a {part} to be bound; assign one to a project first"


def unscheduled_streams(
    engine: Engine, connector: object | None, spec: ConnectorSpec | None, connection_id: str
) -> dict[str, str]:
    """The streams of the connection its connector's ``plannable`` hook does not schedule, with the reason
    (P11.52). Only the saved credential's filled field names are read, never a value (U-08)."""
    if connector is None or spec is None:
        return {}
    bound = frozenset(
        b.selector_type for b in ProjectStore(engine).snapshot().bindings if b.connection_id == connection_id
    )
    facts = ConnectionFacts(connection_id, saved_credential_fields(engine, connection_id), bound)
    found: dict[str, str] = {}
    for s in spec.streams:
        reason = not_plannable(connector, s.name, facts)
        if reason is not None:
            found[s.name] = reason
    return found


@dataclass(frozen=True, slots=True)
class ConnectionPlan:
    """Validated connection ready for manual pulls: its spec, enabled feeds and runnable feeds."""

    connection: Connection
    spec: ConnectorSpec
    declared: frozenset[str]
    enabled: tuple[str, ...]
    unscheduled: Mapping[str, str]
    runnable: tuple[str, ...]


def prepare_connection(
    engine: Engine,
    vault: Vault,
    specs: Mapping[str, ConnectorSpec],
    connection_id: str,
    now: datetime | None = None,
    *,
    connectors: Mapping[str, object] | None = None,
) -> ConnectionPlan:
    """Validate that ``connection_id`` can be synced now (the panel's Sync now guards).

    Raises ``ProjectNotFoundError`` for an unknown connection and ``SyncRefused`` with the panel's reason
    when the connection cannot be synced at all.
    """
    moment = now or datetime.now(UTC)
    snapshot = ProjectStore(engine).snapshot()
    c = next((x for x in snapshot.connections if x.connection_id == connection_id), None)
    if c is None:
        raise ProjectNotFoundError(f"unknown connection: {connection_id}")
    spec = specs.get(c.source)
    if spec is None:
        raise SyncRefused(f"MIA can't sync {c.source} yet")
    if not vault.exists(credential_record_id(connection_id)):
        raise SyncRefused("save a credential first")
    if needs_sign_in(vault, spec, connection_id):
        raise SyncRefused("sign in first; MIA syncs nothing until you do")
    if c.status == AUTH_ERROR:
        raise SyncRefused("the source rejected the saved credential; renew it first")
    if c.expires_at is not None and c.expires_at <= moment:
        raise SyncRefused("the credential has expired; renew it first")
    settings = ConnectionStreamStore(engine).settings(connection_id)
    enabled = tuple(s.name for s in spec.streams if settings.get(s.name, StreamSetting()).enabled)
    if not enabled:
        raise SyncRefused("every data feed is off; switch one on first")
    connector = (connectors or {}).get(c.source)
    selector = getattr(connector, "bound_selector", None)
    part = waiting_part(snapshot, c, selector if isinstance(selector, str) else None)
    if part is not None:
        raise SyncRefused(binding_refusal(part))  # P11.51: every pull would stop with NothingBound
    unscheduled = unscheduled_streams(engine, connector, spec, connection_id)
    runnable = tuple(s for s in enabled if s not in unscheduled)
    if not runnable:
        raise SyncRefused("no data feed that is on can have data; MIA schedules none of them")
    return ConnectionPlan(
        connection=c,
        spec=spec,
        declared=frozenset(s.name for s in spec.streams),
        enabled=enabled,
        unscheduled=unscheduled,
        runnable=runnable,
    )


def request_pulls(
    engine: Engine,
    vault: Vault,
    specs: Mapping[str, ConnectorSpec],
    connection_id: str,
    streams: Sequence[str] | None,
    now: datetime | None = None,
    *,
    connectors: Mapping[str, object] | None = None,
    requested_by: str | None = None,
    release_holds: bool = True,
) -> list[StreamRequest]:
    """Queue (or promote) a manual pull of each requested feed of the connection; ``None``: every feed on.

    Raises ``ProjectNotFoundError`` for an unknown connection and ``SyncRefused`` when the connection cannot
    be synced at all. A named feed that does not exist, is off or cannot have data is refused on its own
    (``state="refused"`` with the reason); the other named feeds are still queued. When ``release_holds`` is
    ``True`` (panel Sync now), active holds end; when ``False`` (MCP), only lapsed holds end and an active
    hold refuses its stream with its reason (P11.46).
    """
    moment = now or datetime.now(UTC)
    plan = prepare_connection(engine, vault, specs, connection_id, moment, connectors=connectors)
    c = plan.connection
    holds = StreamHoldStore(engine)
    active_holds = holds.holds(connection_id) if not release_holds else {}
    basis = current_basis(engine, connection_id, build_id()) if active_holds else None

    results: list[StreamRequest] = []
    wanted: list[str] = []
    for stream in dict.fromkeys(streams) if streams is not None else plan.runnable:
        if stream not in plan.declared:
            results.append(StreamRequest(stream, None, "refused", f"{c.source} has no data feed {stream}"))
        elif stream not in plan.enabled:
            results.append(StreamRequest(stream, None, "refused", "the data feed is off; switch it on first"))
        elif stream in plan.unscheduled:
            results.append(StreamRequest(stream, None, "refused", plan.unscheduled[stream]))
        elif not release_holds and (connection_id, stream) in active_holds:
            hold = active_holds[(connection_id, stream)]
            if basis is not None and holds.lapsed(hold, basis):
                holds.release(connection_id, stream)
                wanted.append(stream)
                results.append(StreamRequest(stream, None, "queued"))
            else:
                reason = (
                    f"stream is held ({hold.kind}): {hold.reason}"
                    if hold.reason
                    else f"stream is held ({hold.kind})"
                )
                results.append(StreamRequest(stream, None, "refused", reason))
        else:
            wanted.append(stream)
            results.append(StreamRequest(stream, None, "queued"))  # filled in below

    queue = JobQueue(engine)
    if release_holds and streams is None:
        holds.release(connection_id)  # P11.39: Sync now ends the holds of the connection's feeds
    done: dict[str, StreamRequest] = {}
    for stream in wanted:
        if release_holds and streams is not None:
            holds.release(connection_id, stream)  # a named feed: only its own hold ends
        queued = queue.enqueue_manual(connection_id, stream, moment, requested_by=requested_by)
        waiting = (
            None
            if queued.waiting_until is None
            else f"rate limit until {queued.waiting_until.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        )
        done[stream] = StreamRequest(stream, queued.job_id, queued.state, None, waiting)
    return [done.get(r.stream, r) if r.state != "refused" else r for r in results]
