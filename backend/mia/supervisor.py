# SPDX-License-Identifier: AGPL-3.0-only

"""Supervisor of the query worker process (T-01, ADR-0022): agent SQL never runs in the writer.

``QueryWorkerSupervisor`` lives in the writer process (API, scheduler, connectors, warehouse builder) and
runs ``python -m mia.warehouse.worker`` as a child process in the same container (U-06). It

- opens the generation the ``state.sqlite`` pointer names, and reopens when the pointer moves;
- sends one query at a time over the worker's stdin/stdout JSON-lines protocol;
- restarts the worker when it dies (the cgroup OOM killer, a crash) or misses the caller's deadline; the
  query that was running fails with ``WorkerCrashed``/``QueryTimeout`` and the next one runs on a fresh
  worker. The writer, its DuckDB instance and ingestion are not affected: they share no memory, settings
  or file lock with the worker;
- reports the generation the worker has open (``in_use``), which the publisher never prunes.

The worker gets a scrubbed environment: no master-key path, no data-folder setting, no credentials. This
module runs no SQL itself; the DuckDB code of the worker is in ``mia.warehouse.worker``.
"""

import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final, NoReturn

from mia.warehouse.worker import WorkerLimits, default_limits

_ENV_PASSTHROUGH: Final = ("PATH", "PYTHONPATH", "LANG", "LC_ALL", "TZ")
_EOF: Final = object()


class QueryError(RuntimeError):
    """The worker answered a query with an error (also out of memory or the execution-time limit)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message


class WorkerCrashed(QueryError):  # noqa: N818 - names the event
    """The worker process died during the query; it has been restarted."""


class QueryTimeout(QueryError):  # noqa: N818 - names the event
    """The query missed the caller's deadline; the worker was killed and restarted."""


class NoGeneration(QueryError):  # noqa: N818 - names the state
    """No generation has been published yet."""


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    generation: Path


class _Process:
    def __init__(self, argv: list[str], env: dict[str, str], cwd: Path) -> None:
        self.proc = subprocess.Popen(  # noqa: S603 - our own interpreter and module, no shell
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
            cwd=cwd,
        )
        self.lines: queue.Queue[object] = queue.Queue()
        stdout = self.proc.stdout
        if stdout is None:  # pragma: no cover - PIPE always gives a stream
            raise RuntimeError("no worker stdout")
        threading.Thread(target=self._pump, args=(stdout,), daemon=True).start()
        self.generation: Path | None = None

    def _pump(self, stream: IO[str]) -> None:
        for line in stream:
            if line.startswith("{"):
                self.lines.put(json.loads(line))
        self.lines.put(_EOF)

    def send(self, message: dict[str, Any]) -> None:
        if self.proc.stdin is None:  # pragma: no cover - PIPE always gives a stream
            raise OSError("no worker stdin")
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def receive(self, timeout: float | None) -> dict[str, Any] | None:
        """The next message; ``None`` when the process has exited. Raises ``queue.Empty`` on timeout."""
        item = self.lines.get(timeout=timeout)
        return None if item is _EOF else item  # type: ignore[return-value]

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()


class QueryWorkerSupervisor:
    """Runs and restarts the query worker; ``current`` returns the path the generation pointer names."""

    def __init__(
        self,
        lake_root: Path,
        temp_dir: Path,
        current: Callable[[], Path | None],
        *,
        limits: WorkerLimits | None = None,
        startup_timeout: float = 30.0,
    ) -> None:
        self.lake_root = lake_root
        self.temp_dir = temp_dir
        self.temp_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._current = current
        self.limits = limits or default_limits()
        self._startup_timeout = startup_timeout
        self._lock = threading.Lock()
        self._worker: _Process | None = None
        self.restarts = 0

    # --- lifecycle ---------------------------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            self._ensure_worker()

    def stop(self) -> None:
        with self._lock:
            if self._worker is not None:
                self._worker.kill()
                self._worker = None

    def reset(self) -> None:
        """Stop the worker and recreate its temp folder (after an erasure emptied ``tmp/``, P17.30); the next
        query starts a fresh worker on the current generation."""
        self.stop()
        self.temp_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    def __enter__(self) -> "QueryWorkerSupervisor":
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    @property
    def pid(self) -> int | None:
        worker = self._worker
        return None if worker is None or worker.proc.poll() is not None else worker.proc.pid

    def in_use(self) -> frozenset[Path]:
        """Generations the worker has open (the publisher keeps them)."""
        worker = self._worker
        if worker is None or worker.generation is None or worker.proc.poll() is not None:
            return frozenset()
        return frozenset({worker.generation})

    # --- queries -----------------------------------------------------------------------------------------

    def query(
        self,
        sql: str,
        *,
        timeout: float | None = None,
        max_rows: int = 10_000,
        interrupt_after: float | None = None,
    ) -> QueryResult:
        """Run ``sql`` on the current generation in the worker process.

        ``interrupt_after`` makes the worker interrupt the query after that many seconds (it answers with
        an error and keeps serving); ``timeout`` is the hard deadline after which the worker is killed.
        """
        with self._lock:
            worker = self._ensure_worker()
            generation = self._ensure_generation(worker)
            request: dict[str, Any] = {"op": "query", "id": 1, "sql": sql, "max_rows": max_rows}
            if interrupt_after is not None:
                request["timeout_ms"] = max(1, int(interrupt_after * 1000))
            try:
                worker.send(request)
            except OSError:
                self._crashed(worker)
            try:
                reply = worker.receive(timeout)
            except queue.Empty:
                self._restart(worker)
                message = f"no answer within {timeout} s; worker restarted"
                raise QueryTimeout("QueryTimeout", message) from None
            if reply is None:
                self._crashed(worker)
            if reply["event"] == "error":
                raise QueryError(str(reply["error"]), str(reply["message"]))
            return QueryResult(
                tuple(reply["columns"]),
                tuple(tuple(r) for r in reply["rows"]),
                bool(reply["truncated"]),
                generation,
            )

    # --- internals ---------------------------------------------------------------------------------------

    def _argv(self) -> list[str]:
        return [
            sys.executable, "-m", "mia.warehouse.worker",
            "--lake", str(self.lake_root), "--tmp", str(self.temp_dir), *self.limits.args(),
        ]  # fmt: skip

    @staticmethod
    def _env() -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if k in _ENV_PASSTHROUGH}

    def _spawn(self) -> _Process:
        cwd = Path(__file__).resolve().parents[1]  # backend/: where the ``mia`` package is importable
        worker = _Process(self._argv(), self._env(), cwd)
        try:
            ready = worker.receive(self._startup_timeout)
        except queue.Empty:
            ready = None
        if ready is None or ready.get("event") != "ready":
            worker.kill()
            raise RuntimeError(f"query worker did not start: {ready!r}")
        return worker

    def _ensure_worker(self) -> _Process:
        if self._worker is None or self._worker.proc.poll() is not None:
            if self._worker is not None:
                self._worker.kill()
                self.restarts += 1
            self._worker = self._spawn()
        return self._worker

    def _ensure_generation(self, worker: _Process) -> Path:
        target = self._current()
        if target is None:
            raise NoGeneration("NoGeneration", "no generation has been published yet")
        if worker.generation != target:
            worker.send({"op": "open", "generation": str(target)})
            reply = worker.receive(self._startup_timeout)
            if reply is None:
                self._crashed(worker)
            if reply["event"] != "opened":
                worker.generation = None
                raise QueryError(str(reply.get("error")), str(reply.get("message")))
            worker.generation = target
        return target

    def _restart(self, worker: _Process) -> None:
        worker.kill()
        self.restarts += 1
        self._worker = self._spawn()

    def _crashed(self, worker: _Process) -> NoReturn:
        worker.kill()
        code = worker.proc.returncode
        self.restarts += 1
        self._worker = self._spawn()
        raise WorkerCrashed("WorkerCrashed", f"query worker exited with code {code}; restarted")
