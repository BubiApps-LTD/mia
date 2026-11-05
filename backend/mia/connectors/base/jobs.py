# SPDX-License-Identifier: AGPL-3.0-only

"""A connector pull as a scheduler job, and what a rejected credential does to it (J-09).

``credential_guard`` wraps a connection's pull handler (``Job.source_id`` is the connection ID):

- a shared connector error becomes the scheduler signal of ``job_signal`` (rate limit waits, transient
  errors back off, request errors fail at once);
- an ``AuthError`` (401, revoked or expired token, missing permission) also records the connection's status
  ``auth_error``: the source card turns red, ``mia_overview`` and ``sync_status`` report it, and
  ``credential_hold`` holds the connection in the scheduler, so none of its streams is pulled again with the
  rejected credential;
- a ``PermissionMissing`` marked ``optional`` (a 403 on an optional stream, such as RevenueCat Charts) stops
  only that job: the credential is valid, so the connection keeps its status and its other streams.

A disconnected connection (``disconnected``, P13.19: the panel deleted its credential) is held the same
way until a new credential is saved.

Renewal ends the hold: saving a new credential sets the status ``untested`` and a passed connection test
``active`` (panel, P2.05/P2.06). On the next tick the scheduler gap-scans the connection and the scheduled
pull re-reads from its last successful day (restatement window), so the window missed in between is pulled
again and no day is left out.
"""

from collections.abc import Callable
from typing import Final, Protocol

from mia.connectors.base.errors import AuthError, ConnectorError, PermissionMissing, job_signal
from mia.scheduler.model import Job
from mia.scheduler.runner import Handler

__all__ = ["AUTH_ERROR", "DISCONNECTED", "ConnectionStatuses", "credential_guard", "credential_hold"]

AUTH_ERROR: Final = "auth_error"
DISCONNECTED: Final = "disconnected"
"""The panel's "Disconnect" deleted the credential (P13.19); saving a new one sets ``untested``."""


class ConnectionStatuses(Protocol):
    """Where a connection's status lives (``mia.state.projects.ProjectStore``)."""

    def connection_status(self, connection_id: str) -> str | None: ...

    def set_connection_status(self, connection_id: str, status: str) -> None: ...


def credential_guard(handler: Handler, statuses: ConnectionStatuses) -> Handler:
    """A connection's pull handler: errors become scheduler signals; a rejected credential holds it."""

    async def run(job: Job) -> None:
        try:
            await handler(job)
        except AuthError as exc:
            optional = isinstance(exc, PermissionMissing) and exc.optional
            if not optional and statuses.connection_status(job.source_id) != AUTH_ERROR:
                statuses.set_connection_status(job.source_id, AUTH_ERROR)
            raise job_signal(exc) from exc
        except ConnectorError as exc:
            signal = job_signal(exc)
            if signal is exc:
                raise
            raise signal from exc

    return run


def credential_hold(statuses: ConnectionStatuses) -> Callable[[str], bool]:
    """The scheduler's ``held`` predicate: a rejected or disconnected connection is not pulled."""

    def held(connection_id: str) -> bool:
        return statuses.connection_status(connection_id) in (AUTH_ERROR, DISCONNECTED)

    return held
