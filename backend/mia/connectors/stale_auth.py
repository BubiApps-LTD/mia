# SPDX-License-Identifier: AGPL-3.0-only

"""A stale ``auth_error`` left by an older version is re-tested on start (P11.66, J-09).

An older MIA could put a connection on ``auth_error`` for a 403 that the current version treats as an
optional permission (Google Play track releases before P11.40): the credential was valid, but the hold
stays until someone presses Test connection, so the connection's other streams and its queued history do
not run after the upgrade.

On every start of the writer, ``recheck_stale_auth_errors`` looks at each ``auth_error`` connection with a
saved credential and a shipped connector. Its last stopping job is its newest failed pull, backfill or gap
fill that stopped on a credential error: ``error_kind`` ``permission`` or ``auth`` (revision 0025, P11.39),
or, for a job an older version stopped before that column existed, an error text that starts with ``stopped:
PermissionMissing:`` or ``stopped: AuthError:``. When that job is a 403 (``permission``) on a stream the
current connector lists in ``optional_permission_streams``, the current code would only have held that
stream, so the connection test runs again with the saved credential. A passed test sets the status
``active`` only while it is still ``auth_error`` and its saved credential is still the sealed record that
was tested, checked and set in one statement (P11 review r1: a key replaced in the panel during the test,
and rejected by its own test, never becomes ``active`` on the old key's pass); a failed one leaves it, and
the panel's Test connection stays the way out. A rejected key (``auth``, 401), a 403 on a required stream
and a connector without the hook are never re-tested. The connection test proves the core permissions
(Google Play: the app list, the report bucket, vitals), so a 403 on an optional stream's app list still
fails the re-test.

The test calls the source only through the connector (T-07, U-05); the credential is decrypted in the
writer and never logged (S-01, U-08).
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any, Final

from sqlalchemy import Engine, and_, exists, or_, select, update

from mia.connectors.base.errors import AUTH, PERMISSION, ConnectorError
from mia.connectors.base.jobs import AUTH_ERROR
from mia.connectors.pulls import PULL_KINDS
from mia.scheduler.model import JobStatus
from mia.state.connections import credential_record_id
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore
from mia.state.schema import connections, jobs, vault_records
from mia.vault import SealedRecord

__all__ = ["RECHECK_TIMEOUT_SECONDS", "last_stopping_job", "recheck_stale_auth_errors"]

log = logging.getLogger(__name__)

RECHECK_TIMEOUT_SECONDS: Final = 60.0
"""How long one connection test may take, as the panel's Test connection (``CALL_TIMEOUT_SECONDS``)."""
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


async def recheck_stale_auth_errors(
    engine: Engine,
    credential: Callable[[str], Mapping[str, str]],
    connectors: Callable[[], Mapping[str, Any]],
    build: Callable[[Any, Mapping[str, str]], Any],
) -> list[str]:
    """Re-test each ``auth_error`` connection whose last stop the current code calls optional; the IDs
    of the connections set back to ``active``. ``build`` makes a connector holding the credential."""
    store = ProjectStore(engine)
    records = SqliteRecordStore(engine)
    shipped = connectors()
    cleared: list[str] = []
    for c in store.snapshot().connections:
        connector = shipped.get(c.source)
        if c.status != AUTH_ERROR or connector is None:
            continue
        optional = frozenset(getattr(connector, "optional_permission_streams", frozenset()))
        sealed = records.load(credential_record_id(c.connection_id))
        if not optional or sealed is None:
            continue
        stop = last_stopping_job(engine, c.connection_id)
        if stop is None or stop[1] != PERMISSION or stop[0] not in optional:
            continue
        try:
            values = credential(c.connection_id)
            async with asyncio.timeout(RECHECK_TIMEOUT_SECONDS):
                await build(connector, values).test_connection(values)
        except (LookupError, ConnectorError, TimeoutError) as exc:
            log.info(
                "connection %s stays on auth_error: its connection test failed (%s)",
                c.connection_id,
                type(exc).__name__,
            )
            continue
        if _activate_if_unchanged(engine, c.connection_id, sealed):  # a panel action may have run meanwhile
            cleared.append(c.connection_id)
            log.info(
                "connection %s is active again: its last stop (%s) is an optional permission and its"
                " connection test passed",
                c.connection_id,
                stop[0],
            )
    return cleared


def _activate_if_unchanged(engine: Engine, connection_id: str, tested: SealedRecord) -> bool:
    """Set ``active`` only if the status is still ``auth_error`` and the saved credential is ``tested``."""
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
            .values(status="active")
        )
    return result.rowcount > 0
