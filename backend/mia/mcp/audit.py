# SPDX-License-Identifier: AGPL-3.0-only

"""The MCP audit (P3.12, docs/mcp/server.md#audit-and-observability).

Every ``tools/call`` is written to ``state.sqlite`` → ``mcp_calls``: time, token ID, tool, an argument
summary (the full SQL text included), duration, row count and error. ``AuditLog.recent`` is the service
behind the recent-calls view of the panel MCP tab and ``mia mcp-calls``: newest first, with the token's
name.

No field holds a secret: the bearer token travels in a header and never reaches the arguments; only its
token ID is stored. Before a row is written, the argument summary and the error pass the process-wide vault
redactor (S-01), so a credential value the vault knows is replaced by ``[REDACTED]`` even if an agent pasted
it into an argument. Text other than the SQL is shortened (``TEXT_MAX`` characters per value, ``LIST_MAX``
items per list) so that one call cannot flood the table; the SQL text is kept whole up to ``SQL_MAX``.

The call's project (revision 0044, P24.03, X-23) is stored only once validated: the ``project`` argument the
server passes (only when the token may read that project, ``mia.mcp.server``) must name an existing project;
anything else (no project, ``portfolio``, an unknown or foreign name) is stored as NULL, "project unknown".
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine, func, insert, select, true

from mia.mcp.tokens import HELPER_ID_PREFIX, SETUP_TOKEN_ID
from mia.state.db import immediate
from mia.state.schema import mcp_calls, mcp_tokens, projects
from mia.vault.redact import REDACTOR, Redactor

FULL_TEXT_ARGUMENTS: Final = frozenset({"sql"})
"""Arguments kept whole: the agent's SQL is what the user wants to read."""
TEXT_MAX: Final = 200
LIST_MAX: Final = 20
SQL_MAX: Final = 100_000
ERROR_MAX: Final = 2_000
RECENT_DEFAULT: Final = 50
RECENT_MAX: Final = 500
_MORE: Final = "…"


@dataclass(frozen=True)
class CallRecord:
    """One audited MCP call as the panel lists it."""

    call_id: int
    called_at: str
    token_id: str | None
    token_name: str | None
    tool: str
    arguments: str  # JSON summary
    duration_ms: int
    row_count: int | None
    error: str | None
    project_id: str | None = None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"{_MORE}(+{len(text) - limit} chars)"


def _summary_value(value: Any, redactor: Redactor) -> Any:
    if isinstance(value, str):
        return _shorten(redactor.redact(value), TEXT_MAX)
    if isinstance(value, bool | int | float) or value is None:
        return value
    if isinstance(value, Mapping):
        items = list(value.items())
        summary = {redactor.redact(str(k)): _summary_value(v, redactor) for k, v in items[:LIST_MAX]}
        if len(items) > LIST_MAX:
            summary[_MORE] = f"+{len(items) - LIST_MAX} keys"
        return summary
    if isinstance(value, list | tuple):
        shown = [_summary_value(v, redactor) for v in value[:LIST_MAX]]
        return shown + ([f"{_MORE}(+{len(value) - LIST_MAX} items)"] if len(value) > LIST_MAX else [])
    return _shorten(redactor.redact(repr(value)), TEXT_MAX)


def summarize_arguments(arguments: Mapping[str, Any], redactor: Redactor = REDACTOR) -> str:
    """JSON summary of a call's arguments: the SQL text whole, other values shortened, secrets redacted.

    Values are redacted before they are encoded, so the summary is always valid JSON.
    """
    summary: dict[str, Any] = {}
    for key in sorted(arguments, key=str):
        value = arguments[key]
        if key in FULL_TEXT_ARGUMENTS and isinstance(value, str):
            summary[redactor.redact(str(key))] = _shorten(redactor.redact(value), SQL_MAX)
        else:
            summary[redactor.redact(str(key))] = _summary_value(value, redactor)
    return json.dumps(summary, ensure_ascii=False, sort_keys=True)


class AuditLog:
    """Write and read ``mcp_calls``."""

    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] | None = None,
        redactor: Redactor = REDACTOR,
    ) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))
        self._redactor = redactor

    def record(
        self,
        *,
        tool: str,
        arguments: Mapping[str, Any],
        token_id: str | None,
        duration_ms: int,
        row_count: int | None = None,
        error: str | None = None,
        called_at: datetime | None = None,
        project: str | None = None,
    ) -> int:
        """Store one call; returns its ``call_id``. ``project`` is kept only when it names a project."""
        row = {
            "called_at": _iso(called_at if called_at is not None else self._clock()),
            "token_id": token_id,
            "tool": _shorten(tool, TEXT_MAX),
            "arguments": summarize_arguments(arguments, self._redactor),
            "duration_ms": max(0, int(duration_ms)),
            "row_count": row_count,
            "error": None if error is None else _shorten(self._redactor.redact(error), ERROR_MAX),
        }
        # immediate: it reads the project, then writes; a deferred transaction loses the row when another
        # connection commits in between (P12.10)
        with immediate(self._engine).begin() as conn:
            if isinstance(project, str) and project:
                known = conn.execute(
                    select(projects.c.project_id).where(projects.c.project_id == project)
                ).scalar_one_or_none()
                row["project_id"] = known
            result = conn.execute(insert(mcp_calls).values(**row))
            key = result.inserted_primary_key
            if key is None:  # pragma: no cover - SQLite always reports the rowid
                raise RuntimeError("mcp_calls insert returned no key")
            return int(key[0])

    def recent(
        self,
        limit: int = RECENT_DEFAULT,
        *,
        token_id: str | None = None,
        tool: str | None = None,
        without_local_agent: bool = False,
    ) -> list[CallRecord]:
        """The newest calls first (at most ``RECENT_MAX``), optionally of one token and of one tool.

        ``without_local_agent`` (P24.97) leaves out the setup token's and every helper token's calls before
        the limit counts: a helper token swept from ``mcp_tokens`` is still known by its ID prefix."""
        limit = max(1, min(int(limit), RECENT_MAX))
        query = (
            select(mcp_calls, mcp_tokens.c.name.label("token_name"))
            .select_from(mcp_calls.outerjoin(mcp_tokens, mcp_tokens.c.token_id == mcp_calls.c.token_id))
            .order_by(mcp_calls.c.call_id.desc())
            .limit(limit)
        )
        if token_id is not None:
            query = query.where(mcp_calls.c.token_id == token_id)
        if tool is not None:
            query = query.where(mcp_calls.c.tool == tool)
        if without_local_agent:
            query = query.where(
                mcp_calls.c.token_id.is_(None)
                | (
                    (mcp_calls.c.token_id != SETUP_TOKEN_ID)
                    & ~mcp_calls.c.token_id.startswith(HELPER_ID_PREFIX, autoescape=True)
                    & func.coalesce(mcp_tokens.c.kind != "helper", true())
                )
            )
        with self._engine.connect() as conn:
            rows = conn.execute(query).mappings().all()
        return [
            CallRecord(
                call_id=r["call_id"],
                called_at=r["called_at"],
                token_id=r["token_id"],
                token_name=r["token_name"],
                tool=r["tool"],
                arguments=r["arguments"],
                duration_ms=r["duration_ms"],
                row_count=r["row_count"],
                error=r["error"],
                project_id=r["project_id"],
            )
            for r in rows
        ]
