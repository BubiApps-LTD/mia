# SPDX-License-Identifier: AGPL-3.0-only

"""An ``auth_error`` connection is re-tested with its saved credential (P11.66, P15.03, J-09).

An older MIA could put a connection on ``auth_error`` for a 403 that the current version treats as an
optional permission (Google Play track releases before P11.40): the credential was valid, but the hold
stays until someone presses Test connection, so the connection's other streams and its queued history do
not run after the upgrade.

``recheck_auth_errors_loop`` runs next to the scheduler (P15.03, ADR-0047): every ``RECHECK_POLL`` (5
minutes; the first round on start) it looks at each ``auth_error`` connection with a saved credential and a
shipped connector. Its last stopping job is its newest failed pull, backfill or gap fill that stopped on a
credential error: ``error_kind`` ``permission`` or ``auth`` (revision 0025, P11.39), or, for a job an older
version stopped before that column existed, an error text that starts with ``stopped: PermissionMissing:`` or
``stopped: AuthError:``. The connection test runs again with the saved credential when that job is a 401
(``auth``: a stray rejection of a valid key, P15.01/P15.02) or a 403 (``permission``) on a stream the current
connector lists in ``optional_permission_streams`` (the current code would only have held that stream; an
older MIA put the whole connection on hold for it, P11.66). A 403 on a required stream stays on the panel's
Test connection. Each connection has its own backoff (``RecheckBackoff``, in the writer's memory): after a
failed test the next one waits ``RECHECK_FIRST_GAP`` (15 minutes), doubling up to ``RECHECK_MAX_GAP`` (6
hours); a pass, or a different saved credential record, resets it.

A passed test sets the status ``active`` only while it is still ``auth_error`` and its saved credential is
still the sealed record that was tested, checked and set in one statement (P11 review r1: a key replaced in
the panel during the test, and rejected by its own test, never becomes ``active`` on the old key's pass); a
failed one leaves it. The connection test proves the core permissions (Google Play: the app list, the report
bucket, vitals), so a 403 on an optional stream's app list still fails the re-test. Once active, the
scheduler's gap scan refills the days missed meanwhile.

The test calls the source only through the connector (T-07, U-05); the credential is decrypted in the
writer and never logged (S-01, U-08).
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import Engine, and_, exists, or_, select, update

from mia.connectors.base.errors import AUTH, PERMISSION, ConnectorError
from mia.connectors.base.jobs import AUTH_ERROR
from mia.connectors.pulls import PULL_KINDS
from mia.scheduler.model import JobStatus, utc_now
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore, checked_text
from mia.state.records import SqliteRecordStore
from mia.state.schema import connections, jobs, vault_records
from mia.vault import SealedRecord

__all__ = [
    "RECHECK_FIRST_GAP",
    "RECHECK_MAX_GAP",
    "RECHECK_POLL",
    "RECHECK_TIMEOUT_SECONDS",
    "RecheckBackoff",
    "last_stopping_job",
    "recheck_auth_errors_loop",
    "recheck_stale_auth_errors",
]

log = logging.getLogger(__name__)

RECHECK_TIMEOUT_SECONDS: Final = 60.0
"""How long one connection test may take, as the panel's Test connection (``CALL_TIMEOUT_SECONDS``)."""
RECHECK_POLL: Final = timedelta(minutes=5)
"""How often the loop looks for ``auth_error`` connections to test."""
RECHECK_FIRST_GAP: Final = timedelta(minutes=15)
RECHECK_MAX_GAP: Final = timedelta(hours=6)
"""A connection's next test after a failed one: 15 minutes, doubling after each failure up to 6 hours."""
LEGACY_PERMISSION: Final = "stopped: PermissionMissing:"
LEGACY_AUTH: Final = "stopped: AuthError:"
"""How a version before revision 0025 recorded a credential stop (no ``error_kind``)."""


def last_stopping_job(engine: Engine, connection_id: str) -> tuple[str, str] | None:
    """The stream and kind (``permission`` or ``auth``) of the connection's newest credential stop."""
    stopped = or_(
        jobs.c.error_kind.in_([PERMISSION, AUTH]),
        and_(
            jobs.c.error_kind.is_(None),
            or_(jobs.c.error.startswith(LEGACY_PERMISSION), jobs.c.error.startswith(LEGACY_AUTH)),
        ),
    )
    query = (
        select(jobs.c.stream, jobs.c.error_kind, jobs.c.error)
        .where(
            jobs.c.source_id == connection_id,
            jobs.c.status == JobStatus.FAILED.value,
            jobs.c.kind.in_([k.value for k in PULL_KINDS]),
            stopped,
        )
        .order_by(jobs.c.finished_at.desc(), jobs.c.job_id.desc())
        .limit(1)
    )
    with engine.connect() as conn:
        row = conn.execute(query).first()
    if row is None:
        return None
    if row.error_kind is not None:
        return str(row.stream), str(row.error_kind)
    return str(row.stream), PERMISSION if str(row.error).startswith(LEGACY_PERMISSION) else AUTH


@dataclass
class _Wait:
    credential: tuple[str, str, bytes, bytes]
    next_at: datetime
    gap: timedelta


def _fingerprint(sealed: SealedRecord) -> tuple[str, str, bytes, bytes]:
    return (sealed.record_id, sealed.key_id, sealed.wrapped_key, sealed.ciphertext)


class RecheckBackoff:
    """When each connection may be tested again (in the writer's memory; a restart tests at once)."""

    def __init__(self) -> None:
        self._waits: dict[str, _Wait] = {}

    def due(self, connection_id: str, sealed: SealedRecord, now: datetime) -> bool:
        """``True`` when a test may run now; a different saved credential record resets the wait."""
        wait = self._waits.get(connection_id)
        if wait is None:
            return True
        if wait.credential != _fingerprint(sealed):
            del self._waits[connection_id]
            return True
        return now >= wait.next_at

    def failed(self, connection_id: str, sealed: SealedRecord, now: datetime) -> None:
        wait = self._waits.get(connection_id)
        if wait is None or wait.credential != _fingerprint(sealed):
            gap = RECHECK_FIRST_GAP
        else:
            gap = min(wait.gap * 2, RECHECK_MAX_GAP)
        self._waits[connection_id] = _Wait(_fingerprint(sealed), now + gap, gap)

    def forget(self, connection_id: str) -> None:
        self._waits.pop(connection_id, None)


async def recheck_stale_auth_errors(
    engine: Engine,
    credential: Callable[[str], Mapping[str, str]],
    connectors: Callable[[], Mapping[str, Any]],
    build: Callable[[Any, Mapping[str, str]], Any],
    backoff: RecheckBackoff | None = None,
    now: datetime | None = None,
) -> list[str]:
    """One round: re-test each due ``auth_error`` connection whose last stop is a 401 or an optional 403;
    the IDs of the connections set back to ``active``. ``build`` makes a connector holding the credential;
    without ``backoff`` every such connection is due."""
    waits = backoff if backoff is not None else RecheckBackoff()
    at = now if now is not None else utc_now()
    store = ProjectStore(engine)
    records = SqliteRecordStore(engine)
    shipped = connectors()
    cleared: list[str] = []
    for c in store.snapshot().connections:
        connector = shipped.get(c.source)
        if c.status != AUTH_ERROR or connector is None:
            waits.forget(c.connection_id)
            continue
        sealed = records.load(credential_record_id(c.connection_id))
        if sealed is None:
            continue
        stop = last_stopping_job(engine, c.connection_id)
        if stop is None:
            continue
        if stop[1] != AUTH:  # a 403: only one on a stream the current code calls optional
            optional = frozenset(getattr(connector, "optional_permission_streams", frozenset()))
            if stop[0] not in optional:
                continue
        if not waits.due(c.connection_id, sealed, at):
            continue
        try:
            values = credential(c.connection_id)
            async with asyncio.timeout(RECHECK_TIMEOUT_SECONDS):
                await build(connector, values).test_connection(values)
        except (LookupError, ConnectorError, TimeoutError) as exc:
            waits.failed(c.connection_id, sealed, at)
            log.info(
                "connection %s stays on auth_error: its connection test failed (%s)",
                c.connection_id,
                type(exc).__name__,
            )
            continue
        waits.forget(c.connection_id)
        if _activate_if_unchanged(
            engine, c.connection_id, sealed, at
        ):  # a panel action may have run meanwhile
            cleared.append(c.connection_id)
            log.info(
                "connection %s is active again: its last stop (%s, %s) passed its connection test",
                c.connection_id,
                stop[0],
                stop[1],
            )
    return cleared


async def recheck_auth_errors_loop(
    engine: Engine,
    credential: Callable[[str], Mapping[str, str]],
    connectors: Callable[[], Mapping[str, Any]],
    build: Callable[[Any, Mapping[str, str]], Any],
    stop: asyncio.Event,
    clock: Callable[[], datetime] = utc_now,
    poll: timedelta = RECHECK_POLL,
) -> None:
    """Run ``recheck_stale_auth_errors`` every ``poll`` until ``stop`` is set, with one backoff."""
    backoff = RecheckBackoff()
    while not stop.is_set():
        try:
            await recheck_stale_auth_errors(engine, credential, connectors, build, backoff, clock())
        except Exception:
            # a failing round (state busy) is logged; the next round, or the panel's Test, is the way out
            log.exception("re-testing the connections on auth_error failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), poll.total_seconds())


def _activate_if_unchanged(engine: Engine, connection_id: str, tested: SealedRecord, at: datetime) -> bool:
    """Set ``active`` (and ``credential_checked_at = at``, P15.05) only if the status is still ``auth_error``
    and the saved credential is ``tested``."""
    same_key = exists().where(
        vault_records.c.record_id == tested.record_id,
        vault_records.c.key_id == tested.key_id,
        vault_records.c.wrapped_key == tested.wrapped_key,
        vault_records.c.ciphertext == tested.ciphertext,
    )
    with engine.begin() as conn:
        result = conn.execute(
            update(connections)
            .where(connections.c.connection_id == connection_id, connections.c.status == AUTH_ERROR, same_key)
            .values(status="active", credential_checked_at=checked_text(at))
        )
    return result.rowcount > 0
