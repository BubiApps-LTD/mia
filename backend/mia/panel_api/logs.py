# SPDX-License-Identifier: AGPL-3.0-only

"""The recent log records of the running process, for the panel's Settings → Logs view (P2.09), plus
process-wide logging hygiene (P11.48).

``LogBuffer`` is a logging handler that keeps the newest ``capacity`` records in memory (one process, no
log file or extra service, U-06), with ``WARNING`` and above in their own ring of ``capacity`` so ``INFO``
traffic never evicts an error. The app installs it on the root logger for its lifetime. Records reach it
already scrubbed by the process-wide redaction (``install_log_redaction``, S-01); the buffer redacts the
formatted text once more, so a secret registered after a record was created does not show either. A message
is cut at ``MAX_MESSAGE`` characters. Log text can carry source or repo free text, so the panel renders it
as plain text only (S-08).

``configure_logging()`` quiets ``httpx`` and ``httpcore`` to ``WARNING`` and, when the root logger has no
handlers yet (as under uvicorn's defaults in the container), attaches a stderr handler with ``UtcFormatter``
(ISO-8601 UTC timestamp, level and logger name) at ``INFO``.
"""

import heapq
import itertools
import logging
import sys
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, TextIO

from mia.vault.redact import REDACTOR

__all__ = [
    "CAPACITY",
    "MAX_MESSAGE",
    "QUIET_LOGGERS",
    "LogBuffer",
    "LogEntry",
    "UtcFormatter",
    "configure_logging",
]

CAPACITY: Final = 1_000
MAX_MESSAGE: Final = 4_000
QUIET_LOGGERS: Final = ("httpx", "httpcore")
_FORMATTER: Final = logging.Formatter()


class UtcFormatter(logging.Formatter):
    """Formats each stderr log line with an ISO-8601 UTC timestamp, level, logger name and message."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        moment = datetime.fromtimestamp(record.created, UTC)
        if datefmt:
            return moment.strftime(datefmt)
        return f"{moment.strftime('%Y-%m-%dT%H:%M:%S.')}{moment.microsecond // 1000:03d}Z"


def configure_logging(*, stream: TextIO | None = None) -> logging.Handler | None:
    """Quiet noisy HTTP client loggers and install ``UtcFormatter`` on an unconfigured root logger.

    Called by ``create_app`` before ``MCPServer`` is constructed, so ``MCPServer``'s ``basicConfig`` call
    sees an existing handler and does not install a bare ``%(message)s`` handler.
    """
    for name in QUIET_LOGGERS:
        logger = logging.getLogger(name)
        if logger.level == logging.NOTSET or logger.level < logging.WARNING:
            logger.setLevel(logging.WARNING)
    root = logging.getLogger()
    if root.handlers:
        return None
    handler: logging.StreamHandler[TextIO] = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(UtcFormatter())
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    return handler


@dataclass(frozen=True)
class LogEntry:
    seq: int
    time: str
    level: str
    levelno: int
    logger: str
    message: str


class LogBuffer(logging.Handler):
    """A bounded, thread-safe log buffer with a separate ring for WARNING and above."""

    def __init__(self, capacity: int = CAPACITY) -> None:
        super().__init__(level=logging.NOTSET)
        self._below_warning: deque[LogEntry] = deque(maxlen=capacity)
        self._warnings: deque[LogEntry] = deque(maxlen=capacity)
        self._lock_entries = threading.Lock()
        self._seq = 0
        self._capacity = capacity

    @property
    def capacity(self) -> int:
        """How many records each ring keeps; older ones are gone."""
        return self._capacity

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_text:
                text = f"{text}\n{record.exc_text}"
            elif record.exc_info:
                text = f"{text}\n{_FORMATTER.formatException(record.exc_info)}"
            text = REDACTOR.redact(text)
            if len(text) > MAX_MESSAGE:
                text = text[:MAX_MESSAGE] + " …"
            moment = datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            with self._lock_entries:
                self._seq += 1
                entry = LogEntry(self._seq, moment, record.levelname, record.levelno, record.name, text)
                if record.levelno >= logging.WARNING:
                    self._warnings.append(entry)
                else:
                    self._below_warning.append(entry)
        except Exception:  # a log handler never raises into the code that logged
            self.handleError(record)

    def recent(self, *, limit: int, min_level: int = logging.NOTSET) -> list[LogEntry]:
        """The newest ``limit`` records at ``min_level`` or above, newest first."""
        with self._lock_entries:
            warnings = list(self._warnings)
            below = [] if min_level >= logging.WARNING else list(self._below_warning)
        if not below:
            return list(itertools.islice((e for e in reversed(warnings) if e.levelno >= min_level), limit))
        merged = heapq.merge(reversed(below), reversed(warnings), key=lambda e: e.seq, reverse=True)
        return list(itertools.islice((e for e in merged if e.levelno >= min_level), limit))

    def clear(self) -> None:
        """Drop every kept record (an erasure in the running service, P17.30)."""
        with self._lock_entries:
            self._below_warning.clear()
            self._warnings.clear()

    def install(self) -> None:
        root = logging.getLogger()
        if self not in root.handlers:
            root.addHandler(self)

    def uninstall(self) -> None:
        logging.getLogger().removeHandler(self)
