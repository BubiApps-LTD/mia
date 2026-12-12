# SPDX-License-Identifier: AGPL-3.0-only

"""Log redaction for known secret values (S-01).

Every value the vault stores or opens is registered with the process-wide ``REDACTOR``.
``install_log_redaction()`` wraps the logging record factory, so every record of every logger (MIA,
uvicorn, libraries) is scrubbed when it is created: the message template and each formatter argument
(kept, because formatters such as uvicorn's access formatter unpack them; a record whose redacted
arguments do not rebuild the redacted message keeps only that pre-formatted message), the formatted
traceback and the stack info. A record whose traceback had to be redacted keeps only the redacted text
(``exc_text``); its exception object is dropped. The forms matched are the ones ``secrets:test`` scans
for: plain, URL-encoded, hex and base64 at any byte alignment (standard and URL-safe alphabets).
"""

import base64
import binascii
import logging
import numbers
import threading
from collections.abc import Callable, Mapping
from typing import Any, Final
from urllib.parse import quote, quote_plus

REDACTED: Final = "[REDACTED]"
_MIN_ENCODED_LEN: Final = 8
"""Secrets shorter than this are matched only in plain form (short encoded fragments are too common)."""


def forms(value: str) -> set[str]:
    """Every form of ``value`` the redactor and the memory screen match (P18.06): plain, URL-encoded,
    hex (lower and upper case) and base64 at any byte alignment (standard and URL-safe); plain only below
    8 bytes."""
    raw = value.encode()
    forms = {value}
    if len(raw) < _MIN_ENCODED_LEN:
        return forms
    hexed = binascii.hexlify(raw).decode()
    forms |= {quote(value, safe=""), quote_plus(value), hexed, hexed.upper()}
    for pad in range(3):
        encoded = base64.b64encode(b"\0" * pad + raw).decode()
        start, end = -(-8 * pad // 6), 8 * (pad + len(raw)) // 6
        core = encoded[start:end]
        forms |= {core, core.replace("+", "-").replace("/", "_")}
    return forms


class Redactor:
    """Thread-safe set of secret values and their encoded forms."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._forms: tuple[str, ...] = ()

    def register(self, value: str) -> None:
        if not value:
            return
        with self._lock:
            merged = set(self._forms) | forms(value)
            self._forms = tuple(sorted(merged, key=len, reverse=True))

    def clear(self) -> None:
        with self._lock:
            self._forms = ()

    def __bool__(self) -> bool:
        return bool(self._forms)

    def find(self, text: str) -> int | None:
        """The offset of the first registered form in ``text``, or None; never the form itself."""
        hits = [at for form in self._forms if (at := text.find(form)) >= 0]
        return min(hits) if hits else None

    def redact(self, text: str) -> str:
        for form in self._forms:
            if form in text:
                text = text.replace(form, REDACTED)
        return text


REDACTOR: Final = Redactor()

_FORMATTER = logging.Formatter()
_install_lock = threading.Lock()
_original_factory: Callable[..., logging.LogRecord] | None = None


def _redact_arg(value: object, redactor: Redactor) -> object:
    """A redacted copy of one formatter argument; numbers stay numbers so ``%d`` keeps working."""
    if isinstance(value, str):
        return redactor.redact(value)
    if value is None or isinstance(value, numbers.Number):
        return value
    text = str(value)
    clean = redactor.redact(text)
    return clean if clean != text else value


def _redact_args(record: logging.LogRecord, clean: str, redactor: Redactor) -> bool:
    """Keep the record's arguments, each redacted, when they rebuild exactly the redacted message.

    Formatters such as uvicorn's access formatter unpack ``record.args``, so they must survive. A secret
    split across arguments, or any other mismatch, returns False and the caller drops the arguments.
    """
    args = record.args
    template = redactor.redact(str(record.msg))
    try:
        if isinstance(args, Mapping):
            kept: Any = {key: _redact_arg(value, redactor) for key, value in args.items()}
        elif isinstance(args, tuple):
            kept = tuple(_redact_arg(value, redactor) for value in args)
        else:
            return False
        if template % kept != clean:
            return False
    except Exception:  # a broken format string or argument: fall back to the pre-formatted message
        return False
    record.msg, record.args = template, kept
    return True


def scrub_record(record: logging.LogRecord, redactor: Redactor) -> None:
    """Redact a record in place: the template and each argument, or the pre-formatted message."""
    if not redactor:
        return
    try:
        message = record.getMessage()
    except Exception:  # a broken format string: keep the template, drop the arguments
        message = str(record.msg)
    clean = redactor.redact(message)
    if not record.args or not _redact_args(record, clean, redactor):
        record.msg, record.args = clean, None
    if record.exc_info and record.exc_info[1] is not None:
        text = record.exc_text or _FORMATTER.formatException(record.exc_info)
        clean = redactor.redact(text)
        record.exc_text = clean
        if clean != text:
            record.exc_info = None
    elif record.exc_text:
        record.exc_text = redactor.redact(record.exc_text)
    if record.stack_info:
        record.stack_info = redactor.redact(record.stack_info)


def install_log_redaction(redactor: Redactor = REDACTOR) -> None:
    """Scrub every log record of the process with ``redactor``. Idempotent."""
    global _original_factory
    with _install_lock:
        if _original_factory is not None:
            return
        original = logging.getLogRecordFactory()

        def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
            record = original(*args, **kwargs)
            scrub_record(record, redactor)
            return record

        logging.setLogRecordFactory(factory)
        _original_factory = original


def uninstall_log_redaction() -> None:
    """Restore the previous record factory (tests only)."""
    global _original_factory
    with _install_lock:
        if _original_factory is not None:
            logging.setLogRecordFactory(_original_factory)
            _original_factory = None
