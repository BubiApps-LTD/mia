# SPDX-License-Identifier: AGPL-3.0-only

"""The retry/backoff table of the base HTTP client (blueprint §9.3).

In-request retries are short: they ride out a blip without holding the job. What outlives them is raised
as a shared error kind and the scheduler takes over (``job_signal``): rate limits and unpublished reports
wait without using an attempt, transient errors back off at job level (5 attempts from 30 s).
"""

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from enum import StrEnum


class Outcome(StrEnum):
    TRANSIENT = "transient"  # 5xx, 408, timeout, connection error
    RATE_LIMITED = "rate_limited"  # 429 or a vendor throttle code


@dataclass(frozen=True, slots=True)
class RetryRule:
    attempts: int  # total tries per request, the first one included
    base: timedelta  # first backoff; doubles per retry, with full jitter
    cap: timedelta  # longest single backoff


RETRY_TABLE: Mapping[Outcome, RetryRule] = {
    Outcome.TRANSIENT: RetryRule(attempts=3, base=timedelta(milliseconds=500), cap=timedelta(seconds=8)),
    # A rate limit is retried in-request only when the source names a wait no longer than the policy's
    # max_inline_wait; without one the job ends with RetryLater (it must not hammer the source).
    Outcome.RATE_LIMITED: RetryRule(attempts=3, base=timedelta(seconds=1), cap=timedelta(seconds=60)),
}

TRANSIENT_STATUSES = frozenset({408, 500, 502, 503, 504})


def classify(status: int) -> Outcome | None:
    """The retry outcome of an HTTP status, or ``None`` when it is not retried."""
    if status == 429:
        return Outcome.RATE_LIMITED
    if status in TRANSIENT_STATUSES or 500 <= status <= 599:
        return Outcome.TRANSIENT
    return None


def backoff_delay(rule: RetryRule, retry: int) -> timedelta:
    """Full-jitter exponential backoff before retry number ``retry`` (1-based)."""
    ceiling = min(rule.cap, rule.base * (1 << max(0, retry - 1)))
    return timedelta(seconds=secrets.SystemRandom().uniform(0, ceiling.total_seconds()))


def requested_wait(
    headers: Mapping[str, str], names: tuple[str, ...], now: datetime | None = None
) -> timedelta | None:
    """The wait a source asks for in the first present header of ``names``.

    Accepts delta seconds (``Retry-After: 30``, ``RateLimit-Reset: 12``) and HTTP dates; a negative or
    unreadable value counts as no request.
    """
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value is None:
            continue
        value = value.strip()
        try:
            seconds = float(value)
        except ValueError:
            try:
                moment = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            seconds = (moment - (now or datetime.now(UTC))).total_seconds()
        if seconds >= 0:
            return timedelta(seconds=seconds)
    return None
