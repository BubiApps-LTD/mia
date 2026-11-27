# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse publish state and its backoff (P11.32, U-03 honest freshness).

``mia.mcp.ga4_tool.refresh_warehouse`` records the outcome of every rebuild and publish here, under the
writer's refresh lock, in the ``settings`` table of ``state.sqlite``:

- ``warehouse.last_attempt_at``: when the last rebuild started;
- ``warehouse.last_success_at``: when the last generation was published;
- ``warehouse.publish_failing_since``: the start of the first failed attempt since the last success
  (absent while publishing works);
- ``warehouse.publish_failure_reason``: a short classified reason (``REASONS``); the only part MCP serves,
  because the raw error can name a lake path of another project (U-09);
- ``warehouse.last_publish_error``: the error text, redacted with the vault's ``REDACTOR`` (S-01) and cut
  to ``MAX_ERROR_CHARS``; shown only to the owner (panel, P11.50).

A success clears the failure keys. The last good generation keeps serving while publishing fails
(ADR-0022).

``PublishBackoff`` limits repeated identical failures: at most ``attempts`` (3) rebuilds per ``window``
(10 minutes); after the first ``attempts`` failures in a row with the same reason, each further attempt waits
twice as long as the one before (10, 20, 40 minutes ..., at most ``max_wait``). A success, a lake
maintenance run (it can remove the cause, for example too many files) and a restart (the state is in
memory) reset it. A refused attempt raises ``PublishDeferredError`` and builds nothing.
"""

import errno
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import duckdb
from sqlalchemy import Engine

from mia.state.settings import get_setting, set_setting
from mia.vault.redact import REDACTOR

LAST_ATTEMPT_KEY: Final = "warehouse.last_attempt_at"
LAST_SUCCESS_KEY: Final = "warehouse.last_success_at"
FAILING_SINCE_KEY: Final = "warehouse.publish_failing_since"
REASON_KEY: Final = "warehouse.publish_failure_reason"
ERROR_KEY: Final = "warehouse.last_publish_error"

OPEN_FILE_LIMIT: Final = "open_file_limit"
DISK_FULL: Final = "disk_full"
MODEL_ERROR: Final = "model_error"
OTHER: Final = "other"
REASONS: Final = (OPEN_FILE_LIMIT, DISK_FULL, MODEL_ERROR, OTHER)

MAX_ERROR_CHARS: Final = 2000

_OPEN_FILE_ERRNOS: Final = frozenset({errno.EMFILE, errno.ENFILE})
_DISK_FULL_ERRNOS: Final = frozenset({errno.ENOSPC, errno.EDQUOT})


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


# --- classification ---------------------------------------------------------------------------------------


def _chain(exc: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in out:
        out.append(current)
        current = current.__cause__ or current.__context__
    return out


def classify(exc: BaseException) -> str:
    """The short reason of a failed rebuild or publish: one of ``REASONS``."""
    chain = _chain(exc)
    for e in chain:
        code = getattr(e, "errno", None)
        text = str(e).lower()
        if code in _OPEN_FILE_ERRNOS or "too many open files" in text:
            return OPEN_FILE_LIMIT
        if code in _DISK_FULL_ERRNOS or "no space left" in text or "disk is full" in text:
            return DISK_FULL
    for e in chain:
        # a model's SQL failed (binder, catalog, conversion, constraint ...); IO errors are not model errors
        if isinstance(e, duckdb.Error) and not isinstance(e, duckdb.IOException):
            return MODEL_ERROR
    return OTHER


# --- the recorded state -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PublishState:
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    failing_since: datetime | None
    reason: str | None
    error: str | None

    @property
    def failing(self) -> bool:
        return self.failing_since is not None


def read_publish_state(engine: Engine) -> PublishState:
    reason = get_setting(engine, REASON_KEY)
    error = get_setting(engine, ERROR_KEY)
    failing_since = _parse(get_setting(engine, FAILING_SINCE_KEY))
    return PublishState(
        last_attempt_at=_parse(get_setting(engine, LAST_ATTEMPT_KEY)),
        last_success_at=_parse(get_setting(engine, LAST_SUCCESS_KEY)),
        failing_since=failing_since,
        reason=(reason if reason in REASONS else OTHER) if failing_since is not None else None,
        error=error if isinstance(error, str) and failing_since is not None else None,
    )


def record_attempt(engine: Engine, at: datetime) -> None:
    set_setting(engine, LAST_ATTEMPT_KEY, _iso(at))


def record_success(engine: Engine, at: datetime) -> None:
    set_setting(engine, LAST_SUCCESS_KEY, _iso(at))
    for key in (FAILING_SINCE_KEY, REASON_KEY, ERROR_KEY):
        set_setting(engine, key, None)


def redacted_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}".strip()
    return REDACTOR.redact(text)[:MAX_ERROR_CHARS]


def record_failure(engine: Engine, started: datetime, exc: BaseException, reason: str | None = None) -> str:
    """Record a failed attempt that started at ``started``; returns its classified reason."""
    reason = reason if reason is not None else classify(exc)
    if _parse(get_setting(engine, FAILING_SINCE_KEY)) is None:
        set_setting(engine, FAILING_SINCE_KEY, _iso(started))
    set_setting(engine, REASON_KEY, reason)
    set_setting(engine, ERROR_KEY, redacted_error(exc))
    return reason


# --- backoff ------------------------------------------------------------------------------------------------


class PublishDeferredError(RuntimeError):
    """A rebuild was not tried: repeated identical failures put publishing on backoff until ``retry_at``."""

    def __init__(self, retry_at: datetime, reason: str | None) -> None:
        super().__init__(
            f"warehouse publish deferred until {_iso(retry_at)} after repeated failures ({reason or OTHER})"
        )
        self.retry_at = retry_at
        self.reason = reason


class PublishBackoff:
    """In-memory backoff of the writer's rebuilds; used under the refresh lock (also locks itself)."""

    def __init__(
        self,
        *,
        attempts: int = 3,
        window: timedelta = timedelta(minutes=10),
        max_wait: timedelta = timedelta(hours=6),
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.attempts = attempts
        self.window = window
        self.max_wait = max_wait
        self.clock = clock
        self._lock = threading.Lock()
        self._reason: str | None = None
        self._streak = 0  # failures in a row with ``_reason``
        self._last: datetime | None = None
        self._recent: deque[datetime] = deque()  # every failure of the last window, any reason

    def now(self) -> datetime:
        return self.clock()

    def retry_at(self) -> datetime | None:
        """``None`` when a rebuild may run now, otherwise the earliest time it may."""
        with self._lock:
            now = self.clock()
            while self._recent and self._recent[0] <= now - self.window:
                self._recent.popleft()
            due: list[datetime] = []
            if len(self._recent) >= self.attempts:
                due.append(self._recent[0] + self.window)
            if self._streak >= self.attempts and self._last is not None:
                factor = 2 ** min(self._streak - self.attempts, 32)
                due.append(self._last + min(self.window * factor, self.max_wait))
            later = max(due) if due else None
            return later if later is not None and later > now else None

    @property
    def reason(self) -> str | None:
        return self._reason

    def failed(self, reason: str) -> None:
        with self._lock:
            now = self.clock()
            self._streak = self._streak + 1 if reason == self._reason else 1
            self._reason = reason
            self._last = now
            self._recent.append(now)

    def reset(self) -> None:
        """A success, or a change that could fix the failure (a lake maintenance run)."""
        with self._lock:
            self._reason = None
            self._streak = 0
            self._last = None
            self._recent.clear()

    succeeded = reset


PUBLISH_BACKOFF: Final = PublishBackoff()
"""The writer's backoff (one warehouse per process)."""


__all__ = [
    "DISK_FULL",
    "MODEL_ERROR",
    "OPEN_FILE_LIMIT",
    "OTHER",
    "PUBLISH_BACKOFF",
    "REASONS",
    "PublishBackoff",
    "PublishDeferredError",
    "PublishState",
    "classify",
    "read_publish_state",
    "record_attempt",
    "record_failure",
    "record_success",
    "redacted_error",
]
