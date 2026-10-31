# SPDX-License-Identifier: AGPL-3.0-only

"""The recent log records of the running process, for the panel's Settings → Logs view (P2.09).

``LogBuffer`` is a logging handler that keeps the newest ``capacity`` records in memory (one process, no
log file or extra service, U-06). The app installs it on the root logger for its lifetime. Records reach it
already scrubbed by the process-wide redaction (``install_log_redaction``, S-01); the buffer redacts the
formatted text once more, so a secret registered after a record was created does not show either. A message
is cut at ``MAX_MESSAGE`` characters. Log text can carry source or repo free text, so the panel renders it
as plain text only (S-08).
"""

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from mia.vault.redact import REDACTOR

__all__ = ["CAPACITY", "MAX_MESSAGE", "LogBuffer", "LogEntry"]

CAPACITY: Final = 1_000
MAX_MESSAGE: Final = 4_000
_FORMATTER: Final = logging.Formatter()


@dataclass(frozen=True)
class LogEntry:
    seq: int
    time: str
    level: str
    levelno: int
    logger: str
    message: str


class LogBuffer(logging.Handler):
    """A bounded, thread-safe ring of the newest log records."""

    def __init__(self, capacity: int = CAPACITY) -> None:
        super().__init__(level=logging.NOTSET)
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._lock_entries = threading.Lock()
        self._seq = 0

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
                self._entries.append(
                    LogEntry(self._seq, moment, record.levelname, record.levelno, record.name, text)
                )
        except Exception:  # a log handler never raises into the code that logged
            self.handleError(record)

    def recent(self, *, limit: int, min_level: int = logging.NOTSET) -> list[LogEntry]:
        """The newest ``limit`` records at ``min_level`` or above, newest first."""
        with self._lock_entries:
            entries = list(self._entries)
        picked = [e for e in reversed(entries) if e.levelno >= min_level]
        return picked[:limit]

    def install(self) -> None:
        root = logging.getLogger()
        if self not in root.handlers:
            root.addHandler(self)

    def uninstall(self) -> None:
        logging.getLogger().removeHandler(self)
