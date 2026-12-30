# SPDX-License-Identifier: AGPL-3.0-only

"""The Settings → Logs view and the MCP tab's recent calls, shared by the panel and MCP (P17.19, R-MCP).

``log_list`` is the body of ``GET /api/settings/logs`` (``getLogs``, P2.09) and of the MCP tool ``logs_get``;
``mcp_call_list`` is the body of ``GET /api/mcp/calls`` (``listMcpCalls``, P2.12) and of ``mcp_calls_list``.

- Log records come from the process's in-memory buffer (``mia.panel_api.logs.LogBuffer``, U-06), already
  redacted twice (S-01). Their text can carry source or repo free text: untrusted (S-08).
- Calls come from the audit (``mia.mcp.audit.AuditLog.recent``), newest first, optionally of one token and of
  one tool. Arguments were redacted and pasted secrets replaced before the row was written (P16.12); they are
  still what an agent sent: untrusted (S-08).

This module never imports ``mia.panel_api``: the log buffer is reached through the ``RecentLogs`` protocol.
"""

import logging
from collections.abc import Sequence
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.mcp.audit import AuditLog, CallRecord

__all__ = [
    "LEVELS",
    "LogLevel",
    "LogList",
    "LogRecordInfo",
    "McpCall",
    "McpCalls",
    "RecentLogs",
    "log_list",
    "mcp_call_list",
]

LEVELS: Final[dict[str, int]] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class _LogEntry(Protocol):
    @property
    def seq(self) -> int: ...
    @property
    def time(self) -> str: ...
    @property
    def level(self) -> str: ...
    @property
    def logger(self) -> str: ...
    @property
    def message(self) -> str: ...


class RecentLogs(Protocol):
    """What ``LogBuffer`` offers: its capacity and the newest records at a level or above."""

    @property
    def capacity(self) -> int: ...

    def recent(self, *, limit: int, min_level: int = ...) -> Sequence[_LogEntry]: ...


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LogRecordInfo(_Body):
    seq: int
    time: str
    level: str
    logger: str
    message: str
    """Redacted (S-01); may hold source text, so it is shown as plain text only (S-08)."""


class LogList(_Body):
    records: list[LogRecordInfo]
    capacity: int
    """How many records the process keeps in memory; older ones are gone."""


class McpCall(_Body):
    call_id: int
    called_at: str
    token_id: str | None
    token_name: str | None
    tool: str
    arguments: str
    """JSON summary of the arguments (the SQL text whole); untrusted text (S-08)."""
    duration_ms: int
    row_count: int | None
    error: str | None


class McpCalls(_Body):
    calls: list[McpCall]
    limit: int


def log_list(buffer: RecentLogs, *, limit: int, level: LogLevel = "INFO") -> LogList:
    """The newest log records at ``level`` or above, newest first (redacted, S-01)."""
    records = buffer.recent(limit=limit, min_level=LEVELS[level])
    return LogList(
        records=[
            LogRecordInfo(seq=r.seq, time=r.time, level=r.level, logger=r.logger, message=r.message)
            for r in records
        ],
        capacity=buffer.capacity,
    )


def _call(c: CallRecord) -> McpCall:
    return McpCall(
        call_id=c.call_id,
        called_at=c.called_at,
        token_id=c.token_id,
        token_name=c.token_name,
        tool=c.tool,
        arguments=c.arguments,
        duration_ms=c.duration_ms,
        row_count=c.row_count,
        error=c.error,
    )


def mcp_call_list(
    engine: Engine,
    *,
    limit: int,
    token_id: str | None = None,
    tool: str | None = None,
    without_local_agent: bool = False,
) -> McpCalls:
    """The recent MCP tool calls, newest first, optionally of one token, of one tool and without the local
    agent's (P24.97)."""
    calls = AuditLog(engine).recent(
        limit, token_id=token_id, tool=tool, without_local_agent=without_local_agent
    )
    return McpCalls(calls=[_call(c) for c in calls], limit=limit)
