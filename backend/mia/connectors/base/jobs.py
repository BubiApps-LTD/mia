# SPDX-License-Identifier: AGPL-3.0-only

"""A connector pull as a scheduler job, and what a rejected credential does to it (J-09).

``credential_guard`` wraps a connection's pull handler (``Job.source_id`` is the connection ID):

- a shared connector error becomes the scheduler signal of ``job_signal`` (rate limit waits, transient
  errors back off, request errors fail at once);
- a 401 ``AuthError`` (rejected, revoked or expired token) is a strike (``AuthStrikes``, P15.02, ADR-0047):
  below ``AUTH_STRIKES`` strikes from at least two distinct jobs within ``AUTH_STRIKE_WINDOW`` the job only
  retries after ``AUTH_STRIKE_RETRY`` (no attempt used, only that job waits) and the status is untouched;
  a successful job of the connection clears its strikes. At the threshold, and at once for a required
  permission (``PermissionMissing`` not marked optional, a 403), the connection's status becomes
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
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from mia.connectors.base.errors import AuthError, ConnectorError, PermissionMissing, job_signal
from mia.scheduler.model import Job, utc_now
from mia.scheduler.runner import Handler, RetryLater

__all__ = [
    "AUTH_ERROR",
    "AUTH_STRIKES",
    "AUTH_STRIKE_RETRY",
    "AUTH_STRIKE_WINDOW",
    "DISCONNECTED",
    "AuthStrikes",
    "ConnectionStatuses",
    "credential_guard",
    "credential_hold",
]

AUTH_ERROR: Final = "auth_error"
DISCONNECTED: Final = "disconnected"
"""The panel's "Disconnect" deleted the credential (P13.19); saving a new one sets ``untested``."""
AUTH_STRIKES: Final = 3
"""401s within ``AUTH_STRIKE_WINDOW`` (from two or more distinct jobs) that set a connection auth_error."""
AUTH_STRIKE_WINDOW: Final = timedelta(minutes=60)
AUTH_STRIKE_RETRY: Final = timedelta(minutes=10)
"""How long a job whose 401 stays below the threshold waits before it runs again."""


class ConnectionStatuses(Protocol):
    """Where a connection's status lives (``mia.state.projects.ProjectStore``)."""

    def connection_status(self, connection_id: str) -> str | None: ...

    def set_connection_status(self, connection_id: str, status: str) -> None: ...


@dataclass(frozen=True)
class _Strike:
    at: datetime
    job_id: int
    stream: str


class AuthStrikes:
    """The recent 401s of each connection, in the writer's memory (one writer, T-01; a restart resets them).

    A retried job keeps its job ID (P15.02 edge, ADR-0047): its strike counts as another distinct job once
    it is at least ``AUTH_STRIKE_RETRY`` after the last counted strike of that job, so a connection whose only
    due job keeps getting 401 reaches auth_error after three retries instead of retrying forever; the same
    job rejected again sooner (Sync now, a re-dispatch) is not a distinct job.
    """

    def __init__(self, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock
        self._strikes: dict[str, list[_Strike]] = {}

    def _recent(self, connection_id: str) -> list[_Strike]:
        oldest = self._clock() - AUTH_STRIKE_WINDOW
        kept = [s for s in self._strikes.get(connection_id, ()) if s.at > oldest]
        if kept:
            self._strikes[connection_id] = kept
        else:
            self._strikes.pop(connection_id, None)
        return kept

    def count(self, connection_id: str) -> int:
        """The connection's strikes within ``AUTH_STRIKE_WINDOW``."""
        return len(self._recent(connection_id))

    def clear(self, connection_id: str) -> None:
        self._strikes.pop(connection_id, None)

    def strike(self, connection_id: str, job: Job) -> bool:
        """Record a 401 of ``job``; ``True`` when the connection now goes on auth_error."""
        recent = self._recent(connection_id)
        recent.append(_Strike(self._clock(), job.job_id, job.stream))
        self._strikes[connection_id] = recent
        last_counted: dict[int, datetime] = {}
        distinct = 0
        for strike in sorted(recent, key=lambda s: s.at):
            previous = last_counted.get(strike.job_id)
            if previous is None or strike.at - previous >= AUTH_STRIKE_RETRY:
                last_counted[strike.job_id] = strike.at
                distinct += 1
        return len(recent) >= AUTH_STRIKES and distinct >= 2


def credential_guard(
    handler: Handler, statuses: ConnectionStatuses, strikes: AuthStrikes | None = None
) -> Handler:
    """A connection's pull handler: errors become scheduler signals; a repeatedly rejected credential (or
    a missing required permission) holds it. ``strikes`` keeps the 401s (default: its own, wall clock)."""
    kept = strikes if strikes is not None else AuthStrikes()

    async def run(job: Job) -> None:
        try:
            await handler(job)
        except AuthError as exc:
            connection = job.source_id
            if isinstance(exc, PermissionMissing):
                if not exc.optional and statuses.connection_status(connection) != AUTH_ERROR:
                    statuses.set_connection_status(connection, AUTH_ERROR)
                raise job_signal(exc) from exc
            if statuses.connection_status(connection) != AUTH_ERROR:
                if not kept.strike(connection, job):
                    raise RetryLater(
                        AUTH_STRIKE_RETRY, "credential rejected once; retrying", penalize_source=False
                    ) from exc
                kept.clear(connection)
                statuses.set_connection_status(connection, AUTH_ERROR)
            raise job_signal(exc) from exc
        except ConnectorError as exc:
            signal = job_signal(exc)
            if signal is exc:
                raise
            raise signal from exc
        else:
            kept.clear(job.source_id)

    return run


def credential_hold(statuses: ConnectionStatuses) -> Callable[[str], bool]:
    """The scheduler's ``held`` predicate: a rejected or disconnected connection is not pulled."""

    def held(connection_id: str) -> bool:
        return statuses.connection_status(connection_id) in (AUTH_ERROR, DISCONNECTED)

    return held
