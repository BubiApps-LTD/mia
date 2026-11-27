# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance tests for P11.48: logging hygiene.

- ``LogBuffer`` keeps WARNING and above in their own ring so INFO traffic never evicts an error.
- ``create_app`` sets ``httpx`` and ``httpcore`` loggers to WARNING so request chatter does not flood logs.
- ``UtcFormatter`` formats stderr records with an ISO-8601 UTC timestamp, level and logger name, and
  ``create_app`` installs it on an unconfigured root logger before ``MCPServer`` runs ``basicConfig``.
- Redaction (S-01) still scrubs known secrets before records hit stderr or ``LogBuffer``.
"""

import io
import logging
import re
import sys
from datetime import UTC, datetime

import pytest

from mia.app import create_app
from mia.panel_api.logs import LogBuffer, UtcFormatter
from mia.vault.redact import REDACTOR

_ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z ")


def _record(
    level: int,
    message: str,
    *,
    logger_name: str = "mia.test.hygiene",
    args: tuple[object, ...] = (),
    created: float | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(logger_name, level, __file__, 1, message, args, None)
    if created is not None:
        record.created = created
        record.msecs = (created - int(created)) * 1000
    return record


def test_info_traffic_never_evicts_an_error() -> None:
    buffer = LogBuffer()
    buffer.emit(_record(logging.ERROR, "first failure"))
    buffer.emit(_record(logging.WARNING, "first warning"))
    for i in range(5_000):
        buffer.emit(_record(logging.INFO, f"noise {i}"))

    errors = buffer.recent(limit=200, min_level=logging.ERROR)
    assert [e.message for e in errors] == ["first failure"]

    warnings = buffer.recent(limit=200, min_level=logging.WARNING)
    assert [e.message for e in warnings] == ["first warning", "first failure"]

    recent_info = buffer.recent(limit=3, min_level=logging.INFO)
    assert [e.message for e in recent_info] == ["noise 4999", "noise 4998", "noise 4997"]


def test_recent_merges_rings_newest_first_without_duplicates() -> None:
    buffer = LogBuffer(capacity=5)
    buffer.emit(_record(logging.ERROR, "e1"))
    buffer.emit(_record(logging.INFO, "i1"))
    buffer.emit(_record(logging.WARNING, "w1"))
    buffer.emit(_record(logging.INFO, "i2"))

    entries = buffer.recent(limit=10, min_level=logging.INFO)
    assert [e.message for e in entries] == ["i2", "w1", "i1", "e1"]
    assert [e.seq for e in entries] == sorted((e.seq for e in entries), reverse=True)


def test_create_app_quiets_httpx_and_httpcore() -> None:
    targets = ("httpx", "httpcore")
    saved = {name: logging.getLogger(name).level for name in targets}
    try:
        for name in targets:
            logging.getLogger(name).setLevel(logging.NOTSET)
        create_app()
        for name in targets:
            assert logging.getLogger(name).level >= logging.WARNING

        logging.getLogger("httpx").setLevel(logging.ERROR)
        create_app()
        assert logging.getLogger("httpx").level == logging.ERROR
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)


def test_utc_formatter_includes_iso_utc_time_level_and_logger() -> None:
    formatter = UtcFormatter()
    moment = datetime(2026, 11, 27, 12, 34, 56, 250_000, tzinfo=UTC)
    record = _record(
        logging.ERROR,
        "pull failed: %s",
        logger_name="mia.scheduler.runner",
        args=("timeout",),
        created=moment.timestamp(),
    )
    line = formatter.format(record)
    assert _ISO_UTC.match(line), line
    stamp = line.split(" ", 1)[0]
    assert datetime.fromisoformat(stamp) == moment
    assert " ERROR mia.scheduler.runner: pull failed: timeout" in line


def test_create_app_installs_utc_stderr_handler_when_root_is_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    saved_levels = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    stream = io.StringIO()
    secret = "canary-logging-hygiene-7c2a9e"  # noqa: S105 - planted test secret
    try:
        root.handlers[:] = []
        root.setLevel(logging.WARNING)
        for name in saved_levels:
            logging.getLogger(name).setLevel(logging.NOTSET)
        monkeypatch.setattr(sys, "stderr", stream)

        create_app()

        assert root.level == logging.INFO
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0].formatter, UtcFormatter)

        REDACTOR.register(secret)
        logging.getLogger("mia.test.stderr").info("started with %s", secret)
        logging.getLogger("httpx").info("HTTP Request: GET https://example.com 200 OK")
        logging.getLogger("httpcore").info("receive_response_body")
        logging.getLogger("httpx").warning("slow connection")

        lines = stream.getvalue().splitlines()
        app_lines = [ln for ln in lines if "mia.test.stderr:" in ln]
        assert len(app_lines) == 1
        assert _ISO_UTC.match(app_lines[0]), app_lines[0]
        assert " INFO mia.test.stderr: started with [REDACTED]" in app_lines[0]
        assert secret not in stream.getvalue()
        assert not any("HTTP Request:" in ln or "receive_response_body" in ln for ln in lines)
        assert any(" WARNING httpx: slow connection" in ln for ln in lines)
    finally:
        REDACTOR.clear()
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
        for name, level in saved_levels.items():
            logging.getLogger(name).setLevel(level)
