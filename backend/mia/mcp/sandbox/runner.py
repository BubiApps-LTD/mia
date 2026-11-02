# SPDX-License-Identifier: AGPL-3.0-only

"""Running a checked query in the worker with the sandbox timeout (docs/mcp/sandbox.md, Limits)."""

import math
from typing import Final, Protocol

from mia.mcp.sandbox.precheck import precheck
from mia.supervisor import QueryError, QueryResult, QueryTimeout
from mia.warehouse.worker import MAX_EXECUTION_TIME_MS

DEFAULT_TIMEOUT_S: Final = 30.0
MAX_TIMEOUT_S: Final = MAX_EXECUTION_TIME_MS / 1000
DEADLINE_GRACE_S: Final = 10.0
"""How long past the interrupt the caller waits before it kills and restarts an unresponsive worker."""


class SandboxTimeout(QueryError):  # noqa: N818 - names the event
    """The query ran past its timeout and was interrupted."""


class Worker(Protocol):
    def query(
        self,
        sql: str,
        *,
        timeout: float | None = None,
        max_rows: int = 10_000,
        interrupt_after: float | None = None,
    ) -> QueryResult: ...


def resolve_timeout(seconds: float | None) -> float:
    """The query timeout in seconds: 30 by default; a value above 120 or not above 0 is refused."""
    if seconds is None:
        return DEFAULT_TIMEOUT_S
    if isinstance(seconds, bool) or not isinstance(seconds, int | float) or not math.isfinite(seconds):
        raise ValueError("timeout must be a number of seconds")
    if seconds <= 0 or seconds > MAX_TIMEOUT_S:
        raise ValueError(f"timeout must be above 0 and at most {MAX_TIMEOUT_S:g} seconds")
    return float(seconds)


class QuerySandbox:
    """Pre-check, then run in the query worker with the resolved timeout."""

    def __init__(self, worker: Worker) -> None:
        self._worker = worker

    def run(
        self, sql: str, *, timeout: float | None = None, max_rows: int = 10_000, as_of: bool = False
    ) -> QueryResult:
        """``as_of``: ``sql`` is a compiled ``as_of`` query, so its ``core_as_of`` macro calls pass the
        pre-check (P7.06)."""
        checked = precheck(sql, as_of_macros=as_of)
        seconds = resolve_timeout(timeout)
        try:
            return self._worker.query(
                checked.sql,
                interrupt_after=seconds,
                timeout=seconds + DEADLINE_GRACE_S,
                max_rows=max_rows,
            )
        except QueryTimeout as exc:
            raise SandboxTimeout("Timeout", f"the query ran longer than {seconds:g} s") from exc
        except QueryError as exc:
            if "interrupt" in exc.kind.lower() or "interrupt" in exc.message.lower():
                raise SandboxTimeout("Timeout", f"the query ran longer than {seconds:g} s") from exc
            raise
