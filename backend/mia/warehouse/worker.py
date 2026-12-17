# SPDX-License-Identifier: AGPL-3.0-only

"""The query worker process (T-01, ADR-0022, ADR-0025): agent SQL runs here, never in the writer.

The worker opens a **published generation** ``READ_ONLY`` as its own DuckDB instance with its own limits
and the locked security settings, in the order SP-01 verified on DuckDB 2.0.0:

1. connect ``READ_ONLY`` with ``memory_limit``, ``threads``, ``max_execution_time``, ``temp_directory``
   and the three extension flags off;
2. ``SET enable_progress_bar = false`` (the bar is drawn on stdout, the protocol's channel, P11.79),
   ``SET max_temp_directory_size`` (the connect-config value is not enforced),
   ``SET allowed_directories = [lake root]`` (refused before the database starts),
   ``SET enable_external_access = false``, ``SET lock_configuration = true``.

DuckDB adds ``temp_directory`` to ``allowed_directories`` by itself, so the spill folder is private to the
worker and never under the lake root (it is refused there).

``python -m mia.warehouse.worker`` runs the worker as a separate process under
``mia.supervisor.QueryWorkerSupervisor``. Protocol: one JSON object per line on stdin and stdout. The
worker first prints ``{"event": "ready"}``; requests are ``{"op": "open", "generation": <path>}`` and
``{"op": "query", "id": <id>, "sql": <text>, "max_rows": <n>, "timeout_ms": <ms>}`` (``timeout_ms`` is
optional: the query is interrupted after it, below the locked ``max_execution_time`` ceiling). A query
error (also out of memory or an interrupt) is answered with ``{"event": "error"}`` and the worker keeps
serving; if the process itself dies (cgroup OOM killer), the supervisor restarts it and the writer
never notices.

The worker runs what it is given: the single-statement pre-check and the timeout of the query sandbox
(P3.04, ``mia.mcp.sandbox``) and the project scope of the compiler (P3.05) sit in front of it. The locked
settings are the last line.
"""

import argparse
import json
import os
import sys
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

import duckdb

from mia.runtime import raise_nofile

MAX_EXECUTION_TIME_MS: Final = 120_000
"""Instance-wide ceiling of a query (docs/mcp/sandbox.md); shorter timeouts are the caller's."""


@dataclass(frozen=True)
class WorkerLimits:
    memory_limit: str = "512MB"
    threads: int = 2
    max_execution_time_ms: int = MAX_EXECUTION_TIME_MS
    max_temp_directory_size: str = "4GB"

    def args(self) -> list[str]:
        return [
            "--memory-limit", self.memory_limit, "--threads", str(self.threads),
            "--max-execution-time-ms", str(self.max_execution_time_ms),
            "--max-temp-directory-size", self.max_temp_directory_size,
        ]  # fmt: skip


def _memory_bytes() -> int:
    """Physical memory, capped by the container's cgroup v2 limit when one is set."""
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text(encoding="ascii").strip()
    except OSError:
        return total
    return min(total, int(raw)) if raw.isdigit() else total


def default_limits() -> WorkerLimits:
    """The worker's share (docs/operations/performance.md): 40% of RAM and half of the cores."""
    mib = max(256, int(_memory_bytes() * 0.4) // (1024 * 1024))
    return WorkerLimits(memory_limit=f"{mib}MB", threads=max(1, (os.cpu_count() or 2) // 2))


@dataclass(frozen=True)
class BuildLimits:
    """The writer's warehouse rebuild connection (P11.29): bounded like the worker, not DuckDB's defaults
    (every core and 80% of RAM). Fewer threads also keep fewer Parquet files open at once."""

    memory_limit: str = "1GB"
    threads: int = 2

    def config(self) -> dict[str, str | int | bool | float | list[str]]:
        return {"memory_limit": self.memory_limit, "threads": self.threads}


def default_build_limits() -> BuildLimits:
    """The rebuild's share (docs/operations/performance.md): 40% of RAM and half of the cores."""
    worker = default_limits()
    return BuildLimits(memory_limit=worker.memory_limit, threads=worker.threads)


def _sql_str(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def open_generation(
    generation: Path, lake_root: Path, temp_dir: Path, limits: WorkerLimits
) -> duckdb.DuckDBPyConnection:
    """Open ``generation`` READ_ONLY with ``limits`` and lock the configuration (order: ADR-0025)."""
    lake = lake_root.resolve()
    tmp = temp_dir.resolve()
    if tmp == lake or lake in tmp.parents:
        raise ValueError("the worker's spill folder must not be under the lake root")
    con = duckdb.connect(
        str(generation),
        read_only=True,
        config={
            "memory_limit": limits.memory_limit,
            "threads": limits.threads,
            "max_execution_time": limits.max_execution_time_ms,
            "temp_directory": str(tmp),
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
            "allow_community_extensions": False,
        },
    )
    try:
        con.execute("SET enable_progress_bar = false")  # it draws on stdout, the protocol's channel
        con.execute(f"SET max_temp_directory_size = {_sql_str(limits.max_temp_directory_size)}")
        con.execute(f"SET allowed_directories = [{_sql_str(str(lake).rstrip('/') + '/')}]")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    except BaseException:
        con.close()
        raise
    return con


# --- the worker process --------------------------------------------------------------------------------


def _cell(value: Any) -> str:
    """JSON fallback for a result cell (P15.13).

    The DuckDB Python client turns an infinite TIMESTAMPTZ/TIMESTAMP into ``datetime.max``/``datetime.min``
    and an infinite DATE into ``date.max``/``date.min``. Those sentinels are written back as ``infinity`` /
    ``-infinity``, the stored value the catalog and the hist layer use (ADR-0026); a literal 9999-12-31
    23:59:59.999999 is indistinguishable after the client conversion and reads ``infinity`` too. Every
    other value keeps its ``str()`` form.
    """
    if isinstance(value, datetime):
        naive = value.replace(tzinfo=None)
        if naive == datetime.max:  # noqa: DTZ901 - the client's naive sentinel, compared without zone
            return "infinity"
        if naive == datetime.min:  # noqa: DTZ901 - the client's naive sentinel, compared without zone
            return "-infinity"
    elif isinstance(value, date):
        if value == date.max:
            return "infinity"
        if value == date.min:
            return "-infinity"
    return str(value)


def _emit(out: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(out, default=_cell) + "\n")
    sys.stdout.flush()


OPEN_FILE_LIMIT_MESSAGE: Final = "the lake has more files than this server's open-file limit allows"


def _error(exc: BaseException, **extra: Any) -> dict[str, Any]:
    if "too many open files" in str(exc).lower():  # P11.29: EMFILE while scanning many pull files
        message = f"{OPEN_FILE_LIMIT_MESSAGE} (docs/operations/deployment.md, ulimits)"
        return {"event": "error", "error": "OpenFileLimit", "message": message, **extra}
    return {"event": "error", "error": type(exc).__name__, "message": str(exc)[:500], **extra}


class _Interrupter:
    """Interrupts the running query after ``seconds`` (the per-query timeout below the locked ceiling).

    The timer only fires while the query runs: leaving the block disarms it under the same lock, so an
    interrupt can never reach the next query.
    """

    def __init__(self, con: duckdb.DuckDBPyConnection, seconds: float | None) -> None:
        self._con = con
        self._seconds = seconds
        self._lock = threading.Lock()
        self._armed = False
        self._timer: threading.Timer | None = None

    def _fire(self) -> None:
        with self._lock:
            if self._armed:
                self._con.interrupt()

    def __enter__(self) -> None:
        if self._seconds is None:
            return
        self._armed = True
        self._timer = threading.Timer(self._seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def __exit__(self, *_: object) -> None:
        with self._lock:
            self._armed = False
        if self._timer is not None:
            self._timer.cancel()


def serve(lake_root: Path, temp_dir: Path, limits: WorkerLimits) -> int:
    con: duckdb.DuckDBPyConnection | None = None
    generation: str | None = None
    _emit({"event": "ready", "pid": os.getpid()})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            _emit(_error(exc))
            continue
        op = request.get("op")
        if op == "open":
            if con is not None:
                con.close()
                con, generation = None, None
            try:
                con = open_generation(Path(request["generation"]), lake_root, temp_dir, limits)
            except (duckdb.Error, OSError, ValueError) as exc:
                _emit({**_error(exc), "event": "open_failed"})
                continue
            generation = str(request["generation"])
            _emit({"event": "opened", "generation": generation})
        elif op == "query":
            qid = request.get("id")
            if con is None:
                _emit({"event": "error", "id": qid, "error": "NoGeneration", "message": "no generation open"})
                continue
            timeout_ms = request.get("timeout_ms")
            guard = _Interrupter(con, None if timeout_ms is None else int(timeout_ms) / 1000)
            try:
                with guard:
                    cur = con.execute(str(request["sql"]))
                    columns = [d[0] for d in cur.description or ()]
                    max_rows = int(request.get("max_rows", 10_000))
                    rows = cur.fetchmany(max_rows + 1)
                _emit({
                    "event": "result", "id": qid, "generation": generation, "columns": columns,
                    "rows": [list(r) for r in rows[:max_rows]], "truncated": len(rows) > max_rows,
                })  # fmt: skip
            except duckdb.Error as exc:
                _emit(_error(exc, id=qid))
        else:
            _emit({"event": "error", "error": "UnknownOp", "message": f"unknown op {op!r}"})
    if con is not None:
        con.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mia.warehouse.worker")
    ap.add_argument("--lake", required=True, type=Path)
    ap.add_argument("--tmp", required=True, type=Path)
    ap.add_argument("--memory-limit", default=WorkerLimits.memory_limit)
    ap.add_argument("--threads", type=int, default=WorkerLimits.threads)
    ap.add_argument("--max-execution-time-ms", type=int, default=MAX_EXECUTION_TIME_MS)
    ap.add_argument("--max-temp-directory-size", default=WorkerLimits.max_temp_directory_size)
    args = ap.parse_args(argv)
    raise_nofile()  # P11.29: the writer raised it already; this keeps a worker started on its own safe
    limits = WorkerLimits(
        args.memory_limit, args.threads, args.max_execution_time_ms, args.max_temp_directory_size
    )
    return serve(args.lake, args.tmp, limits)


if __name__ == "__main__":
    raise SystemExit(main())
