# SPDX-License-Identifier: AGPL-3.0-only

"""Shared connector error kinds (blueprint §9.3) and their mapping to scheduler signals.

A connector never lets a raw HTTP or library error escape: the base client raises one of these kinds, and
``job_signal`` turns each kind into what the scheduler should do with the job.
"""

from collections.abc import Mapping
from datetime import timedelta

from mia.scheduler.runner import RetryLater, StopJob

DEFAULT_RATE_LIMIT_WAIT = timedelta(seconds=60)
DEFAULT_NOT_PUBLISHED_WAIT = timedelta(hours=1)


class ConnectorError(Exception):
    """Base of every error a connector raises."""


class EgressRefused(ConnectorError):  # noqa: N818 - shared error kind name (connector:contract)
    """The call targets a host outside the connector's ``egress_domains`` or fails the SSRF policy (U-05)."""


class AuthError(ConnectorError):
    """The credential was rejected (401, revoked token): the stream stops with ``auth_error``."""


class PermissionMissing(AuthError):  # noqa: N818 - shared error kind name
    """The credential is valid but lacks a permission (403); ``permission`` names it when known.

    ``optional`` is true when the permission only serves an optional stream of the connection (RevenueCat
    Charts, its export bucket): that stream's job stops, but the connection is not put on ``auth_error``
    hold, so its other streams keep being pulled (``credential_guard``).
    """

    def __init__(self, message: str, permission: str | None = None, *, optional: bool = False) -> None:
        super().__init__(message)
        self.permission = permission
        self.optional = optional


class RateLimited(ConnectorError):  # noqa: N818 - shared error kind name (connector:contract)
    """The source asked to slow down (429 and friends); ``retry_after`` is its requested wait."""

    def __init__(self, message: str, retry_after: timedelta | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TransientError(ConnectorError):
    """A 5xx, timeout or connection error that outlived the in-request retries; ``body`` and ``headers``
    are the last answer's when there was one (a source that explains a 5xx there, e.g. Meta's "reduce the
    amount of data" error)."""

    def __init__(self, message: str, body: object = None, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(message)
        self.body = body
        self.headers: Mapping[str, str] = dict(headers or {})


class BadResponse(ConnectorError):  # noqa: N818 - shared error kind name
    """The source answered 2xx with a body that is not what the protocol promises (e.g. not JSON)."""


class NotPublished(ConnectorError):  # noqa: N818 - shared error kind name
    """The source has not published the report yet (ASC 404, MAX before 08:00 UTC)."""

    def __init__(self, message: str, retry_after: timedelta | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class UnknownStream(ConnectorError):  # noqa: N818 - shared error kind name
    """The connector has no pull for the asked stream: repeating the job cannot help, so it stops at once
    (a ``KeyError`` would be retried by the scheduler as transient)."""


class RequestRejected(ConnectorError):  # noqa: N818 - shared error kind name
    """Any other 4xx: the request itself is wrong, so repeating it cannot help. ``body`` and ``headers``
    are the answer's, for a connector whose source names the reason there (Meta's error codes and usage)."""

    def __init__(
        self, message: str, status: int, body: object = None, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.body = body
        self.headers: Mapping[str, str] = dict(headers or {})


def job_signal(error: ConnectorError) -> Exception:
    """What the scheduler does with a job that ended in ``error``.

    Rate limits and unpublished reports wait without using an attempt (``RetryLater``; a rate limit holds
    back the whole source, an unpublished report only its own job); credential,
    permission, egress, request and unknown-stream errors fail at once (``StopJob``); transient errors are
    re-raised as they are, so the scheduler's backoff applies.
    """
    if isinstance(error, RateLimited):
        return RetryLater(error.retry_after or DEFAULT_RATE_LIMIT_WAIT, f"rate limited: {error}")
    if isinstance(error, NotPublished):
        # only this job waits: the source's other streams and days stay dispatchable (P11.34)
        return RetryLater(
            error.retry_after or DEFAULT_NOT_PUBLISHED_WAIT,
            f"not published yet: {error}",
            penalize_source=False,
        )
    if isinstance(error, AuthError | EgressRefused | RequestRejected | UnknownStream):
        return StopJob(f"{type(error).__name__}: {error}")
    return error
